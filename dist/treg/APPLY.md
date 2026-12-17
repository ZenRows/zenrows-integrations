# Applying the Zenrows listing to treg

Four files change in a clone of [superdesigndev/treg](https://github.com/superdesigndev/treg). Two are whole files that go in as they are. Two are insertions into existing files, whose line numbers move with every other listing, so this page names the anchor to insert beside instead of shipping a patch.

Work through it top to bottom in one pass.

## 1. Copy the two new files

Copy them from `dist/treg/` into the clone at the same paths.

| From `dist/treg/` | To, in the clone |
|---|---|
| `src/treg/catalog/zenrows.yaml` | `src/treg/catalog/zenrows.yaml` |
| `src/treg/web/logos/zenrows.svg` | `src/treg/web/logos/zenrows.svg` |

Both are complete files. Neither exists upstream yet, so nothing is overwritten.

## 2. `src/treg/oauth_providers.py`

Add the provider below beside the other SEO key providers, next to `FIRECRAWL`, `CRAWL4AI` and `SPIDERCLOUD`.

```python
ZENROWS = OAuthProvider(
    service="zenrows",
    display_name="Zenrows",
    auth_kind="key",
    token_label="API key",
    token_header="X-API-Key",
    token_format="{secret}",
    setup_url="https://app.zenrows.com/register",
    setup_action_label="Get your Zenrows API key",
    setup_steps=(
        "Sign up for Zenrows and open the dashboard.",
        "Copy the API key the dashboard shows.",
    ),
    setup_note=(
        "Fetch and Extract spend Zenrows credits: 1 credit for a basic request, 5 with JavaScript rendering, 10 with premium proxies and 25 with both, the same on every plan. "
        "Connecting checks the free subscription-details endpoint."
    ),
    auth_uri="", token_uri="", scopes={},
    client_id_setting="", client_secret_setting="",
    category="SEO",
    summary="Fetch any public page as HTML, Markdown, plaintext or PDF, and pull its fields out as JSON.",
    base_url="https://api.zenrows.com/v1",
    docs_url="https://docs.zenrows.com",
    probe_path="/subscriptions/self/details",
    # Zenrows reads it to tell treg's traffic from other callers'.
    required_headers=(("X-ZenRows-Client", "treg"),),
)
```

Then add `ZENROWS,` to the provider tuple that builds `REGISTRY`, on the line of the `# SEO API-key providers` group that reads `DATAFORSEO, SERANKING, … FIRECRAWL, CRAWL4AI, SPIDERCLOUD, PERPLEXITY,`.

Change nothing else in that file.

The probe is `GET https://api.zenrows.com/v1/subscriptions/self/details`. It is free, it answers 200 with a valid key, and it answers 401 `AUTH002` with an invalid one. Both are verified.

## 3. `src/treg/catalog/fx.yaml`

Add one line under `credit_rates_usd:`, above `rates_to_usd:`.

```yaml
  zenrows: {usd: 0.0005, basis: "Agent pay-as-you-go: $0.50 per 1,000 credits, so $0.0005 a credit", source: "https://docs.zenrows.com/first-steps/agentic-payments", checked: "2026-12-17"}
```

## 4. Run treg's own checks

`platforms/treg/README.md` in [ZenRows/zenrows-integrations](https://github.com/ZenRows/zenrows-integrations) lists the verification the treg maintainers ask for before a listing is submitted, and the pull request description to open with.
