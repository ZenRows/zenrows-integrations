# Zenrows Crawl for Dify Knowledge

A code host whose output is a Dify **data source** plugin: it adds Zenrows Crawl to
the **Website** sources a Dify knowledge base can be built from. `npm run render`
writes it to `dist/dify-datasource/`, and that folder is what the `.difypkg` is
built from and what a submission to `langgenius/dify-plugins` carries.

This is a different plugin from the Zenrows **tool** plugin in
[ZenRows/dify-zenrows](https://github.com/ZenRows/dify-zenrows), which gives an
agent the Fetch and Extract tools. A tool plugin and a data source plugin are
separate entries in Dify's Marketplace with separate manifests, so the two do not
share a package.

## What it does

The user gives the data source a start URL and, optionally, include and exclude
patterns, a depth and a page limit. The plugin starts a Zenrows crawl with
`output_format="markdown"`, follows it, and hands Dify one record per page, with
the page's URL, its Markdown, a title and a short description.

The run has **two explicit phases**, and that is the part not to "simplify" away:

1. **Discovery.** Poll `client.get(crawl_id, cursor=...)`, advancing the cursor,
   until `next_cursor` is `None`. This is used only to report progress.
2. **Collection.** Re-read the results from the start **with no cursor**, and
   fetch the content of every result whose `content_status` is `fetched`.

The cursor tracks URL discovery, not content readiness: content fills in against
URLs the cursor has already passed. A single cursored loop reads every URL while
its page is still `pending` and imports zero pages. This was reproduced against
production on crawl `c_01M9DSD4BWW4W6BMFP1EAQQSQZ`, where the first read gave four
results all `pending`, the cursored read gave no results and a null cursor, and a
cursorless re-read gave the same four, all `fetched`.

## Layout

| Path | Ships? | What it is |
|---|---|---|
| `vars.yaml` | no | `kind: code`, and the three versions the gate pins |
| `README.md` | no | this file, the in-repo documentation a code host must have |
| `scripts/render.mjs` | no | builds the README that goes **inside** the package |
| `scripts/check.sh` | no | the gate (see below) |
| `scripts/pr-body.md` | no | the submission PR body, and the validator's input |
| `manifest.yaml` | yes | the plugin manifest |
| `main.py` | yes | the plugin entrypoint |
| `requirements.txt` | yes | `dify_plugin` and the Zenrows Python SDK |
| `PRIVACY.md` | yes | the privacy policy the manifest points at |
| `.difyignore` | yes | keeps `tests/` and the usual caches out of the archive |
| `provider/` | yes | the credential schema and its validation |
| `datasources/` | yes | the crawl form, its output schema and the run itself |
| `_assets/` | yes | the icons, copied from the tool plugin |
| `tests/` | to `dist/` | the plugin's unit checks, excluded from the archive |

Two of those are worth a sentence. A code host's `platforms/<host>/README.md` is
deliberately kept out of `dist/`, but Dify's review asks for a README inside the
package, so `scripts/render.mjs` returns one; the two have different readers.
And `tests/` is rendered into `dist/` so the gate can run it against the same tree
the archive is built from, while `.difyignore` keeps it out of the archive itself.

## Versions

The plugin is not released from this repo, so it has no entry in
`.release-please-manifest.json`, no `{{version}}` and no upload reminder.
`manifest.yaml` carries its version literally; bump it in the pull request that
submits a new one.

## The gate

```
bash platforms/dify-datasource/scripts/check.sh
```

It runs `npm run render -- --check` first, like every other code host, then:

1. the plugin's unit checks, on the Python its runner declares;
2. `dify-plugin plugin package` from the pinned CLI release, which is what reads
   `.difyignore` and decides what lands in the archive;
3. `validate-difypkg.py` from the pinned `langgenius/dify-marketplace-toolkit`
   commit, with `--pr-body-file scripts/pr-body.md`, which their
   sensitive-capability check needs.

It needs Docker and network access. It needs no Python on the host and no
credentials, and it calls the Zenrows API nowhere.

`OFFLINE=1` passes `--offline` to the validator, which skips the one check that
queries the vulnerability database.

### What the gate does not cover

- **Installing the plugin in a running Dify.** The toolkit's own report says the
  install test is out of scope for the local validator. Before a submission,
  install the `.difypkg` the gate built into a Dify 1.9 workspace by hand, connect
  the credential, and run one crawl.
- **The submission itself.** Open the pull request against
  `langgenius/dify-plugins` by hand, with `scripts/pr-body.md` as the body. The
  checks that read PR metadata, and the Marketplace duplicate-version check, run
  only there.
- **Importing against the live API.** No test here spends credits. The two-phase
  behaviour is pinned by a stubbed client that reproduces the production bug.

### What the unit checks do and do not prove

`tests/test_units.py` follows the house style of
[ZenRows/dify-zenrows](https://github.com/ZenRows/dify-zenrows): no framework, no
dependencies, run it directly. It stubs `dify_plugin` and `zenrows` so it needs
nothing installed, which means it proves the plugin's own logic and not the SDK
surface. That surface is covered instead by the validator's `compileall` step and
by installing the built package.

## Pending

`PRIVACY.md` is a draft and has not been through legal review yet. Do not submit
to the Marketplace until it has.
