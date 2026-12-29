# mods

The mods section of the Starling site: one page per mod in `_mods/`, built with
Jekyll. Mods are listed here whether or not someone has read them; a mod marked
`verified: true` is the only kind that carries the badge.

## Adding a mod

A mod is one `.smod` file with a `mod-meta.json` beside `sunrise-mod.toml`
inside it. Upload it on the form, or send a page in `_mods/`.

The form checks the file against the address in its meta file and adds it to
the queue. The daily workflow turns the queue into pages. Nothing waits for a
person.

## mod-meta.json

In the root of the package, next to `sunrise-mod.toml`:

```json
{
  "id": "unlucky-block",
  "version": "1.0.0",
  "author": "rav",
  "license": "MIT",
  "source": "https://github.com/rav/unlucky-block",
  "min_client": "0.9.3"
}
```

| Key | What it is |
| --- | --- |
| `id` | Lowercase letters, digits, `-` and `_`. Matches the id in `sunrise-mod.toml`. |
| `version` | `1.0.0`. Matches the version in `sunrise-mod.toml`. |
| `author` | Who made it. |
| `license` | `MIT`, `Apache-2.0`, `GPL-3.0`, or the license the mod ships. |
| `source` | Where this same file is published. |
| `min_client` | The oldest Starling it runs on, such as `0.9.3`. |

`id` and `version` are required. The rest can be left out: the form fills in what the package carries and the uploader types the rest, and nothing is refused for a missing `author`, `license`, `source` or `min_client`.

Optional: `name`, `description`, `icon`, used on the page when the mod has none.

`source` is either a GitHub repository, where the latest release is taken, or a
link straight to the `.smod`. The file at that address has to be byte for byte
the uploaded one: that is what makes the check mean something, and what lets the
site pick up a new version without anyone sending it in again.

## Pages

```yaml
---
id: unlucky-block
name: "Unlucky Block"
type: smod
summary: "Break it and something happens."
description: "Break it and something happens: 144 incidents, each one voiced."
author: rav
license: MIT
source: "https://github.com/rav/unlucky-block"
min_client: "0.9.3"
verified: false
download: "https://github.com/rav/unlucky-block"
---
```

`source` is the address the workflow reads the newest file from. `verified` is
the badge: leave it `false` for anything nobody has read, and set it to `true`
after reading the mod.

## What runs

- `.github/workflows/update-releases.yml` reads every page's `source` once a day
  and on each push, takes the newest `.smod` there, and writes `_data/releases.json`
  and `assets/mods.json`.
- `upload/` is the upload form. It has its own README.
