#!/usr/bin/env python3
"""Structural check of the Jekyll site (stdlib only, no Jekyll/Ruby).

Deliberately independent from any front-matter validator for _mods/ files:
this script walks the tree and verifies that the site *as wired* holds
together -- every local href/src/url() it can resolve points at a file that
exists, every {% include %} and `layout:` names an existing layout/include,
and every _mods/*.md carries the fields the templates actually consume
(derived by reading `page.<field>` / `mod.<field>` in _layouts/ and
index.html, not from a hardcoded list).

Exit code 0 = clean, 1 = problems found (each printed as `path: message`).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

TEXT_SUFFIXES = {".html", ".md", ".css", ".yml", ".yaml"}
SKIP_DIRS = {".git", "_site", "__pycache__", ".jekyll-cache", "vendor"}
EXTERNAL_SCHEMES = ("http://", "https://", "//", "mailto:", "tel:", "data:", "javascript:")

ATTR_RE = re.compile(r"""\b(?:href|src)\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
URL_RE = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^)'"]+))\s*\)""", re.I)
INCLUDE_RE = re.compile(r"""\{%-?\s*include\s+(?:"([^"]+)"|'([^']+)'|([^\s%]+))""")
LAYOUT_RE = re.compile(r"^\s*layout:\s*([A-Za-z0-9_.\-/]+)\s*$", re.M)
FIELD_RE = re.compile(r"\b(?:page|mod)\.([A-Za-z_][A-Za-z0-9_]*)")
LIQUID_RE = re.compile(r"\{\{.*?\}\}|\{%.*?%\}", re.S)
# Supplied by Jekyll for every page/document, never front matter to ask mods for.
JEKYLL_BUILTIN_FIELDS = {"url", "content", "layout", "path", "collection", "relative_path"}


def iter_text_files(root: Path):
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        yield path


def front_matter_keys(text: str):
    """Top-level YAML keys of a leading --- block (simple parser, stdlib).

    Handles plain/quoted scalars, lists of scalars and >/ | block scalars:
    only needs the key names and whether screenshot-like lists are non-empty,
    which a line scan gives us without a full YAML parser.
    """
    if not text.startswith("---"):
        return {}
    lines = text.splitlines()
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return {}
    keys = {}
    current = None
    for line in lines[1:end]:
        if re.match(r"^[A-Za-z_][^:\n]*:\s*$", line):
            current = line.split(":", 1)[0].strip()
            keys[current] = []
        elif re.match(r"^[A-Za-z_][^:\n]*:\s+\S", line):
            current = line.split(":", 1)[0].strip()
            keys[current] = [line.split(":", 1)[1].strip()]
        elif current and re.match(r"^\s+-\s+\S", line):
            keys[current].append(line.strip()[1:].strip())
        elif current and re.match(r"^\s+\S", line) and ":" not in line.split()[0]:
            pass  # continuation of a > / | block scalar
    return keys


def template_consumed_fields(root: Path):
    """Fields templates consume, excluding Jekyll/Drops built-ins."""
    fields = set()
    sources = list((root / "_layouts").glob("*.html")) + list((root / "_includes").glob("*.html"))
    index = root / "index.html"
    if index.is_file():
        sources.append(index)
    for path in sources:
        if not path.is_file():
            continue
        for m in FIELD_RE.finditer(path.read_text(encoding="utf-8", errors="ignore")):
            if m.group(1) not in JEKYLL_BUILTIN_FIELDS:
                fields.add(m.group(1))
    return fields


def is_external(ref: str) -> bool:
    ref = ref.strip()
    if not ref or ref.startswith("#"):
        return True
    return ref.lower().startswith(EXTERNAL_SCHEMES)


def strip_liquid(ref: str) -> str:
    """`{{ '/x.css' | relative_url }}` -> `/x.css`; dynamic -> '' (unresolvable)."""
    m = re.match(r"^\s*\{\{\s*(['\"])(.*?)\1\s*(?:\|[^}]*)?\}\}\s*$", ref, re.S)
    if m:
        return m.group(2)
    if "{{" in ref or "{%" in ref:
        return ""
    return ref.strip()


def resolve_local(root: Path, base_dir: Path, ref: str):
    """Return (path, ok) for a local ref, or (None, True) if not checkable."""
    ref = strip_liquid(ref)
    if not ref or is_external(ref):
        return None, True
    parsed = urlparse(ref)
    path_part = unquote(parsed.path)
    if not path_part:
        return None, True
    if path_part.startswith("/"):
        return root / path_part.lstrip("/"), None
    return (base_dir / path_part), None


def looks_like_file(path_part: str) -> bool:
    # Directory-like refs ('/', 'foo/') are routes, not files: skip.
    return bool(path_part) and not path_part.endswith("/")


def check(root: Path):
    root = root.resolve()
    problems = []

    def report(rel, msg):
        problems.append(f"{rel}: {msg}")

    fields = template_consumed_fields(root)

    # 1. Local href/src/url() targets must exist.
    for path in iter_text_files(root):
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8", errors="ignore")
        refs = []
        for m in ATTR_RE.finditer(text):
            refs.append(m.group(1) or m.group(2) or "")
        if path.suffix.lower() == ".css":
            for m in URL_RE.finditer(text):
                refs.append(next(g for g in m.groups() if g is not None))
        for raw in refs:
            ref = strip_liquid(raw)
            if not ref or is_external(ref):
                continue
            parsed_path = unquote(urlparse(ref).path)
            if "{{" in parsed_path or not looks_like_file(parsed_path):
                continue
            # Root-absolute refs are relative to the Jekyll baseurl root,
            # i.e. this repo root (e.g. /assets/...). '/' alone is a route.
            if parsed_path.startswith("/") and parsed_path.strip("/") == "":
                continue
            if parsed_path.startswith("/"):
                target = (root / parsed_path.lstrip("/")).resolve()
            else:
                target = (path.parent / parsed_path).resolve()
            try:
                target_rel = target.relative_to(root)
            except ValueError:
                report(rel, f"broken local reference '{raw}' (escapes the site root)")
                continue
            if not target.exists():
                # Jekyll pages: a ref like /mods/foo/ maps to _mods/foo.md
                stem_rel = target_rel.as_posix().strip("/")
                plain = root / (stem_rel + ".md")
                html = root / (stem_rel + ".html")
                plain2 = root / stem_rel
                if plain.exists() or html.exists() or plain2.exists():
                    continue
                report(rel, f"broken local reference '{raw}' (missing: {target_rel.as_posix()})")

        # 2. {% include x %} must exist in _includes/.
        for m in INCLUDE_RE.finditer(text):
            name = next(g for g in m.groups() if g)
            if "{{" in name:
                continue
            if not (root / "_includes" / name).exists():
                report(rel, f"missing include '{name}'")

        # 3. layout: in front matter must exist in _layouts/.
        for m in LAYOUT_RE.finditer(text.split("---", 2)[1] if text.startswith("---") else ""):
            name = m.group(1)
            if not (root / "_layouts" / f"{name}.html").exists():
                report(rel, f"missing layout '{name}'")

    # 4. Every _mods/*.md carries the fields the templates consume.
    #    Conditional fields (only used under {% if page.x %}) are optional:
    #    the template renders nothing when absent. Detect them by scanning
    #    {% if page.<field> %} / {% if mod.<field> %}.
    mod_layout = (root / "_layouts" / "mod.html")
    conditional = set()
    if mod_layout.is_file():
        mtext = mod_layout.read_text(encoding="utf-8", errors="ignore")
        conditional = set(re.findall(r"\{%-?\s*if\s+(?:page|mod)\.([A-Za-z_][A-Za-z0-9_]*)", mtext))
    required = fields - conditional

    mods_dir = root / "_mods"
    if mods_dir.is_dir():
        for path in sorted(mods_dir.glob("*.md")):
            rel = path.relative_to(root).as_posix()
            keys = front_matter_keys(path.read_text(encoding="utf-8", errors="ignore"))
            for field in sorted(required):
                if field not in keys or not keys[field]:
                    report(rel, f"missing required field '{field}' consumed by templates")
            # Local icon/screenshot paths must exist as files.
            values = []
            for key in ("icon", "screenshot"):
                values.extend(keys.get(key, []))
            for val in values:
                v = val.strip("'\",")
                if not v or is_external(v) or "{{" in v:
                    continue
                p = unquote(urlparse(v).path)
                if not looks_like_file(p):
                    continue
                target = ((root / p.lstrip("/")) if p.startswith("/") else (mods_dir / p)).resolve()
                kind = "icon" if v in keys.get("icon", []) else "screenshot"
                try:
                    target.relative_to(root)
                except ValueError:
                    report(rel, f"broken local {kind} reference '{v}' (escapes the site root)")
                    continue
                if not target.exists():
                    report(rel, f"broken local {kind} reference '{v}'")

    return problems


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    root = Path(argv[0]) if argv else Path(__file__).resolve().parent.parent
    problems = check(root)
    if problems:
        print(f"check_site: {len(problems)} problem(s) in {root}:")
        for p in problems:
            print(f"  - {p}")
        return 1
    print(f"check_site: OK ({root})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
