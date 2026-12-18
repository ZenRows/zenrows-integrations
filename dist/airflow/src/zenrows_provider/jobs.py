"""What Batch and Crawl each know about their own wire format.

Everything here is pure: a dict goes in, a dataclass or a request description
comes out. No HTTP, no Airflow, no async. That is what lets one poll loop, one
trigger and one pagination generator serve both products while the parts that
genuinely differ stay written out and readable side by side.

Two traps live here and nowhere else.

``GET /jobs/{job_id}`` carries two status fields. The top-level one is the job's
lifecycle (``open``, ``closed``, ``deleted``) and never reaches ``completed``;
the run's progress is at ``latest_run.status``. ``BatchRun`` is built only from
``latest_run``, so no caller can poll the wrong one.

The create response names a batch job ``job_id``, not ``id``.

A run that fails as a whole says why in ``latest_run.failure_reason`` and
``failure_detail``. ``stats.failure_reasons`` is a different field: the rollup of
how the individual tasks failed, which is empty on a run that failed before its
tasks did.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar, Final, Protocol, runtime_checkable
from urllib.parse import quote

from zenrows_provider.exceptions import ZenrowsFatalError

__all__ = ["KINDS", "BatchKind", "BatchRun", "CrawlKind", "CrawlState", "JobRequest", "kind_for"]

# Which of the two Zenrows hosts a request goes to. Fetch, Extract and every
# Crawl call are served by api.zenrows.com; every Batch call is served by
# async.api.zenrows.com.
API: Final = "api"
BATCH: Final = "batch"


@dataclass(frozen=True)
class JobRequest:
    """One call, described but not sent, so the sync and async clients share it."""

    method: str
    base: str
    path: str
    params: Mapping[str, str] = field(default_factory=dict)


@runtime_checkable
class JobSnapshot(Protocol):
    """What the shared poll loop needs from either product's status read."""

    status: str

    @property
    def is_terminal(self) -> bool: ...

    @property
    def progress(self) -> str: ...


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


@dataclass(frozen=True)
class BatchRun:
    """The latest run of a batch job, built only from ``latest_run``."""

    job_id: str
    run_id: str
    status: str
    total: int
    completed: int
    successful: int
    failed: int
    failure_reasons: Mapping[str, int]
    credits: float | None
    # Why the run failed as a whole, which is not why its tasks did. An
    # extensible enum: insufficient_credits, subscription_inactive and
    # api_key_cap_reached today, and the spec tells clients to accept more.
    failure_reason: str | None = None
    failure_detail: str | None = None

    # An allow-list, because BatchRunStatus is an extensible enum and the spec
    # tells clients to accept values they do not know. An unknown status is
    # treated as still running, and job_timeout bounds how long that can last.
    ENDED: ClassVar[frozenset[str]] = frozenset({"completed", "stopped", "failed", "deleted"})

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> BatchRun:
        run = payload.get("latest_run") or {}
        stats = run.get("stats") or {}
        spend = stats.get("spend") or {}
        credits = spend.get("credits")
        return cls(
            job_id=str(payload.get("job_id") or run.get("job_id") or ""),
            run_id=str(run.get("run_id") or ""),
            status=str(run.get("status") or "").lower(),
            total=_int(stats.get("total")),
            completed=_int(stats.get("completed")),
            successful=_int(stats.get("successful")),
            failed=_int(stats.get("failed")),
            failure_reasons={str(k): _int(v) for k, v in (stats.get("failure_reasons") or {}).items()},
            credits=float(credits) if isinstance(credits, (int, float)) else None,
            failure_reason=str(run["failure_reason"]) if run.get("failure_reason") else None,
            failure_detail=str(run["failure_detail"]) if run.get("failure_detail") else None,
        )

    @property
    def is_terminal(self) -> bool:
        return self.status in self.ENDED

    @property
    def progress(self) -> str:
        return f"{self.status} {self.completed}/{self.total} ({self.failed} failed)"


@dataclass(frozen=True)
class CrawlState:
    """A crawl's status and coverage. It holds no results.

    ``get_crawl`` reads with ``limit=1`` and drops the row that comes with it, so
    this type cannot be mistaken for the result set. Results come only from the
    drain, which pages the same endpoint by cursor after the crawl has ended.
    """

    crawl_id: str
    status: str
    stop_reason: str | None
    error_code: str | None
    error_detail: str | None
    pages_fetched: int
    pages_failed: int
    items_found: int

    ENDED: ClassVar[frozenset[str]] = frozenset({"completed", "stopped", "failed"})

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> CrawlState:
        coverage = payload.get("coverage") or {}
        error = payload.get("error") or {}
        return cls(
            crawl_id=str(payload.get("crawl_id") or ""),
            status=str(payload.get("status") or "").lower(),
            stop_reason=str(payload["stop_reason"]) if payload.get("stop_reason") else None,
            error_code=str(error["code"]) if error.get("code") else None,
            error_detail=str(error["detail"]) if error.get("detail") else None,
            pages_fetched=_int(coverage.get("pages_fetched")),
            pages_failed=_int(coverage.get("pages_failed")),
            items_found=_int(coverage.get("items_found")),
        )

    @property
    def is_terminal(self) -> bool:
        return self.status in self.ENDED

    @property
    def progress(self) -> str:
        return (
            f"{self.status}, {self.pages_fetched} pages fetched, "
            f"{self.pages_failed} failed, {self.items_found} items"
        )


def _segment(value: str) -> str:
    return quote(value, safe="")


class BatchKind:
    """Batch: create a job, poll its latest run, then drain a second endpoint."""

    name: ClassVar[str] = "batch"
    noun: ClassVar[str] = "batch job"
    id_field: ClassVar[str] = "job_id"
    base: ClassVar[str] = BATCH

    @staticmethod
    def create_request() -> JobRequest:
        return JobRequest("POST", BATCH, "/jobs")

    @staticmethod
    def id_from_create(payload: Mapping[str, Any]) -> str:
        return str(payload["job_id"])

    @staticmethod
    def status_request(job_id: str) -> JobRequest:
        return JobRequest("GET", BATCH, f"/jobs/{_segment(job_id)}")

    @staticmethod
    def snapshot(payload: Mapping[str, Any]) -> BatchRun:
        return BatchRun.from_payload(payload)

    @staticmethod
    def results_request(job_id: str, cursor: str | None, results_filter: str | None) -> JobRequest:
        params = {k: v for k, v in (("cursor", cursor), ("status", results_filter)) if v}
        return JobRequest("GET", BATCH, f"/jobs/{_segment(job_id)}/results", params)

    @staticmethod
    def results_page(payload: Mapping[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
        return list(payload.get("results") or []), payload.get("next_cursor") or None

    @staticmethod
    def cancel_request(job_id: str) -> JobRequest:
        return JobRequest("POST", BATCH, f"/jobs/{_segment(job_id)}/cancel")


class CrawlKind:
    """Crawl: start a crawl, poll it, then drain the same endpoint by cursor.

    Polling reads one row and drops it, and the drain reads the rest. That is
    safe because a crawl's cursor is a positional offset rather than a queue
    head: two identical reads return identical rows and the same
    ``next_cursor``, so a poll cannot consume what the drain is about to read.
    """

    name: ClassVar[str] = "crawl"
    noun: ClassVar[str] = "crawl"
    id_field: ClassVar[str] = "crawl_id"
    base: ClassVar[str] = API

    # A page per drain read. The endpoint allows up to 10000; 1000 is its own
    # default and keeps one response small enough to hold in a worker.
    PAGE_SIZE: ClassVar[int] = 1000

    @staticmethod
    def create_request() -> JobRequest:
        return JobRequest("POST", API, "/crawls")

    @staticmethod
    def id_from_create(payload: Mapping[str, Any]) -> str:
        return str(payload["crawl_id"])

    @staticmethod
    def status_request(crawl_id: str) -> JobRequest:
        return JobRequest("GET", API, f"/crawls/{_segment(crawl_id)}", {"limit": "1"})

    @staticmethod
    def snapshot(payload: Mapping[str, Any]) -> CrawlState:
        return CrawlState.from_payload(payload)

    @staticmethod
    def results_request(crawl_id: str, cursor: str | None, results_filter: str | None) -> JobRequest:
        params = {"limit": str(CrawlKind.PAGE_SIZE)}
        if cursor:
            params["cursor"] = cursor
        return JobRequest("GET", API, f"/crawls/{_segment(crawl_id)}", params)

    @staticmethod
    def results_page(payload: Mapping[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
        # The drain condition is terminal *and* a null cursor. While a crawl
        # runs its cursor is never null, so draining one would never end.
        state = CrawlState.from_payload(payload)
        if not state.is_terminal:
            raise ZenrowsFatalError(
                f"Crawl {state.crawl_id} is still {state.status}; its results can only be "
                "read once it has ended."
            )
        return list(payload.get("results") or []), payload.get("next_cursor") or None

    @staticmethod
    def cancel_request(crawl_id: str) -> JobRequest:
        return JobRequest("POST", API, f"/crawls/{_segment(crawl_id)}/stop")


KINDS: Final[Mapping[str, type[BatchKind] | type[CrawlKind]]] = {
    BatchKind.name: BatchKind,
    CrawlKind.name: CrawlKind,
}


def kind_for(name: str) -> type[BatchKind] | type[CrawlKind]:
    """The product a serialized ``kind`` token names. A string is all that ever
    crosses the trigger row, so this is where it becomes behaviour again."""
    try:
        return KINDS[name]
    except KeyError:
        raise ZenrowsFatalError(f"Unknown Zenrows job kind {name!r}; expected batch or crawl.") from None
