"""Crawl a site from one start URL."""

from __future__ import annotations

import time
from collections.abc import Sequence
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Literal

from airflow.sdk import BaseOperator

from zenrows_provider.exceptions import (
    ZenrowsError,
    ZenrowsJobError,
    ZenrowsJobFatalError,
    ZenrowsWaitTimeout,
)
from zenrows_provider.hooks.zenrows import ZenrowsHook
from zenrows_provider.jobs import CrawlState
from zenrows_provider.operators.fetch import ZENROWS_COLOR
from zenrows_provider.triggers.zenrows import ZenrowsJobTrigger
from zenrows_provider.version_compat import conf

if TYPE_CHECKING:
    from airflow.sdk import Context

__all__ = ["ZenrowsCrawlOperator"]

KIND = "crawl"
# The spec enumerates exactly five codes for a failed crawl: seed_unreachable,
# no_items_found, insufficient_credits, internal_error, domain_not_allowed.
# These three cannot come out differently on a retry of the same request: the
# account is out of credits, the domain is not prepared, or the start URL and
# patterns match nothing. An unreachable seed and an internal error can.
_FATAL_CRAWL_ERRORS = frozenset({"insufficient_credits", "domain_not_allowed", "no_items_found"})


class ZenrowsCrawlOperator(BaseOperator):
    """Start a crawl, wait for it to end, and return the URLs it kept.

    A crawl that reached ``max_items`` or ``max_pages`` ends ``completed`` with
    the cap in ``stop_reason``, and that is a success: the cap is what you asked
    for. ``stopped`` is the other thing entirely. Only a person or this operator
    stops a crawl, through ``on_kill`` or the ``job_timeout`` path, so a stopped
    crawl holds a prefix of the answer and fails the task, as a stopped batch
    run does.

    :param url: the page the crawl starts from. It stays on that domain and its
        subdomains. Templated.
    :param depth: how many link steps to follow. Omit it to follow links until a
        cap stops the crawl.
    :param max_items: stop after keeping this many URLs.
    :param max_pages: stop after fetching this many pages. This is what caps the
        cost, so neither cap is templated: a rendered string that failed to
        parse would silently become the API default of 100.
    :param output_format: ``html`` also stores each kept page, readable through
        ``ZenrowsHook.get_crawl_content``.
    :param job_timeout: how long the crawl may take, and the deadline both
        branches poll to. A deferral is given a little longer, so the trigger
        reaches its own deadline first and gets to stop the crawl.
    :param deferrable: wait on the triggerer instead of holding a worker slot.
    """

    template_fields: Sequence[str] = ("url", "include_patterns", "exclude_patterns", "idempotency_key")
    ui_color = ZENROWS_COLOR

    def __init__(
        self,
        *,
        url: str,
        depth: int | None = None,
        max_items: int | None = None,
        max_pages: int | None = None,
        include_patterns: Sequence[str] | None = None,
        exclude_patterns: Sequence[str] | None = None,
        output_format: Literal["html"] | None = None,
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
        self.url = url
        self.depth = depth
        self.max_items = max_items
        self.max_pages = max_pages
        self.include_patterns = include_patterns
        self.exclude_patterns = exclude_patterns
        self.output_format = output_format
        self.max_results = max_results
        self.poll_interval = poll_interval
        self.job_timeout = job_timeout
        self.cancel_on_kill = cancel_on_kill
        self.idempotency_key = idempotency_key
        self.zenrows_conn_id = zenrows_conn_id
        self.deferrable = deferrable
        self._crawl_id: str | None = None

    def execute(self, context: Context) -> dict[str, Any]:
        hook = ZenrowsHook(self.zenrows_conn_id)
        body = self._body()
        key = self.idempotency_key or hook.idempotency_key(context, body)
        if self.deferrable:
            # Never None, or a deployment with no triggerer leaves this task
            # deferred for good: nothing reaps a NULL trigger timeout. Longer
            # than the deadline the trigger was given, so the trigger is the
            # one that gives up: see ZenrowsHook.defer_margin.
            # Worked out before the job is bought, because it reads the connection.
            timeout = self.job_timeout + timedelta(seconds=hook.defer_margin(self.poll_interval))
        crawl_id = hook.create_job(KIND, body, idempotency_key=key)
        self._crawl_id = crawl_id
        self.log.info("Started Zenrows crawl %s from %s", crawl_id, self.url)
        with hook.paid_job(KIND, crawl_id, cancel=self.cancel_on_kill):
            context["ti"].xcom_push(key="zenrows_crawl_id", value=crawl_id)

            deadline = time.time() + self.job_timeout.total_seconds()
            if self.deferrable:
                self.defer(
                    trigger=ZenrowsJobTrigger(
                        job_kind=KIND,
                        job_id=crawl_id,
                        zenrows_conn_id=self.zenrows_conn_id,
                        poll_interval=self.poll_interval,
                        deadline=deadline,
                        cancel_on_kill=self.cancel_on_kill,
                    ),
                    method_name="execute_complete",
                    timeout=timeout,
                )
            crawl = hook.wait_for_job(KIND, crawl_id, poll_interval=self.poll_interval, deadline=deadline)
        return self._finish(hook, crawl)

    def execute_complete(self, context: Context, event: dict[str, Any] | None = None) -> dict[str, Any]:
        if event is None:
            raise ZenrowsError("The Zenrows trigger returned no event.")
        crawl_id = str(event.get("job_id") or "")
        hook = ZenrowsHook(self.zenrows_conn_id)
        outcome = event.get("outcome")
        if outcome == "timeout":
            self._cancel(hook, crawl_id)
            raise ZenrowsWaitTimeout(str(event.get("message") or f"Crawl {crawl_id} timed out."))
        if outcome == "error":
            self._cancel(hook, crawl_id)
            message = str(event.get("message") or f"Polling crawl {crawl_id} failed.")
            raise (ZenrowsJobFatalError if event.get("permanent") else ZenrowsJobError)(message)
        return self._finish(hook, hook.get_job(KIND, crawl_id, ended=True))

    def on_kill(self) -> None:
        if self._crawl_id:
            self._cancel(ZenrowsHook(self.zenrows_conn_id), self._crawl_id)

    def _body(self) -> dict[str, Any]:
        body: dict[str, Any] = {"url": self.url}
        optional = {
            "depth": self.depth,
            "max_items": self.max_items,
            "max_pages": self.max_pages,
            "include_patterns": list(self.include_patterns) if self.include_patterns else None,
            "exclude_patterns": list(self.exclude_patterns) if self.exclude_patterns else None,
            "output_format": self.output_format,
        }
        body.update({k: v for k, v in optional.items() if v is not None})
        return body

    def _cancel(self, hook: ZenrowsHook, crawl_id: str) -> None:
        if self.cancel_on_kill and crawl_id:
            hook.cancel_job(KIND, crawl_id)

    def _finish(self, hook: ZenrowsHook, crawl: CrawlState) -> dict[str, Any]:
        self._verdict(crawl)
        rows: list[dict[str, Any]] = []
        truncated = False
        for row in hook.iter_results(KIND, crawl.crawl_id, ended=True):
            if len(rows) >= self.max_results:
                truncated = True
                self.log.warning(
                    "Crawl %s kept more than max_results=%s URLs; read the rest with "
                    "ZenrowsHook.iter_results.",
                    crawl.crawl_id,
                    self.max_results,
                )
                break
            rows.append(dict(row))
        return {
            "crawl_id": crawl.crawl_id,
            "status": crawl.status,
            "stop_reason": crawl.stop_reason,
            "pages_fetched": crawl.pages_fetched,
            "pages_failed": crawl.pages_failed,
            "items_found": crawl.items_found,
            "results": rows,
            "results_truncated": truncated,
        }

    def _verdict(self, crawl: CrawlState) -> None:
        if crawl.status == "failed":
            message = (
                f"Crawl {crawl.crawl_id} failed: {crawl.error_code or 'no code'}"
                f"{f' ({crawl.error_detail})' if crawl.error_detail else ''}."
            )
            if crawl.error_code in _FATAL_CRAWL_ERRORS:
                raise ZenrowsJobFatalError(message)
            raise ZenrowsJobError(message)
        if crawl.status == "stopped":
            # Fatal rather than retryable: the crawl ran, it was billed, and the
            # same request would start a second one. Its id is in XCom, so the
            # partial results stay readable through ZenrowsHook.iter_results.
            raise ZenrowsJobFatalError(
                f"Crawl {crawl.crawl_id} was stopped "
                f"({crawl.stop_reason or 'no reason reported'}) before it finished; it kept "
                f"{crawl.items_found} items from {crawl.pages_fetched} pages."
            )
        if crawl.stop_reason:
            self.log.info("Crawl %s ended on %s, as asked.", crawl.crawl_id, crawl.stop_reason)
