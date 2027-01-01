# Starling Mods

The community mod index for Starling

## Note

Each mod is a Markdown file in `_mods/`

A workflow keeps the download links up to date from each mod's latest GitHub release

## Add a mod

1. Make sure your mod is on GitHub with a release that includes a `.smod` file
2. Copy `_mods/examplemod.md` to `_mods/<your-mod-id>.md`. It's the template, so just replace its values with your mod's details
3. Open a pull request. Mods are reviewed before they're listed

## Request a mod

Search the [Sunrise Registry](https://playsunrise.net/mods) first

If it isn't there, open a mod request issue or request mod on our official form: [Request Mod](https://starling.vasys.ru/req-mods)

## App index

`api/signed/v2/index.signed` is the list the Starling app reads. The same workflow writes it with `scripts/signed_index.py`, from the mod pages and the released `.smod` files

It only runs once the repository has an `INDEX_KEY` secret:

1. Make a key with [minisign](https://jedisct1.github.io/minisign/): `minisign -G -E -W -s index.key -p index.pub` (leave `-E` out on versions before 2)
2. Save the whole content of `index.key` as a repository secret named `INDEX_KEY`, and keep a copy somewhere safe. The app has the public key built in, so a lost key means an app update
3. Run the **Update release links** workflow

Don't edit `_data/index_ids.json` by hand: it holds each mod's permanent ID

## Run locally

You need **Ruby** and **Bundler** to run this site

```bash
bundle install
bundle exec jekyll serve
```

This will also install **Jekyll**, a static site generator

## License

Licensed under [MIT](LICENSE)
