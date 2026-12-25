#!/usr/bin/env python3
"""Tests for validate_mods.py.

Run with either of:
    python3 -m unittest discover -s tools -p 'test_*.py'
    python3 tools/test_validate_mods.py

Every test builds a temporary mini-repository: a fresh ``_mods/`` folder
containing generated mod files, an ``assets/`` folder for local-reference
checks, and the validator run against it. Expected results are stated as
independently written properties of each case (which field must be named in
an error, which exit status must come back, whether the case is a warning
or an error), never copied back out of the validator's own output, so a
regression in the rules cannot silently "pass" by matching itself.
Subprocess runs additionally prove that the ``--mods-dir``/root plumbing
and exit codes work the way a contributor invoking the script would see
them.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
VALIDATOR = HERE / "validate_mods.py"
sys.path.insert(0, str(HERE))
import validate_mods  # noqa: E402

VALID_MOD = """---
id: {slug}
name: {name}
type: smod
summary: "A generated test mod for the validator."
description: >
  A generated test mod used only
  to exercise the validator.
author: tester
license: MIT
source: "https://example.com/{slug}"
icon: "https://example.com/{slug}/icon.png"
image: "https://example.com/{slug}/banner.png"
screenshot:
  - "https://example.com/{slug}/shot.png"
download: "https://example.com/{slug}/releases"
---

Body text.
"""


def mod(slug: str = "goodmod", name: str = "Good Mod", **overrides: str) -> str:
    """Render a mod, optionally replacing the *value* of a field.

    Each override is the raw YAML that goes after ``key:`` on that line
    (including any quotes), or a string starting with a newline for a
    multi-line value such as a block scalar or a list. The helper rebuilds
    the ``key:`` prefix itself, so tests cannot accidentally drop it.
    """
    text = VALID_MOD.format(slug=slug, name=name)
    for key, value in overrides.items():
        replacement = f"{key}:{value}" if value.startswith("\n") else f"{key}: {value}"
        pattern = re.compile(rf"^{re.escape(key)}:.*(?:\n[ \t]+.*)*$", re.MULTILINE)
        text, count = pattern.subn(lambda _m: replacement, text, count=1)
        assert count == 1, f"override for {key!r} did not match any line"
    return text


def drop_field(text: str, key: str) -> str:
    """Remove a field together with any indented continuation lines."""
    pattern = re.compile(rf"^{re.escape(key)}:.*(?:\n[ \t]+.*)*\n?", re.MULTILINE)
    text, count = pattern.subn("", text, count=1)
    assert count == 1, f"no field {key!r} to drop"
    return text


class ValidatorCases(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.mods = self.root / "_mods"
        self.mods.mkdir()
        (self.root / "assets" / "img").mkdir(parents=True)
        (self.root / "assets" / "img" / "local-icon.png").write_bytes(b"png")

    def run_in_process(self) -> validate_mods.Report:
        return validate_mods.validate(self.mods, self.root)

    def errors(self, report: validate_mods.Report) -> list[str]:
        return [i.message for i in report.errors]

    def assert_detected(self, needle: str) -> validate_mods.Report:
        """At least one error must mention ``needle`` (case-insensitive)."""
        report = self.run_in_process()
        messages = self.errors(report)
        self.assertTrue(messages, f"expected errors mentioning {needle!r}, got none")
        self.assertTrue(
            any(needle.lower() in m.lower() for m in messages),
            f"expected an error mentioning {needle!r}; got: {messages}",
        )
        return report

    def write(self, name: str, text: str) -> Path:
        path = self.mods / name
        path.write_text(text, encoding="utf-8")
        return path

    # -- the happy path -----------------------------------------------------

    def test_valid_mod_passes_with_zero_issues(self) -> None:
        self.write("goodmod.md", mod())
        report = self.run_in_process()
        self.assertEqual(report.issues, [])

    def test_local_relative_icon_that_exists_passes(self) -> None:
        self.write("goodmod.md", mod(icon='"/assets/img/local-icon.png"'))
        report = self.run_in_process()
        self.assertEqual(report.issues, [])

    def test_image_is_optional(self) -> None:
        self.write("goodmod.md", drop_field(mod(), "image"))
        report = self.run_in_process()
        self.assertEqual(report.issues, [])

    def test_local_relative_image_that_exists_passes(self) -> None:
        self.write("goodmod.md", mod(image='"/assets/img/local-icon.png"'))
        report = self.run_in_process()
        self.assertEqual(report.issues, [])

    def test_unknown_type_is_warning_not_error(self) -> None:
        self.write("goodmod.md", mod(type="texturepack"))
        report = self.run_in_process()
        self.assertEqual(report.errors, [])
        self.assertTrue(any("type" in i.message for i in report.issues))

    def test_unknown_field_is_warning_not_error(self) -> None:
        self.write("goodmod.md", mod().replace("license: MIT", "license: MIT\nfrobnicate: yes"))
        report = self.run_in_process()
        self.assertEqual(report.errors, [])
        self.assertTrue(any("frobnicate" in i.message for i in report.issues))

    # -- missing / empty / wrongly typed required fields --------------------

    def test_missing_required_field_detected(self) -> None:
        for key in validate_mods.REQUIRED_STRING_FIELDS:
            with self.subTest(missing=key):
                self.write("goodmod.md", drop_field(mod(), key))
                self.assert_detected(f"missing required field '{key}'")

    def test_missing_summary_detected(self) -> None:
        self.write("goodmod.md", drop_field(mod(), "summary"))
        self.assert_detected("missing required field 'summary'")

    def test_empty_required_field_detected(self) -> None:
        for key in ("name", "author", "license", "summary", "description"):
            with self.subTest(empty=key):
                self.write("goodmod.md", mod(**{key: "" if key != "description" else "\n  "}))
                self.assert_detected(key)

    def test_number_where_string_expected_detected(self) -> None:
        self.write("goodmod.md", mod(license="42"))
        self.assert_detected("license")

    def test_boolean_where_string_expected_detected(self) -> None:
        self.write("goodmod.md", mod(author="true"))
        self.assert_detected("author")

    def test_list_where_string_expected_detected(self) -> None:
        self.write("goodmod.md", mod(name='\n  - Not A String'))
        self.assert_detected("name")

    # -- screenshot shape ----------------------------------------------------

    def test_screenshot_as_single_string_detected(self) -> None:
        self.write("goodmod.md", mod(screenshot='"https://example.com/shot.png"'))
        self.assert_detected("screenshot")

    def test_screenshot_empty_list_detected(self) -> None:
        self.write("goodmod.md", mod(screenshot="[]"))
        self.assert_detected("screenshot")

    # -- URLs -----------------------------------------------------------------

    def test_malformed_urls_detected(self) -> None:
        bad_values = [
            ("icon", '"https://"'),
            ("icon", '"http://exa mple.com/icon.png"'),
            ("icon", '"ftp://example.com/icon.png"'),
            ("icon", '"//example.com/icon.png"'),
            ("source", '"not a url"'),
            ("download", '"https://example.com/re leases"'),
            ("image", '"https://"'),
            ("image", '"ftp://example.com/banner.png"'),
            ("image", '"not a url"'),
        ]
        for field, value in bad_values:
            with self.subTest(value=value):
                self.write("goodmod.md", mod(**{field: value}))
                self.assert_detected(field)

    def test_missing_local_file_detected(self) -> None:
        self.write("goodmod.md", mod(icon='"/assets/img/does-not-exist.png"'))
        self.assert_detected("assets/img/does-not-exist.png")

    def test_missing_local_image_detected(self) -> None:
        self.write("goodmod.md", mod(image='"/assets/img/does-not-exist.png"'))
        self.assert_detected("assets/img/does-not-exist.png")

    def test_parent_directory_escape_detected(self) -> None:
        self.write("goodmod.md", mod(icon='"../secret.png"'))
        self.assert_detected("icon")

    # -- ids -------------------------------------------------------------------

    def test_duplicate_id_detected(self) -> None:
        self.write("first.md", mod(slug="first"))
        self.write("second.md", mod(slug="first"))  # same id, different file name
        self.assert_detected("duplicate id 'first'")

    def test_id_mismatch_with_filename_detected(self) -> None:
        self.write("othername.md", mod(slug="goodmod"))
        self.assert_detected("file is named")

    def test_invalid_id_slug_detected(self) -> None:
        self.write("Bad Slug.md", mod(slug="Bad Slug!"))
        self.assert_detected("id")

    # -- front matter structure -------------------------------------------------

    def test_no_front_matter_detected(self) -> None:
        self.write("goodmod.md", "# Just a heading\n\nNo front matter here.\n")
        self.assert_detected("front matter")

    def test_unclosed_front_matter_detected(self) -> None:
        self.write("goodmod.md", mod().replace("\n---\n", "\n", 1))
        self.assert_detected("never closed")

    def test_duplicate_key_detected(self) -> None:
        self.write("goodmod.md", mod().replace("license: MIT", "license: MIT\nlicense: GPL-3.0"))
        self.assert_detected("duplicate key 'license'")

    def test_garbage_line_detected(self) -> None:
        self.write("goodmod.md", mod().replace("license: MIT", "license MIT"))
        self.assert_detected("expected 'key: value'")

    def test_unterminated_quote_detected(self) -> None:
        self.write("goodmod.md", mod(name='"Unterminated'))
        self.assert_detected("unterminated")

    def test_nested_mapping_rejected_with_actionable_message(self) -> None:
        self.write("goodmod.md", mod().replace(
            "license: MIT", "license:\n  spdx: MIT"
        ))
        report = self.assert_detected("license")
        self.assertTrue(
            any("nested" in m.lower() for m in self.errors(report)),
            f"expected a 'nested' explanation; got {self.errors(report)}",
        )

    # -- directory level ---------------------------------------------------------

    def test_empty_mods_dir_detected(self) -> None:
        self.assert_detected("no .md files")

    def test_non_markdown_file_warns(self) -> None:
        self.write("goodmod.md", mod())
        (self.mods / "notes.txt").write_text("hello\n", encoding="utf-8")
        report = self.run_in_process()
        self.assertEqual(report.errors, [])
        self.assertTrue(any("notes.txt" in i.path.name for i in report.issues))

    # -- end to end through the CLI ----------------------------------------------

    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(VALIDATOR), *args],
            capture_output=True, text=True, timeout=60, check=False,
        )

    def test_cli_valid_repo_exits_zero(self) -> None:
        self.write("goodmod.md", mod())
        result = self.run_cli("--mods-dir", str(self.mods), "--root", str(self.root))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("OK:", result.stdout)

    def test_cli_broken_repo_exits_one_with_readable_message(self) -> None:
        self.write("goodmod.md", drop_field(mod(), "license"))
        result = self.run_cli("--mods-dir", str(self.mods), "--root", str(self.root))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("ERROR", result.stdout)
        self.assertIn("license", result.stdout)
        self.assertNotIn("Traceback", result.stdout + result.stderr)

    def test_cli_positional_root_argument(self) -> None:
        self.write("goodmod.md", mod())
        result = self.run_cli(str(self.root))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
