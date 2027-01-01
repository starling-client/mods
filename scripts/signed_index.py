#!/usr/bin/env python3
"""Write v2/index.signed, the mod list the Starling app reads, from the mod pages.

Run it from the repository root after _data/releases.json was refreshed:

    INDEX_KEY="$(cat secret.key)" python3 scripts/signed_index.py

INDEX_KEY is the content of a minisign secret key file made without a password. It has to be
an Ed25519 key, the only kind the app reads: `minisign -G -E -W` with minisign 2, which makes
another kind without -E, or `minisign -G -W` with an older one.
The file is the four lines of the signature, then the JSON.
The format is Sunrise's registry-v2, so "schema" stays 2 whatever our folder is called:
https://github.com/sunrise-org/sunrise-mods/blob/main/docs/registry-v2.md
"""
import base64
import datetime
import hashlib
import io
import json
import os
import pathlib
import re
import secrets
import string
import subprocess
import tempfile
import time
import tomllib
import urllib.request
import zipfile

import yaml

PAGES = pathlib.Path("_mods")
RELEASES = pathlib.Path("_data/releases.json")
IDS = pathlib.Path("_data/index_ids.json")
REVOKED = pathlib.Path("_data/revoked.json")
OUT = pathlib.Path("api/signed/v2")
SIGNED = OUT / "index.signed"
PUBLIC = OUT / "index-key.pub"
MAX_SMOD = 64 * 1024 * 1024
MAX_IMAGE = 4 * 1024 * 1024
SOURCE = re.compile(r"^https://github\.com/([^/\s]+)/([^/\s#?]+)", re.I)
BASE62 = string.ascii_letters + string.digits


def download(url, limit):
    if not url.startswith("https://"):
        raise ValueError(f"{url!r} is not an https address")
    request = urllib.request.Request(url, headers={"User-Agent": "starling-mods-index"})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{url} is over {limit} bytes")
    return data


def read_page(path):
    """A mod page's front matter and its markdown body."""
    _, front, body = re.split(r"^---[ \t]*\r?$", path.read_text(encoding="utf-8"), maxsplit=2, flags=re.M)
    return yaml.safe_load(front) or {}, body.strip()


def manifest(release):
    """sunrise-mod.toml from the released .smod, checked against releases.json first."""
    data = download(release["download_url"], MAX_SMOD)
    if len(data) != release["size"] or hashlib.sha256(data).hexdigest() != release["sha256"]:
        raise ValueError("the .smod is not the one in releases.json")
    with zipfile.ZipFile(io.BytesIO(data)) as package, package.open("sunrise-mod.toml") as file:
        return tomllib.loads(file.read(1024 * 1024).decode("utf-8"))


def image(url, project):
    """Save an image under its SHA-256: the app only loads pages/<id>/<sha256>.png or .jpg."""
    data = download(url, MAX_IMAGE)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        kind = "png"
    elif data.startswith(b"\xff\xd8\xff"):
        kind = "jpg"
    else:
        raise ValueError(f"{url} is not a PNG or JPEG")
    path = f"pages/{project}/{hashlib.sha256(data).hexdigest()}.{kind}"
    (OUT / path).parent.mkdir(parents=True, exist_ok=True)
    (OUT / path).write_bytes(data)
    return path


def project(mod, release, project_id, before):
    meta, body = read_page(PAGES / f"{mod}.md")
    package = manifest(release)
    owner, repo = SOURCE.match(meta["source"]).groups()

    def picture(url, old):
        try:
            return image(url, project_id)
        except (OSError, ValueError) as error:
            print(f"{mod}: {error}; {'kept the last one' if old else 'left out'}")
            return old

    shots = meta.get("screenshot") or []
    old_shots = [shot["path"] for shot in before.get("screenshots", [])]
    old_shots += [None] * len(shots)
    paths = [picture(url, old) for url, old in zip(shots, old_shots) if url]
    # The app compares id and version with the package, so they come from it, not from the tag.
    return {
        "id": project_id,
        "slug": mod,
        "mod": package["id"],
        "kind": "native-mod" if "native" in package else "mod",
        "name": str(meta.get("name") or mod),
        "summary": str(meta.get("summary") or "").strip(),
        "description": "\n\n".join(t for t in (str(meta.get("description") or "").strip(), body) if t),
        "authors": [str(meta["author"])] if meta.get("author") else [],
        "owners": [owner],
        "license": str(meta["license"]) if meta.get("license") else None,
        "source": meta["source"],
        "icon": picture(meta["icon"], before.get("icon")) if meta.get("icon") else None,
        "screenshots": [{"path": path, "caption": ""} for path in paths if path],
        "categories": [str(category) for category in meta.get("categories") or []],
        "repository": {"name": f"{owner}/{repo.removesuffix('.git')}"},
        "releases": [{
            "version": package["version"],
            "published": release["published_at"][:10],
            "file": {"url": release["download_url"], "size": release["size"], "sha256": release["sha256"]},
        }],
    }


def sign(body, secret):
    with tempfile.TemporaryDirectory() as folder:
        key, file = pathlib.Path(folder, "key"), pathlib.Path(folder, "index.json")
        key.touch(mode=0o600)
        key.write_text(secret.strip() + "\n", encoding="ascii", newline="\n")
        file.write_bytes(body)

        def minisign(*arguments):
            subprocess.run(["minisign", *map(str, arguments)], check=True, stdout=subprocess.DEVNULL,
                           stdin=subprocess.DEVNULL, timeout=60)

        public = pathlib.Path(folder, "key.pub")
        minisign("-R", "-s", key, "-p", public)
        written = pathlib.Path(folder, "index.minisig")
        minisign("-S", "-s", key, "-m", file, "-x", written, "-t", "Starling mod index")
        minisign("-V", "-p", public, "-m", file, "-x", written)
        signature = written.read_bytes().replace(b"\r\n", b"\n")
        lines = signature.split(b"\n")
        # "ED" marks a prehashed Ed25519 signature.
        if len(lines) != 5 or lines[4] or base64.b64decode(lines[1])[:2] != b"ED":
            raise SystemExit("INDEX_KEY is not an Ed25519 key: make it with `minisign -G -E -W`")
        return signature + body, public.read_bytes().replace(b"\r\n", b"\n")


def main():
    secret = os.environ.get("INDEX_KEY", "")
    if not secret.strip():
        raise SystemExit("INDEX_KEY is not set")
    releases = json.loads(RELEASES.read_text(encoding="utf-8"))
    ids = json.loads(IDS.read_text(encoding="utf-8")) if IDS.exists() else {}
    last = json.loads(SIGNED.read_bytes().split(b"\n", 4)[4]) if SIGNED.exists() else {}
    before = {entry["id"]: entry for entry in last.get("projects", [])}
    hidden = set(yaml.safe_load(pathlib.Path("_config.yml").read_text(encoding="utf-8")).get("exclude") or [])

    projects, slots = [], {}
    for mod in sorted(releases):
        if f"_mods/{mod}.md" in hidden or not (PAGES / f"{mod}.md").exists():
            continue
        # A project's ID never changes: it is made once and stays in _data/index_ids.json.
        project_id = ids.get(mod) or "".join(secrets.choice(BASE62) for _ in range(8))
        old = before.get(project_id, {})
        try:
            entry = project(mod, releases[mod], project_id, old)
        except Exception as error:  # one broken mod must not take the others off the list
            print(f"{mod}: {error!r}; {'kept the last entry' if old else 'left out'}")
            if not old:
                continue
            entry = old
        if entry["mod"] in slots:
            print(f"{mod}: {slots[entry['mod']]} already uses the in-game id {entry['mod']}, left out")
            continue
        slots[entry["mod"]] = mod
        ids[mod] = project_id
        projects.append(entry)
        print(f"{mod}: {entry['mod']} {entry['releases'][0]['version']}")
    if not projects:
        raise SystemExit("no mod to list; leaving the index untouched")

    revoked = json.loads(REVOKED.read_text(encoding="utf-8")) if REVOKED.exists() else []
    used = {path for entry in projects for path in [entry["icon"], *(s["path"] for s in entry["screenshots"])] if path}
    for path in (OUT / "pages").glob("*/*"):
        if path.relative_to(OUT).as_posix() not in used:
            path.unlink()

    if last.get("projects") == projects and last.get("revoked") == revoked:
        print(f"{SIGNED} is already current")
        return
    now = datetime.datetime.now(datetime.timezone.utc)
    index = {
        "schema": 2,
        # The app refuses a serial lower than the last one it saw.
        "serial": max(int(time.time()), last.get("serial", 0) + 1),
        "generated": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "projects": projects,
        "revoked": revoked,
    }
    signed, public = sign(json.dumps(index, ensure_ascii=False, indent=1).encode("utf-8") + b"\n", secret)
    if PUBLIC.exists() and PUBLIC.read_bytes().split(b"\n")[1] != public.split(b"\n")[1]:
        raise SystemExit(f"INDEX_KEY is not the key in {PUBLIC}: the app would refuse the list")
    IDS.write_text(json.dumps(ids, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    OUT.mkdir(parents=True, exist_ok=True)
    PUBLIC.write_bytes(public)
    SIGNED.write_bytes(signed)
    print(f"wrote {SIGNED} with {len(projects)} mod(s)")


if __name__ == "__main__":
    main()
