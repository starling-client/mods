#!/usr/bin/env python3
"""Validate the front matter of every mod in ``_mods/``.

Usage:
    python3 tools/validate_mods.py [ROOT]
    python3 tools/validate_mods.py --mods-dir PATH --root PATH

ROOT defaults to the repository root (the parent of this script's folder)
and ``_mods`` is looked up inside it. Exit status is 0 when there are no
errors (warnings are allowed), 1 when any check fails, and 2 for usage or
I/O problems. Only the Python standard library is used, so no installation
step is needed before running it.

The rules enforced here are documented in README.md ("How to add a mod").
They were derived from the front matter of the existing mods and from the
fields the layouts actually consume (``_layouts/mod.html``,
``_includes/head.html`` and ``index.html``); nothing is hardcoded to
specific mod names or URLs.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

REQUIRED_STRING_FIELDS = ("id", "name", "type", "summary", "description", "author", "license", "icon")
OPTIONAL_FIELDS = ("image", "screenshot", "source", "download")
KNOWN_FIELDS = frozenset(REQUIRED_STRING_FIELDS + OPTIONAL_FIELDS + ("layout",))

# Values of ``type`` seen in the index so far. Anything else is only a
# warning, because the historical sample size is one and a new mod type
# should extend this set (and the README) rather than be rejected.
KNOWN_TYPES = frozenset({"smod"})

ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
KEY_PATTERN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_-]*):(?:[ \t]+(.*))?[ \t]*$")
INT_PATTERN = re.compile(r"^[+-]?[0-9]+$")
FLOAT_PATTERN = re.compile(r"^[+-]?([0-9]+\.[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?$")

NULL_WORDS = {"~", "null", "Null", "NULL", ""}
BOOL_WORDS = {"true": True, "True": True, "TRUE": True,
              "false": False, "False": False, "FALSE": False}
UNSUPPORTED_STARTERS = "[{*&!%@`|"


@dataclass(frozen=True)
class Issue:
    severity: str  # "error" or "warning"
    path: Path
    message: str

    def render(self, root: Path) -> str:
        try:
            shown = self.path.relative_to(root)
        except ValueError:
            shown = self.path
        return f"{self.severity.upper():7} {shown}: {self.message}"


class FrontMatterError(Exception):
    """Raised when a file's front matter cannot be parsed at all."""


def _plain_scalar(token: str, where: str) -> object:
    """Convert an unquoted YAML token to a Python value, YAML-style.

    Only the core scalar types matter here: nulls, booleans and numbers are
    returned as their Python equivalents so the type checks can reject them
    for string fields instead of silently treating them as text.
    """
    token = token.strip()
    if token in NULL_WORDS:
        return None
    if token in BOOL_WORDS:
        return BOOL_WORDS[token]
    if INT_PATTERN.match(token):
        return int(token)
    if FLOAT_PATTERN.match(token):
        return float(token)
    if token and token[0] in UNSUPPORTED_STARTERS:
        raise FrontMatterError(
            f"{where}: unsupported YAML construct starting with {token[0]!r}. "
            "This validator supports plain/quoted scalars, lists of scalars "
            "and > or | block scalars; please rewrite the value in one of "
            "those forms."
        )
    return token


def _strip_inline_comment(text: str) -> str:
    """Drop a trailing `` # comment`` from a plain (unquoted) scalar."""
    index = text.find(" #")
    return text[:index] if index != -1 else text


def _parse_quoted(token: str, where: str) -> str:
    token = token.strip()
    quote = token[0]
    if quote == '"':
        # Enough of YAML double-quoting for this index: handle the common
        # escapes and reject anything unterminated instead of guessing.
        out: list[str] = []
        i = 1
        while i < len(token):
            char = token[i]
            if char == "\\" and i + 1 < len(token):
                nxt = token[i + 1]
                out.append({"n": "\n", "t": "\t", '"': '"', "\\": "\\"}.get(nxt, "\\" + nxt))
                i += 2
            elif char == '"':
                if token[i + 1:].strip():
                    raise FrontMatterError(f"{where}: unexpected text after closing quote.")
                return "".join(out)
            else:
                out.append(char)
                i += 1
        raise FrontMatterError(f"{where}: unterminated double-quoted string.")
    # Single-quoted YAML strings escape a quote by doubling it.
    end = token.find("'", 1)
    while end != -1 and end + 1 < len(token) and token[end + 1] == "'":
        end = token.find("'", end + 2)
    if end == -1:
        raise FrontMatterError(f"{where}: unterminated single-quoted string.")
    if token[end + 1:].strip():
        raise FrontMatterError(f"{where}: unexpected text after closing quote.")
    return token[1:end].replace("''", "'")


def _parse_scalar(token: str, where: str) -> object:
    token = token.strip()
    if token.startswith(('"', "'")):
        return _parse_quoted(token, where)
    return _plain_scalar(_strip_inline_comment(token), where)


def _parse_flow_list(token: str, where: str) -> list[object]:
    if not token.rstrip().endswith("]"):
        raise FrontMatterError(f"{where}: unterminated flow list; missing ']'.")
    inner = token.strip()[1:].rstrip()[:-1].strip()
    if not inner:
        return []
    items: list[object] = []
    current = ""
    quote: str | None = None
    i = 0
    while i < len(inner):
        char = inner[i]
        if quote:
            current += char
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
            current += char
        elif char == ",":
            items.append(_parse_scalar(current, where))
            current = ""
        else:
            current += char
        i += 1
    if quote:
        raise FrontMatterError(f"{where}: unterminated quoted string in flow list.")
    items.append(_parse_scalar(current, where))
    return items


BLOCK_SCALAR_STYLES = (">", "|-", "|+", ">-", ">+", "|", ">-", "|")


def parse_front_matter(text: str, source: str) -> dict[str, object]:
    """Parse the ``---`` block at the top of ``source``.

    Supports exactly the subset of YAML this index uses: plain, single- or
    double-quoted scalars, lists of scalars (block or flow style) and
    ``>``/``|`` block scalars. Anything else raises :class:`FrontMatterError`
    with a message explaining what to rewrite, rather than misparsing silently.
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff").split("\n")
    if not lines or lines[0].strip() != "---":
        raise FrontMatterError(
            "file does not start with a '---' front matter delimiter; "
            "every mod must begin with a YAML front matter block."
        )
    closing = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            closing = index
            break
    if closing is None:
        raise FrontMatterError("front matter is never closed; add a closing '---' line.")

    body = lines[1:closing]
    data: dict[str, object] = {}
    i = 0
    while i < len(body):
        raw = body[i]
        where = f"{source} line {i + 2}"
        if not raw.strip() or raw.lstrip().startswith("#"):
            i += 1
            continue
        if raw[0] in " \t":
            raise FrontMatterError(
                f"{where}: unexpected indentation ({raw.strip()!r}); top-level keys "
                "must start in column 1."
            )
        match = KEY_PATTERN.match(raw)
        if not match:
            raise FrontMatterError(
                f"{where}: expected 'key: value' but found {raw.strip()!r}. "
                "Check for a missing colon or stray leading characters."
            )
        key, token = match.group(1), (match.group(2) or "").strip()
        if key in data:
            raise FrontMatterError(f"{where}: duplicate key {key!r} in front matter.")
        i += 1

        if token[:1] in (">", "|") and re.fullmatch(r"[>|][+-]?[0-9]*", token):
            block: list[str] = []
            indent: int | None = None
            while i < len(body) and (not body[i].strip() or body[i][0] in " \t"):
                if body[i].strip():
                    current_indent = len(body[i]) - len(body[i].lstrip(" "))
                    indent = current_indent if indent is None else min(indent, current_indent)
                block.append(body[i])
                i += 1
            if indent is None:
                data[key] = "" if token.startswith(">") else ""
            else:
                stripped = [line[indent:] if line.strip() else "" for line in block]
                if token.startswith(">"):
                    data[key] = " ".join(part.strip() for part in stripped if part.strip())
                else:
                    data[key] = "\n".join(stripped).strip("\n")
            continue

        if token.startswith("["):
            value_text = token
            while not value_text.rstrip().endswith("]") and i < len(body):
                value_text += " " + body[i].strip()
                i += 1
            data[key] = _parse_flow_list(value_text, where)
            continue

        if token:
            data[key] = _parse_scalar(token, where)
            continue

        # Empty value: either an indented list of scalars follows, or the
        # value is genuinely empty (null).
        items: list[object] = []
        save = i
        while i < len(body):
            item_raw = body[i]
            if not item_raw.strip():
                i += 1
                continue
            if item_raw[0] not in " \t":
                break
            stripped_item = item_raw.strip()
            if stripped_item == "-" or stripped_item.startswith("- "):
                if stripped_item[1:].strip()[:1] in ("{", "["):
                    raise FrontMatterError(
                        f"{where}: nested collections are not supported; "
                        f"list items of {key!r} must be plain scalars or URLs."
                    )
                items.append(_parse_scalar(stripped_item[1:], f"{source} line {i + 2}"))
                i += 1
            else:
                raise FrontMatterError(
                    f"{source} line {i + 2}: unexpected indented line {stripped_item!r} "
                    f"under key {key!r}; nested mappings are not used in this index."
                )
        data[key] = items if items else None
        if not items:
            i = save
    return data


@dataclass
class Report:
    issues: list[Issue] = field(default_factory=list)

    def error(self, path: Path, message: str) -> None:
        self.issues.append(Issue("error", path, message))

    def warn(self, path: Path, message: str) -> None:
        self.issues.append(Issue("warning", path, message))

    @property
    def errors(self) -> list[Issue]:
        return [issue for issue in self.issues if issue.severity == "error"]


def describe(value: object) -> str:
    if isinstance(value, str):
        return f"string {value!r}"
    if isinstance(value, list):
        return "a list"
    if value is None:
        return "empty (nothing after the colon)"
    return f"{type(value).__name__} {value!r}"


def check_url_or_path(value: object, key: str, path: Path, root: Path, report: Report) -> None:
    """Validate one URL/path field: well-formed http(s) URL or existing file."""
    if not isinstance(value, str) or not value.strip():
        report.error(path, f"field {key!r} must be a non-empty string, got {describe(value)}.")
        return
    value = value.strip()
    if any(char.isspace() for char in value):
        report.error(path, f"field {key!r} value {value!r} contains whitespace; URLs must not contain spaces (encode them as %20).")
        return
    if "\\" in value:
        report.error(path, f"field {key!r} value {value!r} contains a backslash; use forward slashes.")
        return
    parsed = urlparse(value)
    if parsed.scheme in ("http", "https"):
        if not parsed.netloc or any(char in parsed.netloc for char in " \t"):
            report.error(path, f"field {key!r} value {value!r} is not a well-formed URL; an http(s) URL needs a host, e.g. https://example.com/image.png.")
        return
    if parsed.scheme:
        report.error(path, f"field {key!r} value {value!r} uses unsupported scheme {parsed.scheme!r}; use http:// or https://, or a path to a file inside this repository.")
        return
    if value.startswith("//"):
        report.error(path, f"field {key!r} value {value!r} is protocol-relative; spell out the scheme (https://...).")
        return
    # Local reference: must point at a file that exists in the repository.
    local = value.lstrip("/")
    if not local or ".." in Path(local).parts:
        report.error(path, f"field {key!r} value {value!r} must be an http(s) URL or a path inside this repository, without '..'.")
        return
    if not (root / local).is_file():
        report.error(path, f"field {key!r} references {value!r}, but no such file exists in the repository (looked for {local!r}). Either fix the path or host the file and use its https:// URL.")


def validate_file(path: Path, root: Path, report: Report, seen_ids: dict[str, Path]) -> None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        report.error(path, f"cannot read file as UTF-8: {exc}")
        return
    try:
        data = parse_front_matter(text, path.name)
    except FrontMatterError as exc:
        report.error(path, str(exc))
        return

    for key in REQUIRED_STRING_FIELDS:
        if key not in data:
            report.error(path, f"missing required field {key!r}; every mod must define it (see README.md).")
            continue
        value = data[key]
        # ``screenshot``-style lists under a string field are a common copy-paste slip.
        if not isinstance(value, str) or not value.strip():
            report.error(path, f"field {key!r} must be a non-empty string, got {describe(value)}; quote text values if they look like numbers or booleans.")
    for key in sorted(set(data) - KNOWN_FIELDS):
        report.warn(path, f"unknown field {key!r}; Jekyll will expose it but no template uses it. Remove it or document it in README.md.")

    mod_id = data.get("id")
    if isinstance(mod_id, str) and mod_id.strip():
        mod_id = mod_id.strip()
        if not ID_PATTERN.match(mod_id):
            report.error(path, f"field 'id' value {mod_id!r} is not a valid slug; use lowercase letters, digits, '-' and '_' (e.g. 'examplemod').")
        if mod_id in seen_ids:
            report.error(path, f"duplicate id {mod_id!r}; already used by {seen_ids[mod_id].name}. Ids must be unique across _mods/.")
        else:
            seen_ids[mod_id] = path
        stem = path.stem
        if mod_id != stem:
            report.error(path, f"field 'id' is {mod_id!r} but the file is named {path.name!r}; the page URL comes from the file name (/mods/{stem}/), so keep id and file name identical.")

    mod_type = data.get("type")
    if isinstance(mod_type, str) and mod_type.strip() and mod_type.strip() not in KNOWN_TYPES:
        report.warn(path, f"field 'type' value {mod_type.strip()!r} has not been seen before (known: {', '.join(sorted(KNOWN_TYPES))}); introduce it deliberately and document it in README.md.")

    layout = data.get("layout")
    if layout is not None and layout != "mod":
        report.warn(path, f"field 'layout' is {layout!r}; _config.yml already defaults mods to the 'mod' layout, so this override is probably a mistake.")

    icon = data.get("icon")
    if isinstance(icon, str) and icon.strip():
        check_url_or_path(icon, "icon", path, root, report)

    for key in ("source", "download", "image"):
        if key in data and data[key] is not None:
            check_url_or_path(data[key], key, path, root, report)

    if "screenshot" in data and data["screenshot"] is not None:
        shots = data["screenshot"]
        if isinstance(shots, str):
            report.error(path, "field 'screenshot' must be a list of URLs, one per '- ...' line, not a single string; add '-' before the URL or wrap it in [ ... ].")
        elif not isinstance(shots, list):
            report.error(path, f"field 'screenshot' must be a list of URLs, got {describe(shots)}.")
        elif not shots:
            report.error(path, "field 'screenshot' is an empty list; either add at least one screenshot or remove the field.")
        else:
            for shot in shots:
                check_url_or_path(shot, "screenshot", path, root, report)


def validate(mods_dir: Path, root: Path) -> Report:
    report = Report()
    if not mods_dir.is_dir():
        report.error(mods_dir, "directory does not exist; expected the _mods/ folder of the site.")
        return report
    files = sorted(p for p in mods_dir.iterdir() if p.is_file())
    mod_files = [p for p in files if p.suffix == ".md"]
    for stray in files:
        if stray.suffix != ".md":
            report.warn(stray, "files in _mods/ should be Markdown (.md); Jekyll would publish this as a static file inside the mods collection.")
    if not mod_files:
        report.error(mods_dir, "no .md files found; the index would be empty.")
    seen_ids: dict[str, Path] = {}
    for path in mod_files:
        stem = path.stem
        if not ID_PATTERN.match(stem):
            report.warn(path, f"file name {path.name!r} is not a lowercase slug; the public URL /mods/{stem}/ comes from this name, so prefer lowercase letters, digits, '-' and '_'.")
        validate_file(path, root, report, seen_ids)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate the _mods/ front matter of this Jekyll site.")
    parser.add_argument("root", nargs="?", type=Path, default=None,
                        help="repository root containing _mods/ (default: parent of tools/)")
    parser.add_argument("--root", dest="root_flag", type=Path, default=None,
                        help="same as the positional ROOT argument")
    parser.add_argument("--mods-dir", type=Path, default=None,
                        help="mods directory to validate (default: <root>/_mods)")
    args = parser.parse_args(argv)
    if args.root is not None and getattr(args, "root_flag", None) is not None:
        parser.error("give the repository root only once (positional ROOT or --root)")
    chosen_root = args.root_flag or args.root

    root = (chosen_root or Path(__file__).resolve().parent.parent).resolve()
    mods_dir = (args.mods_dir or root / "_mods").resolve()
    if not root.is_dir():
        print(f"error: root {root} does not exist.", file=sys.stderr)
        return 2

    report = validate(mods_dir, root)
    for issue in report.issues:
        print(issue.render(root))
    checked = len([p for p in mods_dir.iterdir() if p.suffix == ".md"]) if mods_dir.is_dir() else 0
    if report.errors:
        print(f"\nFAILED: {len(report.errors)} error(s), {len(report.issues) - len(report.errors)} warning(s), in {checked} mod file(s).")
        return 1
    print(f"OK: {checked} mod file(s) checked, {len(report.issues)} warning(s), no errors.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
