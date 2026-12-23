"""Scrape many URLs in one Zenrows Batch job."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Literal

from airflow.sdk import BaseOperator

from zenrows_provider.exceptions import (
    ZenrowsError,
    ZenrowsFatalError,
    ZenrowsJobError,
    ZenrowsJobFatalError,
    ZenrowsWaitTimeout,
)
from zenrows_provider.hooks.zenrows import ZenrowsHook
from zenrows_provider.jobs import BatchRun
from zenrows_provider.operators.fetch import ZENROWS_COLOR
from zenrows_provider.triggers.zenrows import ZenrowsJobTrigger
from zenrows_provider.version_compat import conf

if TYPE_CHECKING:
    from airflow.sdk import Context

__all__ = ["ZenrowsBatchOperator"]

KIND = "batch"
# A presigned link that dies in a couple of hours has no business sitting in the
# metadata database, so it is dropped from every result row.
_ROW_FIELDS = ("task_id", "url", "status", "external_id")


# Why a whole run can fail and a retry could not help. The API may add reasons,
# and one this version does not know is left to the task's retries.
_FATAL_RUN_FAILURES = frozenset({"insufficient_credits", "subscription_inactive", "api_key_cap_reached"})


class ZenrowsBatchOperator(BaseOperator):
    """Submit a Batch job, wait for its run to end, and return its result rows.

    Page bodies stay in Zenrows. The rows name each task and how it ended, and
    ``ZenrowsHook.get_batch_task_content`` reads one body on demand, because
    XCom is the metadata database and a batch of ten thousand pages would fill
    it.

    :param urls: the URLs to scrape. Exactly one of ``urls`` and ``tasks``.
    :param tasks: full task objects, when a URL needs its own parameters.
    :param zenrows_params: Fetch parameters for every task in the job.
    :param fail_on_task_failures: fail the task when any URL failed. Off by
        default, because a partial batch is a normal and useful outcome.
    :param max_results: how many rows reach XCom before it is truncated.
    :param poll_interval: the ceiling on the wait between polls, in seconds.
    :param job_timeout: how long the job may take, and the deadline both branches
        poll to. A deferral is given a little longer, so the trigger reaches its
        own deadline first and gets to cancel the job.
    :param idempotency_key: force a fresh job by varying this. Templated.
    :param deferrable: wait on the triggerer instead of holding a worker slot.
    """

    template_fields: Sequence[str] = ("urls", "tasks", "zenrows_params", "idempotency_key")
    template_fields_renderers = {"tasks": "json", "zenrows_params": "json"}
    ui_color = ZENROWS_COLOR

    def __init__(
        self,
        *,
        urls: Sequence[str] | str | None = None,
        tasks: Sequence[Mapping[str, Any]] | str | None = None,
        zenrows_params: Mapping[str, Any] | None = None,
        results_filter: Literal["all", "successful", "failed"] = "all",
        fail_on_task_failures: bool = False,
        max_results: int = 1000,
        poll_interval: float = 30.0,
        job_timeout: timedelta = timedelta(hours=6),
        cancel_on_kill: bool = True,
        idempotency_key: str | None = None,
        zenrows_conn_id: str = ZenrowsHook.default_conn_name,
        deferrable: bool = conf.getboolean("operators", "default_deferrable", fallback=False),
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        if bool(urls) == bool(tasks):
            raise ValueError(
                f"ZenrowsBatchOperator needs exactly one of urls and tasks; got urls={urls!r} "
                f"and tasks={tasks!r}."
            )
        self.urls = urls
        self.tasks = tasks
        self.zenrows_params = zenrows_params
        self.results_filter = results_filter
        self.fail_on_task_failures = fail_on_task_failures
        self.max_results = max_results
        self.poll_interval = poll_interval
        self.job_timeout = job_timeout
        self.cancel_on_kill = cancel_on_kill
        self.idempotency_key = idempotency_key
        self.zenrows_conn_id = zenrows_conn_id
        self.deferrable = deferrable
        self._job_id: str | None = None

    def execute(self, context: Context) -> dict[str, Any]:
        hook = ZenrowsHook(self.zenrows_conn_id)
        body = self._body()
        key = self.idempotency_key or hook.idempotency_key(context, body)
        if self.deferrable:
            # Never None. The scheduler reaps a deferred task with
            # trigger_timeout < utcnow(), and NULL never satisfies that, so a
            # deferral with no timeout waits forever when no triggerer runs.
            # Longer than the deadline the trigger was given, so the trigger
            # is the one that gives up: see ZenrowsHook.defer_margin.
            # Worked out before the job is bought, because it reads the connection.
            timeout = self.job_timeout + timedelta(seconds=hook.defer_margin(self.poll_interval))
        job_id = hook.create_job(KIND, body, idempotency_key=key)
        self._job_id = job_id
        self.log.info("Submitted Zenrows batch job %s", job_id)
        with hook.paid_job(KIND, job_id, cancel=self.cancel_on_kill):
            # Before any waiting, so a task that times out or is killed still leaves
            # the job findable.
            context["ti"].xcom_push(key="zenrows_job_id", value=job_id)

            deadline = time.time() + self.job_timeout.total_seconds()
            if self.deferrable:
                self.defer(
                    trigger=ZenrowsJobTrigger(
                        job_kind=KIND,
                        job_id=job_id,
                        zenrows_conn_id=self.zenrows_conn_id,
                        poll_interval=self.poll_interval,
                        deadline=deadline,
                        cancel_on_kill=self.cancel_on_kill,
                    ),
                    method_name="execute_complete",
                    timeout=timeout,
                )
            run = hook.wait_for_job(KIND, job_id, poll_interval=self.poll_interval, deadline=deadline)
        return self._finish(hook, run)

    def execute_complete(self, context: Context, event: dict[str, Any] | None = None) -> dict[str, Any]:
        if event is None:
            raise ZenrowsError("The Zenrows trigger returned no event.")
        job_id = str(event.get("job_id") or "")
        hook = ZenrowsHook(self.zenrows_conn_id)
        outcome = event.get("outcome")
        if outcome == "timeout":
            self._cancel(hook, job_id)
            raise ZenrowsWaitTimeout(str(event.get("message") or f"Batch job {job_id} timed out."))
        if outcome == "error":
            self._cancel(hook, job_id)
            message = str(event.get("message") or f"Polling batch job {job_id} failed.")
            # The trigger already decided; re-reading the job to rediscover it
            # would cost a call and could answer differently.
            raise (ZenrowsJobFatalError if event.get("permanent") else ZenrowsJobError)(message)
        # Read the run again rather than trusting a serialized copy, so both
        # branches reach the verdict through the same parser.
        return self._finish(hook, hook.get_job(KIND, job_id, ended=True))

    def on_kill(self) -> None:
        if self._job_id:
            self._cancel(ZenrowsHook(self.zenrows_conn_id), self._job_id)

    def _body(self) -> dict[str, Any]:
        tasks = _as_list(self.tasks) if self.tasks else [{"url": url} for url in _as_list(self.urls)]
        body: dict[str, Any] = {"type": "regular", "status": "closed", "tasks": tasks}
        if self.zenrows_params:
            body["zenrows_params"] = dict(self.zenrows_params)
        return body

    def _cancel(self, hook: ZenrowsHook, job_id: str) -> None:
        if self.cancel_on_kill and job_id:
            hook.cancel_job(KIND, job_id)

    def _finish(self, hook: ZenrowsHook, run: BatchRun) -> dict[str, Any]:
        self._verdict(run)
        rows: list[dict[str, Any]] = []
        truncated = False
        for row in hook.iter_results(KIND, run.job_id, results_filter=self.results_filter, ended=True):
            if len(rows) >= self.max_results:
                truncated = True
                self.log.warning(
                    "Batch job %s returned more than max_results=%s rows; read the rest with "
                    "ZenrowsHook.iter_results.",
                    run.job_id,
                    self.max_results,
                )
                break
            rows.append(_result_row(row))
        return {
            "job_id": run.job_id,
            "run_id": run.run_id,
            "status": run.status,
            "total": run.total,
            "successful": run.successful,
            "failed": run.failed,
            "failure_reasons": dict(run.failure_reasons),
            "credits": run.credits,
            "results": rows,
            "results_truncated": truncated,
        }

    def _verdict(self, run: BatchRun) -> None:
        """What a batch run's end state means. Crawl's vocabulary differs: there a
        cap ends the job ``completed`` with the cap in ``stop_reason``, where a
        run that hit no task is ``completed`` with every task failed."""
        if run.status in {"stopped", "deleted"}:
            raise ZenrowsJobFatalError(
                f"Batch job {run.job_id} was {run.status} before it finished; "
                f"{run.total - run.completed} of {run.total} tasks were left unattempted."
            )
        if run.status == "failed":
            # The account-level cause, not the per-task rollup.
            fatal = run.failure_reason in _FATAL_RUN_FAILURES
            raise (ZenrowsJobFatalError if fatal else ZenrowsJobError)(
                f"Batch job {run.job_id} failed: {run.failure_reason or 'no reason reported'}"
                f"{f' ({run.failure_detail})' if run.failure_detail else ''}."
            )
        if run.successful == 0:
            raise ZenrowsJobError(
                f"Batch job {run.job_id} completed with no successful task out of {run.total}: "
                f"{run.failure_reasons or 'no reason reported'}."
            )
        if run.failed:
            message = (
                f"Batch job {run.job_id}: {run.failed} of {run.total} tasks failed "
                f"({run.failure_reasons})."
            )
            if self.fail_on_task_failures:
                raise ZenrowsJobError(message)
            self.log.warning("%s Set fail_on_task_failures=True to make this fail the task.", message)


def _as_list(value: Any) -> list[Any]:
    """A template renders to a string unless the DAG sets
    ``render_template_as_native_obj``, so a list argument can arrive as JSON text."""
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            raise ZenrowsFatalError(
                f"Expected a list or a JSON array, got the string {value[:120]!r}."
            ) from None
        value = parsed
    if not isinstance(value, (list, tuple)):
        raise ZenrowsFatalError(f"Expected a list, got {type(value).__name__}.")
    return list(value)


def _result_row(row: Mapping[str, Any]) -> dict[str, Any]:
    kept = {name: row[name] for name in _ROW_FIELDS if name in row}
    error = row.get("error") or {}
    if error:
        kept["error_code"] = error.get("code")
        kept["error_detail"] = error.get("detail")
    return kept
