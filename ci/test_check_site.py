#!/usr/bin/env python3
"""Tests for ci/check_site.py (unittest, stdlib only).

Run: python3 -m unittest discover -s ci -v   (or: python3 ci/test_check_site.py)
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_site  # noqa: E402


def write(root: Path, rel: str, content: str):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def make_site(root: Path):
    """Minimal valid site mirroring the real templates' consumed fields."""
    write(root, "_includes/head.html",
          '<link rel="stylesheet" href="{{ \'/assets/css/style.css\' | relative_url }}">\n')
    write(root, "_layouts/default.html",
          "<html><head>{% include head.html %}</head><body>{{ content }}</body></html>\n")
    write(root, "_layouts/mod.html",
          "---\nlayout: default\n---\n"
          '<img src="{{ page.icon | relative_url }}">\n'
          "<h1>{{ page.name }}</h1><p>{{ page.description | strip }}</p>\n"
          "<dl><dt>Author</dt><dd>{{ page.author }}</dd>"
          "<dt>License</dt><dd>{{ page.license }}</dd>"
          "<dt>Type</dt><dd>{{ page.type }}</dd></dl>\n"
          "{% if page.screenshot %}{% for s in page.screenshot %}"
          '<img src="{{ screenshot | relative_url }}">{% endfor %}{% endif %}\n'
          "{% if page.source %}<a href=\"{{ page.source }}\">Source</a>{% endif %}\n"
          "{% if page.download %}<a href=\"{{ page.download }}\">Download</a>{% endif %}\n")
    write(root, "index.html",
          "---\nlayout: default\n---\n"
          "{% for mod in site.mods %}<a href=\"{{ mod.url | relative_url }}\">"
          "{% if mod.icon %}<img src=\"{{ mod.icon | relative_url }}\">{% endif %}"
          "<h2>{{ mod.name }}</h2></a><p>{{ mod.description | strip }}</p>"
          "<span>BY {{ mod.author }}</span>{% endfor %}\n")
    write(root, "assets/css/style.css",
          "@font-face{src:url('../fonts/InterVar-latin.woff2') format('woff2')}\n")
    write(root, "assets/fonts/InterVar-latin.woff2", "fake-font")
    write(root, "_mods/examplemod.md",
          "---\n"
          "id: examplemod\n"
          'name: "Example Mod"\n'
          "type: smod\n"
          "description: >\n  an example\n"
          "author: aiadam36\n"
          "license: MIT\n"
          'icon: "https://example.com/icon.png"\n'
          "screenshot:\n"
          '  - "https://example.com/shot.png"\n'
          "---\nBody.\n")
    return root


class CheckSiteTests(unittest.TestCase):
    def test_valid_site_passes(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_site(Path(d))
            self.assertEqual(check_site.check(root), [])

    def test_broken_local_stylesheet_is_detected(self):
        # The "must fail" fixture: a real broken href must be reported.
        with tempfile.TemporaryDirectory() as d:
            root = make_site(Path(d))
            write(root, "_includes/head.html",
                  '<link rel="stylesheet" href="/assets/css/nope.css">\n')
            problems = check_site.check(root)
            self.assertTrue(any("nope.css" in p for p in problems), problems)

    def test_broken_css_url_is_detected(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_site(Path(d))
            write(root, "assets/css/style.css",
                  "@font-face{src:url('../fonts/missing.woff2')}\n")
            problems = check_site.check(root)
            self.assertTrue(any("missing.woff2" in p for p in problems), problems)

    def test_missing_include_is_detected(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_site(Path(d))
            write(root, "_layouts/default.html",
                  "<html>{% include nope.html %}{{ content }}</html>\n")
            problems = check_site.check(root)
            self.assertTrue(any("nope.html" in p for p in problems), problems)

    def test_missing_layout_is_detected(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_site(Path(d))
            write(root, "index.html", "---\nlayout: nosuchlayout\n---\nHi\n")
            problems = check_site.check(root)
            self.assertTrue(any("nosuchlayout" in p for p in problems), problems)

    def test_mod_missing_required_field_is_detected(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_site(Path(d))
            write(root, "_mods/badmod.md",
                  "---\nid: badmod\nname: \"Bad\"\ntype: smod\n"
                  "description: >\n  x\nauthor: someone\nlicense: MIT\n---\nBody.\n")  # no icon
            problems = check_site.check(root)
            self.assertTrue(any("badmod" in p and "icon" in p for p in problems), problems)

    def test_mod_with_local_broken_icon_is_detected(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_site(Path(d))
            write(root, "_mods/localmod.md",
                  "---\nid: localmod\nname: \"Local\"\ntype: smod\n"
                  "description: >\n  x\nauthor: someone\nlicense: MIT\n"
                  'icon: "/assets/img/nope.png"\n---\nBody.\n')
            problems = check_site.check(root)
            self.assertTrue(any("nope.png" in p for p in problems), problems)

    def test_optional_fields_may_be_absent(self):
        # source/download/screenshot are {% if %}-guarded in the template.
        with tempfile.TemporaryDirectory() as d:
            root = make_site(Path(d))
            write(root, "_mods/minimal.md",
                  "---\nid: minimal\nname: \"Minimal\"\ntype: smod\n"
                  "description: >\n  x\nauthor: someone\nlicense: MIT\n"
                  "icon: \"https://example.com/i.png\"\n---\nBody.\n")
            self.assertEqual(check_site.check(root), [])

    def test_reference_escaping_the_site_root_is_detected(self):
        # A ref that climbs out of the site and lands on a real file outside is not valid site content:
        # resolving to an existing file must still be reported, not pass silently.
        with tempfile.TemporaryDirectory() as d:
            outer = Path(d)
            root = outer / "site"
            root.mkdir()
            make_site(root)
            write(outer, "secret.css", "body{}")
            index = root / "index.html"
            index.write_text(index.read_text() + '<a href="../secret.css">outside</a>\n', encoding="utf-8")
            problems = check_site.check(root)
            self.assertTrue(any("secret.css" in p for p in problems), problems)

    def test_mod_local_icon_escaping_the_site_root_is_detected(self):
        with tempfile.TemporaryDirectory() as d:
            outer = Path(d)
            root = outer / "site"
            root.mkdir()
            make_site(root)
            write(outer, "secret-icon.png", "not an icon")
            write(root, "_mods/localmod.md",
                  "---\nid: localmod\nname: \"Local\"\ntype: smod\n"
                  "description: >\n  x\nauthor: someone\nlicense: MIT\n"
                  'icon: "../../secret-icon.png"\n---\nBody.\n')
            problems = check_site.check(root)
            self.assertTrue(any("secret-icon.png" in p for p in problems), problems)

    def test_jekyll_builtin_page_fields_are_not_required_front_matter(self):
        # page.collection and page.path come from Jekyll, not from a mod's front matter.
        with tempfile.TemporaryDirectory() as d:
            root = make_site(Path(d))
            write(root, "_includes/head.html",
                  '{% if page.collection == "mods" %}<meta name="x" content="1">{% endif %}\n'
                  '<link rel="stylesheet" href="{{ \'/assets/css/style.css\' | relative_url }}">\n')
            mod = root / "_layouts/mod.html"
            mod.write_text(mod.read_text() + '{% assign id = page.path | split: "/" | last %}\n',
                           encoding="utf-8")
            self.assertEqual(check_site.check(root), [])

    def test_real_repo_passes(self):
        root = Path(__file__).resolve().parent.parent
        self.assertEqual(check_site.check(root), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
