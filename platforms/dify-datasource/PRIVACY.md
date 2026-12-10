# Privacy Policy

This plugin connects Dify Knowledge to Zenrows Crawl. You give it a start URL; Zenrows Crawl walks the
public pages of that website and returns each page as Markdown, which Dify indexes into your knowledge base.

## Data Collection

The plugin itself stores nothing. It processes two things when a crawl runs:

- **Your Zenrows API key.** You supply it when you connect the data source in Dify. Dify stores it as an
  encrypted credential in your own workspace. The plugin reads it only to authenticate each request to
  Zenrows, and never logs it or writes it to disk.
- **The crawl settings you choose.** The start URL, the include and exclude patterns, the depth and the
  maximum number of pages are sent to Zenrows to run the crawl you asked for.

The plugin does not collect personal data, does not profile users and has no telemetry of its own.

## Data Usage

Requests go to Zenrows and nowhere else:

- `https://api.zenrows.com`: starting a crawl, reading its progress and reading each page

Zenrows fetches the pages and returns their content to your Dify workspace, where Dify stores it in the
knowledge base you chose. The plugin shares nothing with any other third party. Zenrows keeps each crawl and
its results on your Zenrows account so they can be read back. Zenrows' handling of that data is covered by
the Zenrows Privacy Policy: https://www.zenrows.com/legal/privacy

## Data Retention

The plugin retains nothing between runs: no database, no cache and no persistent storage. The pages you
import live in your Dify knowledge base, under your control; delete the documents there to remove them.
Your API key's lifetime is controlled by your Dify workspace; remove the credential there to delete it.
Data held by Zenrows is governed by the Zenrows Privacy Policy linked above.

## Compliance

Zenrows Crawl is built for public web data, and every crawl stays inside clear boundaries:

- **Public pages only.** The start URL must be a public `http` or `https` address. Crawl does not start
  from IP addresses or private network addresses, and it does not follow links to hosts that are not public.
- **One website per crawl.** A crawl stays on the start URL's domain and its subdomains.
- **Read-only.** Crawl never opens a link that would change something on the site, such as log-out, delete
  or add-to-cart. The plugin sends no login credentials to the sites it crawls.
- **You set the scope.** You choose the include and exclude patterns, the depth and the maximum number of
  pages, and the crawl stops there.

Use of Zenrows is governed by the Zenrows Terms and Conditions
(https://www.zenrows.com/legal/terms) and the Zenrows acceptable use guidelines
(https://docs.zenrows.com/forbidden-sites). Under them:

- Zenrows does not give access to the websites of banks, payment processors, visa and permit services,
  or government agencies.
- You must not brute-force login forms, extract private personal information in breach of the GDPR or
  other privacy laws, scrape copyrighted content without permission, or place a heavy traffic load on
  websites. Respect each website's `robots.txt`.
- You are responsible for having the right to crawl, store and use the content you import, under the
  laws that apply to you and the terms of the websites you crawl.

Zenrows is ISO 27001 certified and SOC 2 Type II audited; details at https://trust.zenrows.com.

## Contact

Privacy and compliance questions: support@zenrows.com
