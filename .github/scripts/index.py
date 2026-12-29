"""Rebuild the index data from _mods/*.md.

Every mod page names where its file is published. This reads that address,
takes the newest .smod there, and writes _data/releases.json (the download
links and checksums the site uses) and assets/mods.json (the short list the
main site reads). Mods that came in through the upload form are added as
pages first, when UPLOAD_QUEUE_URL points at the form.

Run from the repository root: python3 .github/scripts/index.py
"""

import hashlib
import io
import json
import os
import pathlib
import re
import urllib.error
import urllib.request
import zipfile

API = "https://api.github.com"
TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
QUEUE = os.environ.get("UPLOAD_QUEUE_URL", "").strip()
MODS = pathlib.Path("_mods")
OUT = pathlib.Path("_data/releases.json")
FEED = pathlib.Path("assets/mods.json")
CONFIG = pathlib.Path("_config.yml")
UA = "starling-mods-index"
LIMIT = 8 * 1024 * 1024

GITHUB = re.compile(r"^https?://(?:www\.)?github\.com/([^/\s]+)/([^/\s#?]+)/?$", re.I)
EXCLUDED = re.compile(r"^\s*-\s*_mods/([\w.-]+)\.md\s*$", re.M)


def front_matter(path):
    """Top-level keys of a markdown file's YAML front matter."""
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    data = {}
    for line in text[3:end].splitlines():
        if not line or line[0] in " \t#-":
            continue
        key, sep, value = line.partition(":")
        if not sep:
            continue
        value = value.strip()
        if value[:1] in ('"', "'"):
            value = value[1:].split(value[0], 1)[0]
        else:
            value = re.sub(r"\s+#.*$", "", value).strip()
        data[key.strip()] = value
    return data


def get(url, auth=False):
    headers = {"User-Agent": UA}
    if auth:
        headers["Accept"] = "application/vnd.github+json"
        if TOKEN:
            headers["Authorization"] = f"Bearer {TOKEN}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def api(path):
    body = get(API + path, auth=True)
    return json.loads(body) if body else None


def download(url):
    body = get(url)
    if body is None:
        raise RuntimeError("not found")
    if len(body) > LIMIT:
        raise RuntimeError("larger than 8 MB")
    return body


def package(data):
    """The meta file and the manifest inside a .smod."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
            meta = {}
            manifest = ""
            if "mod-meta.json" in names:
                meta = json.loads(archive.read("mod-meta.json").decode("utf-8"))
            if "sunrise-mod.toml" in names:
                manifest = archive.read("sunrise-mod.toml").decode("utf-8", "replace")
            return meta, manifest
    except (zipfile.BadZipFile, ValueError):
        return {}, ""


def toml_value(manifest, key):
    match = re.search(r'^\s*' + key + r'\s*=\s*"([^"]*)"', manifest, re.M)
    return match.group(1) if match else ""


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def entry_for(source, meta):
    """Where the file is, what version it is, and its checksum."""
    repo = GITHUB.match(source or "")
    if repo:
        owner, name = repo.group(1), repo.group(2).removesuffix(".git")
        release = api(f"/repos/{owner}/{name}/releases/latest")
        if release is None:
            return None, f"{owner}/{name} has no releases yet"
        assets = [item for item in release.get("assets", []) if item["name"].lower().endswith(".smod")]
        if not assets:
            return None, f"{release['tag_name']} carries no .smod asset"
        asset = assets[0]
        data = download(asset["browser_download_url"])
        url = asset["browser_download_url"]
        published_at = release.get("published_at") or ""
        tag = release["tag_name"]
    else:
        data = download(source)
        url = source
        published_at = ""
        tag = ""

    inner, manifest = package(data)
    version = inner.get("version") or toml_value(manifest, "version") or tag.rsplit("/", 1)[-1].lstrip("vV")
    return {
        "version": version,
        "tag": tag or version,
        "asset": url.rsplit("/", 1)[-1],
        "size": len(data),
        "sha256": sha256(data),
        "published_at": published_at,
        "download_url": url,
        "min_client": inner.get("min_client") or meta.get("min_client", ""),
    }, None


def image_ext(data):
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:4] == b"\x89PNG":
        return "png"
    if data[8:12] == b"WEBP":
        return "webp"
    return ""


def save_images(record):
    """The banner and screenshots the form took, under assets/mods/<id>/."""
    mod_id = record["id"]
    folder = pathlib.Path("assets/mods") / mod_id
    banner = ""
    shots = []

    if record.get("banner"):
        data = download(f"{QUEUE.rstrip('/')}/file/{mod_id}/banner")
        ext = image_ext(data)
        if ext:
            folder.mkdir(parents=True, exist_ok=True)
            name = f"banner.{ext}"
            (folder / name).write_bytes(data)
            banner = f"/assets/mods/{mod_id}/{name}"

    for number in range(1, int(record.get("screenshots") or 0) + 1):
        data = download(f"{QUEUE.rstrip('/')}/file/{mod_id}/shot-{number}")
        ext = image_ext(data)
        if not ext:
            continue
        folder.mkdir(parents=True, exist_ok=True)
        name = f"screenshot-{number}.{ext}"
        (folder / name).write_bytes(data)
        shots.append(f"/assets/mods/{mod_id}/{name}")

    return banner, shots


def page_for(record, banner="", shots=None):
    """A mod page for something that came in through the upload form."""
    description = record.get("description") or ""
    download = record["source"] or f"{QUEUE.rstrip('/')}/file/{record['id']}/package"
    lines = [
        "---",
        f"id: {json.dumps(record['id'])}",
        f"name: {json.dumps(record.get('name') or record['id'])}",
        "type: smod",
        f"summary: {json.dumps(description)}",
        f"description: {json.dumps(description)}",
        f"author: {json.dumps(record.get('author', ''))}",
        f"license: {json.dumps(record.get('license', ''))}",
        f"min_client: {json.dumps(record.get('min_client', ''))}",
        f"version: {json.dumps(record['version'])}",
    ]
    if record.get("source"):
        lines.append(f"source: {json.dumps(record['source'])}")
    if record.get("icon"):
        lines.append(f"icon: {json.dumps(record['icon'])}")
    if banner:
        lines.append(f"image: {json.dumps(banner)}")
    if shots:
        lines.append("screenshot:")
        for shot in shots:
            lines.append(f"  - {json.dumps(shot)}")
    lines += [
        "verified: false",
        f"download: {json.dumps(download)}",
        "---",
        "",
        description,
        "",
    ]
    return "\n".join(lines)


def add_pictures(page, record):
    """Pictures can land a moment after the record; put them on a page that
    was written before they arrived."""
    text = page.read_text(encoding="utf-8")
    if not record.get("banner") and not record.get("screenshots"):
        print(f"{record['id']}: already listed")
        return
    if "image:" in text or "screenshot:" in text:
        print(f"{record['id']}: already listed")
        return

    try:
        banner, shots = save_images(record)
    except (RuntimeError, urllib.error.URLError) as error:
        print(f"{record['id']}: pictures did not come through ({error})")
        return
    if not banner and not shots:
        return

    lines = []
    if banner:
        lines.append(f"image: {json.dumps(banner)}")
    if shots:
        lines.append("screenshot:")
        lines += [f"  - {json.dumps(shot)}" for shot in shots]

    end = text.find("\n---", 3)
    if end == -1:
        return
    page.write_text(text[:end] + "\n" + "\n".join(lines) + text[end:], encoding="utf-8")
    print(f"{record['id']}: pictures added to the page that was already there")


def import_queue():
    if not QUEUE:
        return
    try:
        payload = json.loads(download(QUEUE.rstrip("/") + "/queue").decode("utf-8"))
    except (RuntimeError, ValueError, urllib.error.URLError) as error:
        print(f"upload form: not reachable ({error})")
        return

    for record in payload.get("items", []):
        page = MODS / f"{record['id']}.md"
        if page.exists():
            add_pictures(page, record)
            continue
        where = record["source"] or f"{QUEUE.rstrip('/')}/file/{record['id']}/package"
        try:
            if GITHUB.match(record.get("source") or ""):
                resolved, why = entry_for(record["source"], {})
                if resolved is None:
                    print(f"{record['id']}: {why}")
                    continue
                where = resolved["download_url"]
            data = download(where)
        except (RuntimeError, urllib.error.URLError) as error:
            print(f"{record['id']}: nothing came through from {where} ({error})")
            continue
        if sha256(data) != record.get("sha256"):
            print(f"{record['id']}: the file at the source changed since it was submitted")
            continue
        try:
            banner, shots = save_images(record)
        except (RuntimeError, urllib.error.URLError) as error:
            print(f"{record['id']}: pictures did not come through ({error})")
            banner, shots = "", []
        page.write_text(page_for(record, banner, shots), encoding="utf-8")
        print(f"{record['id']}: added from the upload form")


def main():
    if not MODS.is_dir():
        raise SystemExit(f"{MODS} not found; run this from the repository root")

    import_queue()

    entries = {}
    pages = sorted(MODS.glob("*.md"))
    for page in pages:
        mod_id = page.stem
        meta = front_matter(page)
        source = meta.get("source", "")
        if not source:
            if meta.get("download"):
                print(f"{mod_id}: kept here, no address to read from")
            else:
                print(f"{mod_id}: no source, left out")
            continue
        try:
            entry, problem = entry_for(source, meta)
        except (RuntimeError, urllib.error.URLError, urllib.error.HTTPError) as error:
            print(f"{mod_id}: {source} did not answer ({error}), left out")
            continue
        if entry is None:
            print(f"{mod_id}: {problem}, left out")
            continue
        entries[mod_id] = entry
        print(f"{mod_id}: {entry['version']} from {entry['download_url']}")

    hidden = set(EXCLUDED.findall(CONFIG.read_text(encoding="utf-8"))) if CONFIG.exists() else set()
    feed = []
    for page in pages:
        mod_id = page.stem
        if mod_id in hidden:
            print(f"{mod_id}: excluded in _config.yml, left out of {FEED}")
            continue
        meta = front_matter(page)
        summary = meta.get("summary", "")
        if summary in (">", "|"):
            summary = ""
        feed.append({
            "id": mod_id,
            "name": meta.get("name") or mod_id,
            "summary": summary,
            "author": meta.get("author", ""),
            "icon": meta.get("icon", ""),
            "image": meta.get("image", ""),
            "url": f"/mods/{mod_id}/",
            "version": entries.get(mod_id, {}).get("version", "") or meta.get("version", ""),
            "verified": meta.get("verified", "false").lower() == "true",
            "min_client": entries.get(mod_id, {}).get("min_client", ""),
        })
    feed.sort(key=lambda mod: mod["name"].lower())

    if pages and not entries:
        raise SystemExit("no mod resolved to a release; leaving the files untouched")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(entries, indent=2, sort_keys=True) + "\n"
    current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
    if current == text:
        print(f"{OUT} is already current")
    else:
        OUT.write_text(text, encoding="utf-8")
        print(f"wrote {OUT} with {len(entries)} mod(s)")

    FEED.parent.mkdir(parents=True, exist_ok=True)
    feed_text = json.dumps(feed, indent=2) + "\n"
    current_feed = FEED.read_text(encoding="utf-8") if FEED.exists() else ""
    if current_feed == feed_text:
        print(f"{FEED} is already current")
    else:
        FEED.write_text(feed_text, encoding="utf-8")
        print(f"wrote {FEED} with {len(feed)} mod(s)")


if __name__ == "__main__":
    main()
