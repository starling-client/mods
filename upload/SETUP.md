# Setting up the upload form

Everything here happens on your own accounts. You need a Cloudflare account,
which is free, and a computer with Node.js on it. The worker runs on
Cloudflare's free plan; nothing here needs a paid one.

## The form

Install wrangler, the Cloudflare command line, with `npm install -g wrangler`,
then run `wrangler login`. A browser window opens and asks you to approve the
login. When you come back to the terminal it says you are logged in. If it asks
you to pick an account and you have more than one, pick the one you want the
form on.

Next, from the `upload` folder, run `wrangler kv namespace create SUBMISSIONS`.
It prints an id, a long string of letters and digits. If it tells you a
namespace with that name already exists, run `wrangler kv namespace list` and
copy the id next to the SUBMISSIONS one instead.

Open `wrangler.toml` and put that id where it says
`PUT_THE_NAMESPACE_ID_HERE`. This is where the form keeps the mods it has
accepted until the site picks them up.

Now run `wrangler deploy` from the same folder. It prints the address of the
form, something like `https://smod-upload.your-name.workers.dev`. If it says the
name is already taken, change `name` at the top of `wrangler.toml` to something
else and deploy again; the address follows the name.

Open that address in a browser. You should see the form: a large "Mods"
heading, a short note about what gets checked, two tabs for uploading a file or
pasting a repository, and a Publish button at the bottom. With no file chosen
there is nothing to fill in yet beyond the file, the address, the banner and
the pictures. If you get a 404, the
deploy went to a different Cloudflare account than the one you expected; run
`wrangler whoami` and deploy again with the account you want.

## The index

The site is built by a workflow, and that workflow has to know where the form
is. In this repository go to Settings, then Secrets and variables, then
Actions, and open the Variables tab. Add a repository variable named
`UPLOAD_QUEUE_URL` whose value is the address wrangler printed, with no slash on
the end. The name has to match exactly; it is how the workflow finds the queue.
If the form accepts a mod and the site never shows it, check this first.

On the same page, open the Secrets tab and add a repository secret named
`GITHUB_TOKEN`. Its value is a token that can write to this repository: a
classic token with `repo`, or a fine-grained one with Contents read and write.
The form uses it to ask for an index run the moment it accepts a mod, so a new
one shows up in a couple of minutes instead of waiting for the daily run.
Without the secret the form still works; mods just arrive on the daily run.
If a mod is accepted and no workflow run starts, the token is what to check.

Merge this pull request. The workflow in
`.github/workflows/update-releases.yml` runs the script in
`.github/scripts/index.py`, which reads the queue, writes a page for each new
mod, downloads its pictures, and refreshes the release links and the list the
home page reads.

## Trying it

Take any `.smod`, open the form, pick the file, and give it a banner. The
moment the file is in, the fields under it fill in with the name, author,
version, license, what it is made for and the description written inside the
package, so you can see what is about to be listed before you send it. Change
anything that is wrong, and type in anything the package left out; the file
itself is never touched. Press Publish. You should see "Published" with the
mod's name and version, and its card should appear under "In the index" on the
same page, with the banner and a Download button.

Then look at the Actions tab. Within a minute or two there is a run called
"Update release links". When it finishes, the mod has a page at `/mods/<id>/`
with the banner, the pictures and a Download button. If the page appears
without the pictures, the run finished before the pictures reached the form;
run the workflow again and they are picked up.

## What it refuses, and why

A package over 45 MB, a file that is not a zip with `sunrise-mod.toml` at its
root, a `mod-meta.json` that disagrees with the manifest, an address that does
not serve exactly the uploaded bytes, and more than ten uploads an hour from one
address. A missing license is not one of them: if the package has none, the mod
is listed without one unless the uploader types it in. Each one comes back with a sentence saying which of these it hit.

A mod that publishes nowhere yet can still be listed. The form keeps the
package itself, up to 25 MB, and a new version only arrives when it is uploaded
again. Above that size it has to be published somewhere the form can read.
