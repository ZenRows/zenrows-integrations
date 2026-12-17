# Zenrows on treg

[treg](https://github.com/superdesigndev/treg) is an agent-tool catalog that resells API calls. A vendor is listed by a pull request on that repository, which adds one catalog file, one logo, one provider entry and one currency line. Our side of it is `dist/treg/`, the files as they sit in treg's own tree, plus `APPLY.md`, which names the two edits that can't be shipped as whole files. We produce those files here; a human opens the upstream pull request. treg's rules for a listing are in its [vendor-listing guide](https://github.com/superdesigndev/treg/blob/main/.agents/skills/vendor-listing/SKILL.md).

It's a code host, and the catalog file is generated. Edit these, never `dist/treg/`:

| File | What's in it |
|---|---|
| `vars.yaml` | the date the prices were checked, and the per-credit rate in USD that treg's `fx.yaml` line carries |
| `scripts/treg.yaml` | the catalog's fixed parts, as YAML: provider, source, pricing URL, concurrency limits, the provenance defaults, and the two endpoints with their text and prices |
| `scripts/render.mjs` | replaces each endpoint's parameters with the spec's, turns JSON Schema into the flat map treg takes, and writes the logo at treg's own path |
| `APPLY.md` | the two upstream files that are edited rather than added, with the anchor and the exact text for each |
| `shared/endpoints.yaml` | which query parameters Fetch and Extract take (shared with every host, not only treg) |
| `shared/billing.yaml` | which endpoints we offer at all, and how each is billed |

The endpoint parameters, their types, defaults, enums and descriptions come from the published spec. Our own prose (`summary`, `note`, `price.note`, `miss.means`) is written to treg's rules and lives in `scripts/treg.yaml`. The pricing facts in it come from `shared/text/`, so a wording fix reaches every host at once. The logo is `shared/assets/logo.png`, embedded in a 512x512 SVG, which treg's guide allows.

## What's listed

Two endpoints, both `GET /` on `https://api.zenrows.com/v1`:

- `zenrows.web.extract`, capability `web.extract`. Fetch a page.
- `zenrows.web.extract.structured`, capability `web.extract.structured`. Extract its fields as JSON.

What we left out, and why. The same reasons go in the pull request's endpoint map:

- **Batch** is on a different host, `async.api.zenrows.com`, and treg's registry allows one `base_url` per provider.
- **Crawl**'s status response carries no credits field, so treg cannot settle a crawl's charge.
- **The free Extract prepared-domain endpoints, the account endpoint, and the Batch and Crawl read endpoints** are account management, or follow-ups to an operation that is already excluded.

This matches what we already ship to o11 (`platforms/o11/`).

## Verifying before you submit

treg's guide asks for this before a listing is submitted (its step 7). Run it from a clone of treg with the files applied, with a real Zenrows API key in an environment variable. It spends credits.

1. Call `probe_path` twice, once with a valid key and once with a made-up one. Record both statuses and bodies with the date, and redact every account detail.
2. `TREG_CATALOG_CRED="$YOUR_KEY_VAR" uv run --frozen python scripts/catalog_verify.py zenrows`. Never pass `--write`.
3. Check each endpoint's charge against the meter, the `X-Request-Credits` response header, on a target the key has not queried before. Where the meter and the catalog file disagree, the meter is right.
4. Call the Extract row with a target that cannot exist. Record its status, body, latency and charge. That is the evidence for the `miss` rule.
5. Run, in this order:
   - `uv run --frozen python scripts/catalog_added.py`
   - `uv run --frozen python scripts/catalog_validate.py --base origin/main`
   - `uv run --frozen python -m pytest -q tests/test_suppression_catalog_coverage.py`
   - `uv run --with pytest-xdist pytest -n auto -q`

We never write `verified:`, `example_response:`, `added:` or anything under `src/treg/catalog/examples/`. treg's maintainers add the first two from their own run, and a script writes `added:`. Our numbers go in the pull request description, not in the catalog file.

## The pull request description

This is treg's own template, with what this listing already knows filled in. The remaining `<…>` are what the run above produces. The contact address is `contact_email` in `shared/vars.yaml`.

```markdown
Adds Zenrows (fetches any public page and pulls its fields out as JSON) as a key provider: 2 endpoints.

Contact: integrations@zenrows.com

## Verification ledger (<date>)

| endpoint | http | test target | charge observed | catalog price | matches? | meter |
|---|---|---|---|---|---|---|
| zenrows.web.extract | 200 | https://example.com/ | <charge> | 1 credit | ✅ | X-Request-Credits |
| zenrows.web.extract.structured | 200 | https://www.scrapingcourse.com/ecommerce/ | <charge> | 1 credit | ✅ | X-Request-Credits |

Valid key on /subscriptions/self/details (<date>): <status> <body, account details redacted>
Invalid key on /subscriptions/self/details (<date>): <status> <body>
Miss: zenrows.web.extract.structured on <target>: <status> <body>, <latency>, <charge>

## Endpoint map

Catalogued: zenrows.web.extract (GET /), zenrows.web.extract.structured (GET /).
Excluded: Batch (a different host, async.api.zenrows.com, and the registry allows one base_url per
provider), Crawl (its status response carries no credits field, so a crawl's charge cannot be
settled), the Extract prepared-domain endpoints (account management), the account endpoint (account
management), the Batch and Crawl read endpoints (follow-ups to an excluded operation).

## Pricing

https://www.zenrows.com/pricing, the agent pay-as-you-go rate, billed in credits per call.
OpenAPI: https://www.zenrows.com/openapi.json

## Open questions

1. The Extract row returns JSON only when extract=auto is sent, and the catalog has no key that
   pins a request value. The row marks extract required instead, the way firecrawl's scrape row
   pins parsers, so the enum still lets an agent send native or standard. Is there a fixed-value
   mechanism, or should expect be used to reject an answer that is not structured JSON?
2. Both rows are GET / on the same base URL, separated only by their parameters, because Zenrows
   serves Fetch and Extract as configurations of one operation. Are two rows sharing a method and a
   path acceptable?
3. Zenrows answers 422 with two different body codes. no_data_extracted and blocked_document are
   uncharged misses, while a configuration failure under the same status is a real error. miss takes
   a status list or a 2xx predicate but not both, so all 422s are listed as misses. Can a status plus
   a body predicate be expressed?
4. With original_status=true or allowed_status_codes, a charged answer arrives as a non-2xx. A
   non-2xx with no matching miss rule reads as an error and bills nothing, while X-Request-Credits
   says the call was charged. bill: {error: charged} would wrongly charge genuine 401, 402 and 429
   answers. How is "the settle header is authoritative whatever the status" expressed?

catalog_validate.py: <result>. pytest: <result>.
```

## Keeping it current

The listing follows the spec on its own: a new parameter, a reworded description or a new default changes it at the next render. A new API operation fails the render until it's placed in `shared/billing.yaml`, as offered (with its billing kind) or `not_offered`.

When the price changes, update the facts in `shared/text/`, then `credit_price_usd` and `checked` in `vars.yaml`, and `credit_price_micros` in `platforms/o11/vars.yaml`, which carries the same rate.

`npm run render` and `npm run validate` cover this host like any other. treg's own checks run upstream, on a clone of treg, not here.
