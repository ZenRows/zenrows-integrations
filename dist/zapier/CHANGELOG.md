# Changelog

What a Zenrows user reads about a version. `zapier-platform promote` reads this
file from the directory it runs in, refuses to promote a version that has no
section of its own, and sends the section's text to Zapier, so it is
user-facing: Zapier's publishing requirement 1.7 applies and the brand is
"Zenrows".

Within a line, a verb (`New`, `Improved`, `Fix`) must come before an action
reference for Zapier to record which actions a version touched, and a reference
reads `trigger/<key>` or `create/<key>`.

Name the capabilities a version touches, such as Fetch, Extract, Batch or Crawl,
rather than claiming breadth over the API. Most of the API's operations are
marked `not_offered` in `shared/billing.yaml` and never become actions, so a
sentence about the API as a whole is never true of what the app can do. The 1.3.0 section below
says "covering the whole Zenrows API" and is left as it was sent, because it is
the record of what users were shown.

## 1.3.0

New actions covering the whole Zenrows API, and the integration's first trigger.

- New trigger/job_finished fires when a batch job's run ends, so a Zap can start from Zenrows instead of only sitting in the middle of one.
- New create/fetch retrieves a page, with Adaptive Stealth Mode, JavaScript rendering, premium proxies and format conversion as options on the one action.
- New create/extract returns structured fields from a page, and create/list_extract_domains, create/request_extract_domain and create/get_extract_domain_status manage the domains it is prepared for.
- New create/create_batch_job, create/list_batch_jobs, create/get_batch_job, create/get_batch_results, create/get_batch_task_content and create/cancel_batch_job run many URLs as a single job.
- New create/start_crawl, create/get_crawl, create/get_crawl_content, create/download_crawl and create/stop_crawl follow a site's links and collect the pages found.
- Improved output across the new actions, each of which now carries a sample, so a Zap can map fields before the action has ever run.
- Improved error messages, so a rejected request explains what to change instead of reporting a bare HTTP status.

The three original actions are unchanged and still work. They no longer appear when building a new Zap, and every Zap already using them keeps running exactly as before.
