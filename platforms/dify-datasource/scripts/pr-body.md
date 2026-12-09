# Zenrows Crawl data source

A `website_crawl` data source for Dify Knowledge. It starts a Zenrows crawl from a
URL the user gives, waits for it, and imports each page it kept as Markdown.

Source: https://github.com/ZenRows/zenrows-integrations/tree/main/dist/dify-datasource

## Security and privacy notes

The plugin makes outbound HTTPS calls to one host, `api.zenrows.com`, declared in
`manifest.yaml` under `network.domains`. They are:

- `POST /v1/crawls` to start the crawl, and `GET /v1/crawls/{id}` and
  `GET /v1/crawls/{id}/contents/{id}` to read its progress and its pages. All three
  go through the Zenrows Python SDK (`zenrows`), so the host is held inside the SDK
  rather than written in this plugin's source.
- `GET /v1/subscriptions/self/details` when the user saves the credential, to check
  the key. It reads the account's own billing state and spends no credits.

The one credential is the user's Zenrows API key, supplied in Dify and stored
encrypted by Dify. The plugin reads it to authenticate those requests. It is never
logged and never written to disk, and every message and exception the plugin
produces is passed through a redaction helper that replaces the key with `***`
before it can reach a log or the user.

The plugin reads no local files, runs no subprocess, evaluates no code, opens no
inbound port, and keeps no database, cache or other state between runs. The pages
it imports go to the user's own Dify knowledge base and nowhere else.

The crawl is read-only web fetching of public pages, bounded by the start URL's
domain and by the page limit the user sets. `PRIVACY.md` carries the full policy.
