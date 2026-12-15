# Zenrows app for Zapier

The Zenrows app on [Zapier](https://zapier.com), the one customers already have
in their Zaps. It is a Zapier Platform CLI app, so it is plain CommonJS that
Zapier bundles and runs, and this is a **code host**: `npm run render` writes
`dist/zapier/`, which is the app exactly as `zapier push` uploads it. Nothing
here is a skill or a plugin, and this README stays here rather than shipping.

## The three legacy actions

`creates/scrape_url.js`, `creates/scrape_url_html.js` and
`creates/scrape_url_selectors.js` are the app's original actions, as the Zapier
CLI converted them from the visual builder. They differ from that converted
code by two lines each. `hidden: false` became `hidden: true`, which takes an
action out of the picker for anyone building a new Zap and leaves every Zap
that already uses it running. And the content type is read with
`response.getHeader`, because indexing `response.headers` by name reads
undefined on zapier-platform-core 18.6.0, which made `data` the raw body text
instead of the parsed object.

That second line is the one deliberate exception to the rule below, and it was
checked against production before 1.3.0 went anywhere, because reading the
header correctly would have been a change in behaviour rather than a repair if
customers had been given the parsed object all along.

They were not, and they will not be. The API answers these three actions with
`Content-Type: text/plain; charset=utf-8`, whatever the page itself is. That
was read back from production on a plain fetch, on `autoparse=true`, on
`css_extractor`, and on a domain Extract has prepared, where a parsed answer
would be likeliest. The branch that hands over the parsed object is reached
only on `application/json`, so it is not reached here.

The old line read the header as undefined and answered no. The new one reads
`text/plain` and answers no. `data` is the body text either way, which is what
a live 1.2.1 Zap shows today and what it will show after the promotion. The
line makes the code correct rather than accidentally right, and changes nothing
anybody can see.

Nothing else in those three files may change. Not the rest of the perform
logic, not a field key, not a label, not a sample, not the whitespace. Each of
them is the live behaviour of somebody's working Zap, and a field key is the
name their mapping is stored under. A diff against the snapshot branch
(`snapshot/zapier-app-as-converted`) should show those two lines and nothing
else.

## The generated actions

Every endpoint we offer (`shared/billing.yaml`) gets one, written by
`scripts/render.mjs` into its own `creates/<endpoint id>.js` and listed in the
generated `index.js`. A new endpoint added to `shared/billing.yaml` becomes a
new action at the next render, with no file to write by hand.

Each action's name, the line under it and its field help come from
`shared/actions.yaml`, the same file Activepieces and Mastra read, because the
spec's own text is written for the API docs. Whatever that file leaves out comes
from the spec: the summary in Title Case for the name, the description's first
paragraph for the line under it. Other actions read by their display names
(Create Batch Job), fields by their form labels (Cursor). The noun Zapier builds
its sentences from is the last word of the action's name.

Fields come one per query parameter, path parameter and body property, in that
order. Zapier has no separate binding for a path parameter, so the user fills
`job_id` like any other field, and the client refuses to send an empty one
rather than let `/jobs/{job_id}` collapse into `/jobs/`, which lists every job
and succeeds. The type follows the spec: an integer is a number field, a boolean
a checkbox, an enum a dropdown, a list of strings a line item field, any other
list or object a text box the client parses as JSON before sending, and
`css_extractor`, `js_instructions`, `extract_fields` and `json_response`
(`text_fields` in `vars.yaml`) text boxes because their values run long. No
field carries a default. Zapier sends a pre-filled default whether or not the
user ever opened the field, and `js_render=false` arriving beside `mode=auto` is
a 400 REQS004 from the API, which is exactly the collision the legacy actions
worked around by deleting those two fields before sending.

The key goes in the `X-API-Key` header for every endpoint that takes it there,
and as the `apikey` query parameter for Fetch Page and Extract Structured Data,
which take only that. `scripts/render.mjs` reads the placement, the method, the
path, the server and the field list from the published spec, so no URL and no
key placement is written out anywhere in this host.

All of them go through `common/client.js`, which is hand-written. It builds the
request from the descriptor each action carries, sends the
`X-ZenRows-Client: zapier` header, waits as long as `shared/vars.yaml` says to,
and turns the answer into the single object Zapier shows as a step's output: a
JSON object as it is, NDJSON as a list, a file stashed with `z.stashFile` and
returned as `file`, and anything else under `data`. The API labels some JSON
`text/plain`, an Extract result among them, so text that parses as JSON is
parsed rather than handed to the next step as a string nobody can map. An
API failure is rewritten
as `Zenrows error <code> (HTTP <status>): <detail>` plus, for the codes where
Zapier changes the answer, what to do about it in Zapier.

## The trigger

`triggers/job_finished.js` is hand-written, and it is what lets a Zap start
from Zenrows instead of only sitting in the middle of one. It is a polling
trigger. Zapier calls its `perform` on a schedule and starts a Zap for every
item whose `id` it has not seen before.

`perform` reads the jobs it watches, keeps the ones whose `latest_run.status`
is `completed`, `failed` or `stopped`, emits one item per job with `id` set to
`latest_run.run_id`, and sorts them by `latest_run.updated_at`, newest first.
The id is the run's and not the job's because a scheduled job keeps its
`job_id` and gets a fresh `run_id` on every run, which is what makes its second
run start the Zap as well. The sort is ours because the API orders `/jobs` by
when each job was created, not by when its latest run ended, and Zapier reads
the first item as the newest.

Which jobs it watches is the Zap's choice, through an optional Job ID field.
Empty, it reads one page of `GET /jobs` with `limit=100`, which is the only way
to catch a job the Zap cannot name in advance. Set, it reads that one job with
`GET /jobs/{job_id}`. Both operations are free, so neither schedule costs the
account anything.

The page has a limitation, and the file says so. A run that ends on a job older
than the 100 newest never reaches Zapier. An account with fewer than 100 jobs
is unaffected, and so is any Zap that names its job, which is what a Zap
watching one scheduled job should do. Paging to the end would read every job on
the account on every poll, so what would fix the page itself is an order by run
completion in the API.

`scripts/render.mjs` lists the folder rather than a roster, so a second trigger
is one new file and no change to the render. Nothing generates a trigger's
`sample`, so `scripts/test.mjs` asserts that each one carries it.

## Zapier's requirement 1.7

Requirement 1.7 does not allow user-facing text that uses the term "scraping",
and says Zapier may reject or remove an app that breaks it. It is why the
generated action for the Fetch endpoint is called **Fetch Page** and not Scrape
URL, which is what Activepieces calls the same endpoint. That name is
`fetch_action_name` in `vars.yaml`, and it is also what `shared/actions.yaml`'s
`{{tool:fetch}}` reads as here, so one setting moves the name everywhere it
appears.

The rule covers descriptions and field help text, not names alone. Five strings
in `shared/actions.yaml` said "scrape" or "scraped", across Create Batch Job,
Cancel Batch Job and Get Batch Task Content, and they say "fetch" now. Five
hosts read that file, so the wording moved for all of them rather than through
an override here. Nothing was lost by that: Activepieces still names its action
Scrape URL, because a name comes from the entry's `name:` and not from its
description. The `ai:` lines in the same file keep the word, because Zapier
never reads them and because that is the term a model maps to the task.

`scripts/test.mjs` renders every generated create and every trigger and fails on
the term, so a description that puts it back does not reach a reviewer. There is
still no render-time throw. The spec's summary for `get_batch_task_content`
contains the word and several test cases blank `shared/actions.yaml`, so a throw
would fail `npm test` instead of catching a real slip.

The three legacy actions still carry "Scraping a URL" in their labels. They are
hidden and nothing in them may change, so they stay. Whether a hidden action's
label counts as user-facing text is a question for Zapier rather than one this
repo can answer.

## What the generated actions do not carry

The legacy actions had three things the generated ones do not.

There is no **Headers** field. `shared/endpoints.yaml` does not list
`custom_headers` among Fetch's parameters, so no host offers it, and a field
that is not in the shared slice is not something this host adds on its own.

There is no `autoparse`. Extract is its successor, and Extract Structured Data
reaches it through `extract=auto`.

The generated actions send no `from_zapier: 'true'` header. They send
`X-ZenRows-Client: zapier` instead, the header every host in this repo sends.
Anything counting `from_zapier` sees the three legacy actions and nothing else,
so traffic from this app will look like it is falling off unless whatever counts
it learns the new header.

One behaviour is deliberately not reproduced. The legacy actions deleted
`premium_proxy` and `js_render` from the request whenever Adaptive Stealth Mode
was on, because `mode=auto` beside either is a 400 REQS004. The generated
actions send what the user filled in and let the API answer, so the user reads
the API's own error naming the combination rather than silently getting a
different request from the one the Zap describes.

## Known gaps before this is published

The generated actions have no `outputFields`. A sample already teaches Zapier
the field names, and the type an action returns changes with what the caller
sends, so a declaration would add a claim that cannot be derived safely. They do
carry a `sample` each, from a real captured response trimmed to its field names
in `scripts/samples/<endpoint id>.json`. An endpoint we hold no capture for
would have none, and `scripts/test.mjs` makes that a named exception in
`zapierNoSample` with its reason, so a missing sample is a line somebody wrote
rather than a file nobody noticed. That list is empty.

The binary path has not been exercised against a live request. `z.stashFile` is
reached when Fetch Page returns a PDF or a screenshot, when Extract Structured
Data does, or when Get Batch Task Content returns a PDF, and none of those has
run end to end yet.

There is no `.zapierapprc`. The file carries the live app's id, and a rendered
copy of it would let anyone who checked this repo out run `zapier push` straight
at the production app. Whoever pushes runs `zapier link` first and picks the app
themselves.

## How it ships

`app_version` in `vars.yaml` is the version Zapier stores the push under. There
is no release-please entry for this host, because the app is not released from
this repo, so bump that line in the same pull request that does the push.

The push itself is a person's job, from `dist/zapier/`, after `zapier link`.
Promoting a version and migrating users off the old one are Zapier's own
commands and are not automated from here.

`.zapierapprc`, the file `zapier-platform link` writes to point a directory at
one integration, is deliberately neither rendered nor committed. Rendering it
would rewrite it on every `npm run render`: linking to a throwaway app to test a
version, then rendering for any reason, would point the directory back at the
live integration with no output saying so, and the next push would reach
production while whoever ran it believed otherwise. Without the file every
command that acts on the app refuses and names `zapier-platform link`, which is
the louder of the two failures. Link to app 189330; the picker lists it under
whatever the listing's name is at the time.

That link does not survive a render: `npm run render` removes `dist/zapier/`
before it writes the files back, and an untracked file in there goes with it.
Link again after rendering and before pushing, or the push refuses with the
message above.

`dist/zapier/.gitignore` is rendered, not hand-written. `zapier-platform push`
reads it when it builds `source.zip`, the readable copy Zapier keeps beside the
bundle that runs; without it the upload carries `node_modules`, and the only
sign is a warning on the terminal of whoever pushed. `build.zip`, the bundle
that actually runs, is built separately and is not filtered by that file, so
leaving dependencies out of `source.zip` costs nothing. The CLI drops an exact
`.env` and every `.zip` whatever the file says, but it matches by suffix, so
`.env.local` and `.env.production` would reach `source.zip` if this file did
not name them, and `zapier-platform invoke` writes a `.env` in this directory.
