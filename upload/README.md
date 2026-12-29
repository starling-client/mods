# Upload form

A Cloudflare Worker that takes a `.smod` and keeps it only when it can be
checked. It reads `mod-meta.json` and `sunrise-mod.toml` inside the package,
fetches the address the package names, and keeps the upload only when the file
there is byte for byte the same. `mod-meta.json` is optional: without it the
values come from `sunrise-mod.toml` and from the form. The package itself is
never rewritten.

A mod that publishes nowhere yet can still be listed. The form has a second
path for that: paste the repository, and the worker reads its latest release.
When neither a file nor a repository is given, the worker keeps the package
itself, up to 25 MB, and a new version arrives only with a new upload.

## What the form asks for

Only what the package cannot tell it: the file, where that same file is
published, the banner and the screenshots. The metadata fields (name, author,
version, license, what it is made for, description) stay hidden until a file is
chosen. Then they appear filled in from the package, and the uploader can
correct or complete them: anything the package leaves out is empty and typed by
hand. Changing them never touches the package, and a field left empty simply
stays empty on the site.

Accepted mods wait in Workers KV until the index workflow picks them up.

## Deploy

`SETUP.md` next to this file walks through it once, from a new Cloudflare
account to a form that answers. The short version is a KV namespace, its id in
`wrangler.toml`, `wrangler deploy`, then two repository settings so the index
picks the queue up.

## Local run

```
cd upload
wrangler dev
```

The form is at the address it prints. `wrangler dev` keeps KV on disk.

## Endpoints

- `GET /` the form.
- `POST /submit?source=` the `.smod` itself as the body, so a large package is
  read as a stream and never held in memory. 45 MB is the cap. The name, the
  author, the version, the license, what it is made for and the description all
  come out of the package. Any of them the uploader changed by hand travels in
  the query (`name`, `author`, `version`, `license`, `min_client`,
  `description`) and wins over the package; where the file is published
  (`source`) is optional.
- `POST /repo?source=` a repository instead of a file: the latest release is
  read and its `.smod` is checked.
- `POST /images` the banner and screenshots, after the mod is accepted, with its
  `id` and `sha256`.
- `GET /queue` every accepted mod, as JSON.
- `GET /file/<id>/package` the package the worker kept, for a mod with no
  address of its own.
- `GET /file/<id>/banner` and `/file/<id>/shot-<n>` the pictures.
- `GET /diag/<id>` what the worker holds for one mod.

For a mod with an address, the worker keeps the metadata and the pictures, not
the package: the file stays where the mod publishes it, and the index workflow
downloads it from there.

`GET /queue` is public and lists nothing that is not already on the site.
