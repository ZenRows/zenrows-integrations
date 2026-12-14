// The README that ships inside the .difypkg.
//
// A code host's platforms/<host>/README.md documents the integration in this
// repo and is deliberately left out of dist/. Dify's Marketplace review asks
// for a README inside the package itself, covering setup, usage, the
// credential it needs and where it connects, so this builds that one. The two
// have different readers: the one here is for whoever maintains this host, and
// this one is for whoever installs the plugin.
//
// fill() is not applied to what a host renderer returns, so it is called here.
// That is what lets the cost sentence come from shared/billing.yaml and
// shared/text/ rather than being written out, which would go stale the next
// time the rates move.
//
// npm run render runs this.

const where = "platforms/dify-datasource/scripts/render.mjs";

const readme = `# Zenrows Crawl for Dify Knowledge

Import a website into a Dify knowledge base. You give the data source a start URL;
Zenrows Crawl walks the public pages under it and hands each one to Dify as
Markdown, with a title and a short description.

Source: https://github.com/ZenRows/zenrows-integrations/tree/main/dist/dify-datasource

## Installation and setup

1. Install the plugin in your Dify workspace.
2. Open **Knowledge** and create a knowledge base from a **Website** source.
3. Pick **Zenrows Crawl** and paste your Zenrows API key when Dify asks for the
   credential. Dify stores it encrypted in your workspace.

## Credentials

The plugin needs one credential, your Zenrows API key, which you will find in the
[Zenrows dashboard](https://app.zenrows.com/). Saving it reads your subscription
details, so connecting the data source uses no credits. Don't have an account?
[Sign up here](https://app.zenrows.com/register).

## Connection requirements

The plugin talks to one host, \`api.zenrows.com\`, over HTTPS, and to nothing else.
A self-hosted Dify behind an outbound proxy or an allowlist has to let that host
through. The plugin opens no inbound port and needs no webhook.

## Usage

Fill in the form Dify shows for the data source:

| Field | What it does |
|---|---|
| Start URL | The page the crawl starts from. The crawl stays on its domain and subdomains. |
| URL patterns to include | Keep only URLs containing one of these comma-separated substrings. |
| URL patterns to exclude | Drop URLs containing one of these. An exclude wins over an include. |
| Maximum crawl depth | Link hops to follow from the start URL. Empty means no depth limit. |
| Maximum pages to crawl | Where the crawl stops. Defaults to 10. |

For example, to import a documentation site's guides and nothing else, start from
\`https://example.com/docs/\`, include \`/docs/\`, and exclude \`/docs/changelog/\`.

An include pattern also decides which links the crawl opens, not only which pages
it keeps. If the pages you want are linked from a listing page on another path,
include that path too, or the crawl never reaches them.

Dify imports the crawl as it runs: the data source reports progress while the
crawl discovers URLs, then delivers every page whose content came back. A crawl
that finishes having matched no page is not an error; it imports nothing, and the
usual cause is an include pattern that nothing matches.

Some outcomes import fewer pages than you asked for without failing, and Dify has
no way to show you a message about any of them. A crawl that runs past 30 minutes
is stopped and delivers the pages it reached by then. A crawl that stops because
the account ran out of credits, or the key hit its credit cap, delivers the pages
it had already fetched. A page whose own fetch failed is left out of the import.
In each case the import succeeds with fewer documents, so check the page count
against what you expected, and read the crawl in your Zenrows account to see why
it ended.

A site that builds its pages in the browser may import almost nothing. Crawl
fetches each page without running JavaScript unless that fetch fails, so a page
whose text is written by JavaScript arrives as whatever its HTML holds without
it, which on some sites is a line asking you to enable JavaScript. Open one
imported document before trusting the rest.

One import carries a bounded amount of content, because Dify reads everything
an import delivers as a single message and caps how large that message can be.
How many pages fit depends on how heavy they are: a documentation site with
long pages reaches the cap around fifty, a site of short pages goes into the
hundreds. A crawl that goes over is refused rather than shortened, and the
message tells you how many of that site's pages fit, so running it again with
that number imports everything it can. A self-hosted Dify whose operator has
raised its plugin buffer still stops at the default, which is the only value
a plugin can count on.

## Cost

{{cost:after_run}}

## Support

- Documentation: https://docs.zenrows.com
- Contact: support@zenrows.com
`;

export default function render({ fill }) {
  const text = fill(readme);
  // fill() leaves a token it does not know as it is, and the render's
  // leftover-token sweep would then fail the build. Catching it here names the
  // file a reader can fix instead.
  const leftover = text.match(/\{\{[^}\n]*\}\}/);
  if (leftover) throw new Error(`${where}: the README still has ${leftover[0]}`);
  return { "README.md": text };
}
