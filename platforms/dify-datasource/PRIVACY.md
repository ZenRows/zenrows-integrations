# Privacy Policy

This plugin connects Dify Knowledge to Zenrows Crawl. You give it a start URL; Zenrows Crawl walks the
public pages of that website and returns each page as Markdown, which Dify indexes into your knowledge base.

## Data Collection

The plugin stores nothing itself: no database, no cache, no files on disk and no telemetry. It processes
two things when a crawl runs:

- **Your Zenrows API key.** You supply it when you connect the data source in Dify. Dify stores it as an
  encrypted credential in your own workspace. The plugin reads it only to authenticate each request to
  Zenrows, and never logs it or writes it to disk.
- **The crawl settings you choose.** The start URL, the include and exclude patterns, the depth and the
  maximum number of pages are sent to Zenrows to run the crawl you asked for.

Zenrows runs the crawl on its own infrastructure. It records your use of the service, including the URLs
you submit, as described in the [Zenrows Privacy Policy](https://www.zenrows.com/legal/privacy), and it
stores the crawl and its pages so they can be read back.

The plugin collects no personal data about you and does not profile users. The pages it imports are
whatever is published at the URL you give it, and those pages may themselves contain personal data, such
as names or email addresses on a staff page. You decide what to crawl and what enters your knowledge base.

## Data Usage

The plugin talks to one host and no other: `https://api.zenrows.com`. It uses it to start the crawl, read
its progress, and download each page Zenrows has fetched. That is also the only domain the plugin declares
in its manifest.

Zenrows fetches the pages and returns their content to your Dify workspace, where Dify stores it in the
knowledge base you chose. The plugin shares nothing with any other third party. Zenrows' handling of the
content it fetches for you is covered by the [Zenrows Terms and Conditions](https://www.zenrows.com/legal/terms)
and the [Data Processing Agreement](https://www.zenrows.com/legal/data-processing-agreement).

## Data Retention

The plugin retains nothing between runs: no database, no cache and no persistent storage. What happens
to the data a crawl produces depends on where it sits:

- **In your Dify knowledge base.** The imported documents are under your control. Deleting them in Dify
  removes them from the knowledge base.
- **On your Zenrows account.** The crawl and the pages Zenrows fetched for it stay there. The plugin
  neither deletes them nor offers a way to. For questions about this data, including its removal,
  contact [success@zenrows.com](mailto:success@zenrows.com).
- **Your Zenrows API key.** It belongs to your Zenrows account, not to Dify. Removing the credential in
  Dify stops the plugin using it, and you can rotate, disable or delete the key itself in your Zenrows
  account.

Data held by Zenrows is governed by the Zenrows Terms and the Data Processing Agreement linked above.

## Compliance

Zenrows Crawl is built for public web data, and every crawl stays inside clear boundaries:

- **Public pages only.** The start URL must be a public `http` or `https` address. Crawl does not start
  from IP addresses or private network addresses, and it does not follow links to hosts that are not public.
- **One domain per crawl.** A crawl stays on the start URL's registrable domain, subdomains
  included. A crawl that starts at `docs.example.com` can return pages from `app.example.com`,
  and never leaves `example.com`.
- **Read-only.** Crawl never opens a link that would change something on the site, such as add-to-cart
  or checkout. The plugin sends no login credentials to the sites it crawls.
- **You set the scope.** You choose the include and exclude patterns, the depth and the maximum number of
  pages, and the crawl stops there.

Use of Zenrows is governed by the [Zenrows Terms and Conditions](https://www.zenrows.com/legal/terms)
and the [Zenrows acceptable use guidelines](https://docs.zenrows.com/forbidden-sites). Under them:

- Zenrows' acceptable use policy does not permit crawling the websites of banks, payment processors,
  visa and permit services, or government agencies.
- You must not brute-force login forms, extract private personal information in breach of the GDPR or
  other privacy laws, scrape copyrighted content without permission, or place a heavy traffic load on
  websites.
- You are responsible for having the right to crawl, store and use the content you import, under the
  laws that apply to you and the terms of the websites you crawl.

Zenrows is ISO 27001 certified and SOC 2 Type II audited; details at the [Zenrows Trust Center](https://trust.zenrows.com).

## Contact

Privacy and compliance questions: [success@zenrows.com](mailto:success@zenrows.com)
