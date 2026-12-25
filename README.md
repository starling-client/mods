# Starling Mods

Community-developed mods made for Starling, collected in one index. This
repository is a small Jekyll site: each mod is a Markdown file in `_mods/`
with a YAML front matter block, and the layouts turn those files into the
index page (`index.html`) and one detail page per mod
(`_layouts/mod.html`). The site is built with Jekyll 4.4
(`bundle exec jekyll build`, see `Gemfile`).

## How to add a mod

1. Copy `_mods/examplemod.md` to `_mods/<yourmod>.md` and edit it.
2. Fill in the front matter fields described below.
3. Write the description of your mod in Markdown in the body of the file.
4. Run the validator (see [Validating your mod](#validating-your-mod)) and
   fix everything it reports.
5. Open a pull request adding only your new file in `_mods/`.

### File name and `id`

The file name becomes the public URL of the mod page: `_config.yml` sets
`permalink: /:name/` for the `mods` collection, so `_mods/examplemod.md`
is served at `/mods/examplemod/`. Keep the file name a lowercase slug
(letters, digits, `-` and `_`), and make the `id` field identical to it.
`id` values must be unique across `_mods/`; the index and the detail pages
do not use `id` to build links, but duplicates would silently shadow each
other, so the validator rejects them.

### Front matter fields

Every field below, except `image`, `screenshot`, `source` and `download`,
is required. The templates fail silently on missing fields (they render
empty strings), so the validator is what catches omissions.

| Field | Type | Required | Used by | Notes |
| --- | --- | --- | --- | --- |
| `id` | string (slug) | yes | — (identity) | Must equal the file name without `.md`, lowercase slug: `^[a-z0-9][a-z0-9_-]*$`. Unique across the index. |
| `name` | string | yes | index card, detail page, meta title | Display name, e.g. `"Example Mod"`. The index is sorted by this field. |
| `type` | string | yes | detail page | Kind of mod. The only value in use so far is `smod`. Anything else is accepted by the templates but flagged by the validator as a warning: introduce it deliberately and document it here. |
| `summary` | string | yes | index card, meta description fallback | Short plain-text summary shown on the index card. Use a YAML folded block (`summary: >` followed by indented lines) for multi-line text so line breaks become spaces. The template applies `strip`, so a trailing newline is fine. |
| `description` | string | yes | detail page, meta description | Longer plain-text description shown on the detail page and used for the page metadata. Use a folded block (`description: >`) for multi-line text. |
| `author` | string | yes | index card ("BY …"), detail page | Username or display name of the author, e.g. `aiadam36`. |
| `license` | string | yes | detail page | SPDX-style identifier such as `MIT`. Quote it if it looks like a number or boolean. |
| `icon` | string (URL or path) | yes | index card (48×48), detail page header | Square icon image. Host it somewhere stable and give its `https://` URL, or commit the image in this repository and reference its path (see below). |
| `image` | string (URL or path) | no | social preview (`og:image`) | Banner image for link previews. When present, `_includes/head.html` adds an `og:image` tag (via `absolute_url`) and the large-image Twitter card; when absent, both are omitted. |
| `screenshot` | list of strings (URLs or paths) | no | detail page gallery | One image per `- ...` line under the key. Omit the field entirely if there are no screenshots; an empty list is an error. |
| `source` | string (URL) | no | detail page "Source" link | Repository URL of the mod's source code. The link is only rendered when the field is present. |
| `download` | string (URL) | no | detail page "Download" link | Where to download the mod (a release page URL is fine — see `examplemod`). Only rendered when present. |

Rules that apply to all fields:

- Values must be strings (or, for `screenshot`, a list of strings). Quote a
  value that YAML would otherwise read as a number or boolean — for
  example `license: "42"` or `author: "true"` — or the validator will
  report a type error.
- Keys appear once each: a duplicated key is an error, and unknown keys
  only warn (they are exposed to the templates but nothing uses them).
- Do not set `layout:`: `_config.yml` already defaults every mod to the
  `mod` layout. The validator warns if you override it.
- Keep the YAML simple: plain or quoted scalars, lists of scalars and
  `>`/`|` block scalars are supported. Nested mappings and other YAML
  constructs are rejected by the validator with an explanation.

### Images: URLs or repository paths

`icon`, `image` and every `screenshot` entry accept either form:

- An absolute `http://`/`https://` URL (this is what `examplemod` does,
  hosting its images on `static.adamiskandar.com`). This is the simplest
  option when the images already live with the mod's own repository.
- A path to a file committed in this repository, with or without a leading
  `/`, e.g. `icon: "/assets/img/mymod/icon.png"`. The validator checks that
  the referenced file exists, so a typo fails validation instead of
  shipping a broken image. Paths must not contain `..`.

Either way, URLs must not contain spaces (encode them as `%20`) and should
use forward slashes. `icon` and `screenshot` are passed through Jekyll's
`relative_url`, while `image` is passed through `absolute_url` for link
previews; both filters work with repository paths. `source` and `download`
are links, not images: the validator requires them to be well-formed
`http(s)` URLs (or, generously, existing local paths), and the templates
link to them as-is.

### Body

Below the closing `---`, write Markdown describing the mod: what it does,
how to install or use it, and anything a visitor should know before
downloading. This body is rendered verbatim on the detail page under the
"Information" section. Keep it factual — the example file is deliberately
empty of real content because the mod does not exist.

### Example

`_mods/examplemod.md` is the reference every rule above was derived from:

```yaml
---
id: examplemod
name: "Example Mod"
type: smod
summary: >
  This is example mod
description: >
  This is example mod
  which acts as example
  on how to add a mod to
  this index
author: aiadam36
license: MIT
source: "https://github.com/aiadam36/examplemod"
icon: "https://static.adamiskandar.com/images/examplemod/icon.png"
image: "https://static.adamiskandar.com/images/examplemod/banner.png"
screenshot:
  - "https://static.adamiskandar.com/images/examplemod/in-game1.png"
  - "https://static.adamiskandar.com/images/examplemod/in-game2.png"

download: "https://github.com/aiadam36/examplemod/releases"
---

This seems to be the first ever mod here, well if only it wasn't for reference
```

## Validating your mod

`tools/validate_mods.py` checks every file in `_mods/` against the rules
above: required fields and their types, the `id` slug and its uniqueness,
`id` matching the file name, well-formed URLs, existing local files, and
the shape of `screenshot`. It uses only the Python 3 standard library, so
there is nothing to install:

```sh
python3 tools/validate_mods.py
```

It prints one line per problem (`ERROR` or `WARNING`, file and field
named) and exits with status 1 if anything is an error, 0 otherwise —
warnings (unknown fields, unseen `type` values, …) do not fail the run.
Run it before opening a pull request; it is fast and catches mistakes
that Jekyll would otherwise render as empty text or broken images.

To validate a checkout located elsewhere:

```sh
python3 tools/validate_mods.py /path/to/checkout
python3 tools/validate_mods.py --mods-dir /path/to/_mods --root /path/to/checkout
```

The test suite (`tools/test_validate_mods.py`) exercises each rule
against broken fixtures generated on the fly:

```sh
python3 -m unittest discover -s tools -p 'test_*.py'
```

## Known inconsistencies in the current index

Documented for honesty, derived from the mod files in `_mods/` and the
templates that render them:

- **Rules come from the current mods and templates.** The index started
  with `examplemod.md` and now has several community mods, all using the
  same front matter. The rules above are inferred from those files plus
  the fields the templates actually read (`index.html`,
  `_layouts/mod.html`, `_includes/head.html`). If a real mod disagrees
  with this document, the templates win and this README (and
  `tools/validate_mods.py`) should be updated.
- **The example mod does not exist.** Its `source` and `download` URLs
  point to a GitHub repository/releases page that were never published,
  and the screenshots host does not serve them either. They are
  illustrative; do not copy them verbatim.
- **`type: smod` is the only known value.** Nothing else in the repository
  defines what a mod `type` can be, so the validator warns (rather than
  errors) on new values instead of freezing the vocabulary.
- **`id` is not used by any template.** It is kept as a stable identity
  for the mod and must match the file name, which is what the permalink
  (`/:name/`) uses. New contributors might reasonably ask why both exist;
  the answer is the permalink rule in `_config.yml`.
- **A blank line separates `screenshot` from `download` in the example
  file.** It is harmless YAML, but it is not a formatting rule; do not
  treat it as one.
- **All image URLs in the current mods are absolute `https://` URLs.**
  Repository-relative paths also work (the templates pipe `icon` and
  `screenshot` through Jekyll's `relative_url`, and `image` through
  `absolute_url`), but no current mod exercises that form; the validator
  supports and checks both.

## Building the site locally

```sh
bundle install
bundle exec jekyll build   # or: bundle exec jekyll serve
```

Requires Ruby and Bundler; the Jekyll version is pinned in `Gemfile`
(4.4.x). `tools/` is excluded from the build in `_config.yml`, so the
validator and its tests never appear on the published site.
