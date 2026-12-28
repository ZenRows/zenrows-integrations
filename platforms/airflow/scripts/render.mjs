// The one file this host cannot keep as source: README.md.
//
// A code host's platforms/<host>/README.md documents the integration in this
// repo and is deliberately left out of dist/, but PyPI shows a package's own
// README on its project page, so the package needs one. The two have different
// readers: the one in platforms/ is for whoever maintains this host, this one
// is for whoever installs the provider.
//
// Everything else, src/zenrows_provider/__init__.py and its {{version}}
// included, is a source file now that the render fills .py.
//
// fill() is not applied to what a host renderer returns, so it is called here.
// That is what lets the cost sentences come from shared/billing.yaml rather
// than being written out, which would go stale the next time the rates move.
//
// npm run render runs this.

const where = "platforms/airflow/scripts/render.mjs";

const readme = ({ apiHost, batchHost, timeoutSeconds }) => `# Zenrows provider for Apache Airflow

Operators, a hook and a trigger for the Zenrows API: Fetch one page, Extract
structured fields from one page, run a Batch job over many URLs, and Crawl a
site from one start URL.

Source: https://github.com/ZenRows/zenrows-integrations/tree/main/dist/airflow

## Installation

\`\`\`bash
pip install airflow-provider-zenrows
\`\`\`

It needs Apache Airflow 3.1 or newer on Python 3.11 or newer, and brings no
dependency of its own.

## The connection

Add one connection of type **Zenrows**. Its id defaults to \`zenrows_default\`.

| Field | What it holds |
|---|---|
| Password | Your Zenrows API key, from the [Zenrows dashboard](https://app.zenrows.com/). |
| Host | The API base URL. Leave it blank for \`${apiHost}\`. |
| Batch API URL | Batch runs on its own host. Leave it blank for \`${batchHost}\`. |
| Timeout (s) | How long one HTTP request may take. Leave it blank for ${timeoutSeconds}. |

Without the UI:

\`\`\`bash
airflow connections add zenrows_default --conn-json '{
  "conn_type": "zenrows",
  "password": "YOUR_API_KEY"
}'
\`\`\`

The key travels in the \`X-API-Key\` header and never in a URL, so a failed
request cannot write it into a task log.

## Fetch one page

\`\`\`python
from zenrows_provider.operators.fetch import ZenrowsFetchOperator

page = ZenrowsFetchOperator(
    task_id="page",
    url="{{ params.url }}",
    js_render=True,
    response_type="markdown",
)
\`\`\`

It returns \`{"content", "content_encoding", "content_type", "status_code",
"target_status_code", "request_id", "credits"}\`. \`target_status_code\` is the
site's own status when it differs from \`status_code\`, for example the 404 of a
page kept with \`allowed_status_codes="404"\`, and otherwise null.
Quote \`request_id\` in a support ticket.

The whole page is in \`content\`, base64 when the body is not text, such as a PDF
or a screenshot. XCom is Airflow's metadata database, so a DAG that fetches big
pages, or many of them, should call the hook from a task of its own and write
the body where bodies belong:

\`\`\`python
import hashlib

from airflow.sdk import task

from zenrows_provider.hooks.zenrows import ZenrowsHook


@task
def fetch_to_storage(url: str) -> str:
    page = ZenrowsHook().fetch(url, {"js_render": True})
    key = f"pages/{hashlib.sha256(url.encode()).hexdigest()}.html"
    # your own object store; only the key goes to XCom
    return key
\`\`\`

## Extract structured fields

\`\`\`python
from zenrows_provider.operators.extract import ZenrowsExtractOperator

fields = ZenrowsExtractOperator(
    task_id="fields",
    url="{{ params.url }}",
    extract="auto",
)
\`\`\`

It returns \`{"data", "request_id", "credits"}\`, where \`data\` is the parsed JSON.
Pass \`css_extractor\` instead of \`extract\` to map your own keys to CSS selectors;
exactly one of the two is required. A domain Zenrows has not prepared yet answers
403 \`REQS007\`, which fails the task without retrying it.

## Batch many URLs

\`\`\`python
from datetime import timedelta

from zenrows_provider.operators.batch import ZenrowsBatchOperator

job = ZenrowsBatchOperator(
    task_id="job",
    urls=["https://example.com/a", "https://example.com/b"],
    zenrows_params={"js_render": True},
    deferrable=True,
    poll_interval=30.0,
    job_timeout=timedelta(hours=6),
)
\`\`\`

It returns \`{"job_id", "status", "total", "successful", "failed",
"failure_reasons", "results", "results_truncated"}\`. Each result row names a task
and how it ended; page bodies stay in Zenrows, because XCom is the metadata
database. Read one with
\`ZenrowsHook().get_batch_task_content(job_id, task_id)\`.

## Crawl a site

\`\`\`python
from zenrows_provider.operators.crawl import ZenrowsCrawlOperator

crawl = ZenrowsCrawlOperator(
    task_id="crawl",
    url="https://example.com/",
    max_pages=50,
    include_patterns=["/docs/"],
    deferrable=True,
)
\`\`\`

It returns \`{"crawl_id", "status", "stop_reason", "pages_fetched",
"pages_failed", "items_found", "results", "results_truncated"}\`. A crawl that
reached \`max_items\` or \`max_pages\` ends \`completed\` with the cap in
\`stop_reason\`, which is a success. A crawl someone stopped ends \`stopped\` with
part of the answer, and that fails the task.

## Waiting without holding a worker

Batch and Crawl take \`deferrable=True\`, which hands the wait to the triggerer and
frees the worker slot and the pool slot for the whole job. Your deployment needs
a running \`airflow triggerer\` for it. Leave it off and the operator polls in
place, which is simpler and costs one worker slot per running job.

Set \`[operators] default_deferrable = True\` in your Airflow configuration to
make it the default for every operator that offers it.

Both branches end at \`job_timeout\`, a real \`timedelta\`. A deferral is given
that plus a margin, so the trigger reaches its own deadline first, reports the
timeout and cancels the job; Airflow's own timeout firing first would fail the
task outright and leave the job running and billed. The margin is never None
either, because a deferral with no timeout sits in \`deferred\` forever on a
deployment whose triggerer is down: nothing reaps it.

## Retries

A failure the same request would hit again (a bad key, no credits, a malformed
request, an unprepared domain) raises a \`ZenrowsFatalError\`, which fails the task
at once instead of spending its retry budget. Everything else raises
\`ZenrowsError\`, which your task's \`retries\` governs as usual. The classification
survives a deferral, so a deferred task that runs out of credits fails once.

\`\`\`python
from zenrows_provider.exceptions import ZenrowsError, ZenrowsFatalError
\`\`\`

## Paying twice for one job

Both create endpoints take an \`Idempotency-Key\`, and the operators send one
derived from the DAG id, the task id, the run id, the map index, the try number
and the request body. A create whose response was lost gets that job back on
the hook's own retry rather than a second billed one. A retry or a Clear, and a
worker that dies after submitting, start a fresh job, which is billed again.
Pass \`idempotency_key\` yourself, templated, to control that.

An outage of Zenrows, the network or Airflow itself does not buy a second job,
and neither does a task that reaches its \`execution_timeout\`:

- While the job runs, a poll that fails is tried again until \`job_timeout\`. A
  task that stops waiting for any reason tries to cancel its job, unless you set
  \`cancel_on_kill=False\`, and fails without a retry.
- Once the job has ended, its results are read for up to 10 minutes. After that
  the task fails without a retry. The job's id is in XCom, and
  \`ZenrowsHook().iter_results(kind, job_id)\` reads its results.
- A create that gets no clear answer is tried again under the same key for up to
  10 minutes, and then fails without a retry. Check your Zenrows dashboard for
  the job before you clear the task.

## Cost

- Fetch and Extract: {{cost:per_credit}}
- Batch and Crawl: {{cost:after_run}}
- Reading a job, a crawl or their results: {{cost:free}}

## Support

- Documentation: https://docs.zenrows.com
- Contact: {{contact_email}}
`;

export default function render({ values, fill }) {
  // The spec's server URLs carry the version prefix; a connection holds the
  // host alone, which is what these lines tell a reader to leave blank for.
  const host = (token) => JSON.parse(fill(token)).split("/").slice(0, 3).join("/");
  const out = {
    "README.md": fill(
      readme({
        apiHost: host("{{api:GET / server}}"),
        batchHost: host("{{api:POST /jobs server}}"),
        timeoutSeconds: values.request_timeout_ms / 1000,
      }),
    ),
  };
  // fill() leaves a token it does not know as it is, and the render's
  // leftover-token sweep would then fail the build. Catching it here names the
  // file a reader can fix instead.
  for (const [path, text] of Object.entries(out)) {
    const leftover = text.match(/\{\{(?![ ]*(?:params|dag_run|var|ti|task_instance|macros)\.)[^}\n]*\}\}/);
    if (leftover) throw new Error(`${where}: ${path} still has ${leftover[0]}`);
  }
  return out;
}
