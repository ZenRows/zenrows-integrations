# Apache Airflow provider

`airflow-provider-zenrows`, the Zenrows provider package for Apache Airflow 3.
It is a `kind: code` host: `npm run render` writes the published package into
`dist/airflow/`, and that directory is what builds the wheel and goes to PyPI.

This file is for whoever maintains the host. The README the package ships, which
PyPI shows on the project page, is built by `scripts/render.mjs`.

## What it ships

| Piece | Import path |
|---|---|
| Hook | `zenrows_provider.hooks.zenrows.ZenrowsHook` |
| Fetch operator | `zenrows_provider.operators.fetch.ZenrowsFetchOperator` |
| Extract operator | `zenrows_provider.operators.extract.ZenrowsExtractOperator` |
| Batch operator | `zenrows_provider.operators.batch.ZenrowsBatchOperator` |
| Crawl operator | `zenrows_provider.operators.crawl.ZenrowsCrawlOperator` |
| Trigger | `zenrows_provider.triggers.zenrows.ZenrowsJobTrigger` |
| Exceptions | `zenrows_provider.exceptions` |

Airflow finds all of it through one entry point in the `apache_airflow_provider`
group, which points at `zenrows_provider.get_provider_info:get_provider_info`.
That function also declares the connection form, because the Airflow 3 UI reads
`conn-fields` and `ui-field-behaviour` from the provider info and never calls the
hook's `get_connection_form_widgets()` or `get_ui_field_behaviour()`.

## How the code is split

The rule is one sentence: per-product knowledge is written out, per-lifecycle
machinery is written once.

Written once, in the hook and in `exceptions.py`: the transport, the two base
URLs, header auth, the retry policy, the problem-body to exception table, cursor
pagination, and the poll-to-terminal loop, which takes the product as an
argument. Written once in `triggers/zenrows.py`: one `ZenrowsJobTrigger` serving
both job products.

Written twice on purpose, in `jobs.py` and in the operators: the status
vocabularies, what counts as terminal, what `stopped` means, the request body,
the verdict and the XCom shape. Those really do differ. A crawl that reached a
cap ends `completed` with the cap in `stop_reason`, while a batch run that
exhausted its tasks ends `completed` whether or not any task succeeded, so the
same word means a success in one and needs the per-task counts in the other. No
shared base class states both without the reader learning the base and the
override to find out why a task failed.

So a reviewer has one question per line. Does it name `httpx`, a cursor, a status
code or a delay? It belongs in the hook, and a second copy is a bug. Does it name
`latest_run`, `stop_reason` or `coverage`? It belongs to one product and must not
appear in the other's files.

Two tests hold that split up rather than leaving it to reviewers.
`tests/test_module_boundaries.py` parses the imports: a batch module may not
import a crawl module, nothing outside the hook imports `httpx`, and
`get_provider_info.py` imports nothing at all. `tests/test_job_contract.py` is one
parametrized suite over both job products, asserting what the duplicated code
must agree on.

## Things in here that are load-bearing

- **Class names start `Zenrows`, never with a capital R in the middle.**
  `npm run validate` fails on that spelling outside the GitHub org path and the
  `X-ZenRows-Client` header, and this file names the classes it documents. Our
  published Python SDK keeps the capital R in its client class, so the two
  spellings do diverge. That is deliberate, not a typo to fix.
- **Python is filled, so no value the spec owns is written out here.** The two
  base URLs come from `{{api:GET / server}}` and `{{api:POST /jobs server}}`,
  the request timeout from `shared/vars.yaml` and its sentence from
  `shared/text/request-timeout.md`, and `__version__` from `{{version}}` like
  every other host's version. `scripts/render.mjs` is down to the one file this
  host cannot keep as source, the README PyPI shows.
- **No bare Jinja macro anywhere.** `{{ ds }}` and `{{ data_interval_start }}`
  collide with this repo's own `{{…}}` syntax and fail the render, which reads
  them as a variable it does not have and names the source file. Dotted, piped
  and called forms such as `{{ params.url }}` ship fine. Independently, `{{ ds }}` is undefined in a
  manual run of an unscheduled DAG, where `logical_date` is None, so the example
  DAGs would fail at template-render time even if the repo allowed it.
- **Two API hosts.** Fetch, Extract and Crawl go to `api.zenrows.com/v1`; every
  Batch call goes to `async.api.zenrows.com/v1`. The connection carries both, as
  `host` and the `batch_host` extra. A one-host hook passes a local test and
  fails in production.
- **The trigger serializes primitives only.** Its row holds the connection id,
  never a connection, a hook or the API key.
- **`defer()` always gets a real timeout, and a longer one than the trigger's.**
  The scheduler reaps a deferred task with `trigger_timeout < utcnow()`, and
  NULL never satisfies that, so a task deferred with `timeout=None` waits
  forever on a deployment whose triggerer is down. Equal to the trigger's own
  deadline is the other failure: Airflow's timeout wins the race, fails the task
  with no `execute_complete`, and nothing cancels the job, which goes on running
  and being billed. `ZenrowsHook.defer_margin` sizes the gap from the hook's own
  retry policy, because the trigger's last read can be in its fourth attempt
  when the deadline passes.
- **A kill looks like a restart before Airflow 3.4.** Those versions never call a
  trigger's `on_kill`; they cancel `run()`, as a triggerer shutdown does, and they
  cancel it again on every loop. So the trigger asks whether the task still waits
  for this job, and does it in a task of its own that the next cancel cannot
  abort. Unit tests alone missed both halves, so try a change here on a real
  3.1 or 3.2: kill, clear, and restart the triggerer.
- **Changing a trigger needs a triggerer restart.** The running triggerer keeps
  the old module. Recreate the container when testing a trigger change.
- **The async connection lookup does not work in a 3.1 triggerer.**
  `aget_connection` reads the connection through the task supervisor there, and
  a triggerer has none, so it raises on importing `SUPERVISOR_COMMS`. The hook
  falls back to reading it in a worker thread, which keeps the event loop free
  and is the part that matters. Later releases resolve it without the
  supervisor, so the fallback is dead code on them.

## The gate

```bash
bash platforms/airflow/scripts/check.sh
```

It checks that the committed render is current, builds the wheel, and installs
that wheel into one container per Airflow version in `airflow_versions`, each
with that version's own official constraints file. In each it runs the unit
suite and then Airflow's own provider discovery, because a package that imports
cleanly can still fail to register. Every pin is in `vars.yaml`, so moving one is
its own pull request. It needs Docker and network access, no Python of its own,
and no credentials: nothing in it calls the Zenrows API.

Installing each release under its own constraints file is not belt-and-braces. A
bare `pip install apache-airflow==3.1.0` in a clean image does not resolve.

`.github/workflows/airflow.yml` runs the same script.

## Releasing

`dist/airflow` is a release-please package, starting at `0.1.0`, tagged
`airflow-v<version>`. `release-as` in `release-please-config.json` pins that first
version; remove it once 0.1.0 is out, or every later release is 0.1.0 too. Both `pyproject.toml` and `src/zenrows_provider/__init__.py`
carry the `# x-release-please-version` annotation and are listed as that package's
`extra-files`, so a release PR moves the version in the same two places the
render would.

The `publish-pypi` job in `.github/workflows/release.yml` builds the sdist and the
wheel from `dist/airflow` at the tag and uploads them with PyPI trusted
publishing, which mints a short-lived token from the workflow's OIDC identity and
needs no stored secret.

**That job is expected to fail until somebody creates the PyPI project.** Trusted
publishing has to be set up before the first upload, and a pending publisher can
only be created by a person with a PyPI account: on https://pypi.org, under
*Your projects, Publishing*, add a pending publisher for the project name
`airflow-provider-zenrows` for `ZenRows/zenrows-integrations`, workflow
`release.yml` and environment `release`. The first release before that exists
tags and publishes everything else and leaves one red job; re-run it once the
publisher is there.

## Not in this version

Streaming partial crawl results while the crawl runs, reattaching to an
in-flight job after a worker crash on the non-deferrable branch, and operators
for prepared domains, batch schedules, webhooks and exports. Each is recorded in
the design rather than forgotten.
