"""The Zenrows exception tree, and the one place an HTTP failure is classified.

A DAG author catches these, so the import path is stable. Nothing here touches
the network or imports an HTTP library.

The split that matters is retry versus no retry. Airflow's task runner catches
``AirflowFailException`` and fails the task without spending its ``retries``, so
a failure the same request would hit again (a bad key, no credits, a malformed
request, an unprepared domain) must subclass it. Retrying one of those burns the
whole retry budget at one poll interval apiece and hides the real cause for as
long as it takes.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, Final

from airflow.exceptions import AirflowException

from zenrows_provider.version_compat import AirflowFailException

__all__ = [
    "IDEMPOTENCY_IN_FLIGHT_CODES",
    "ZenrowsDomainNotPreparedError",
    "ZenrowsError",
    "ZenrowsFatalError",
    "ZenrowsJobError",
    "ZenrowsJobFatalError",
    "ZenrowsWaitTimeout",
    "error_from_response",
    "is_fatal",
]


class ZenrowsError(AirflowException):
    """A Zenrows failure Airflow may retry under the task's own ``retries``."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: str | None = None,
        title: str | None = None,
        detail: str | None = None,
        request_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.title = title
        self.detail = detail
        self.request_id = request_id


class ZenrowsFatalError(ZenrowsError, AirflowFailException):
    """A failure the same request would hit again. Airflow does not retry it."""


class ZenrowsDomainNotPreparedError(ZenrowsFatalError):
    """Extract answered 403 REQS007: Zenrows has not prepared this domain yet."""


class ZenrowsJobError(ZenrowsError):
    """A Batch run or a Crawl ended in a state its operator calls a failure."""


class ZenrowsJobFatalError(ZenrowsJobError, AirflowFailException):
    """The same, for a cause a retry cannot fix: credits, subscription, a cap."""


class ZenrowsWaitTimeout(ZenrowsFatalError):
    """The job did not reach a terminal state within ``job_timeout``."""


# Codes that mean "later, not never": a concurrency or quota ceiling, and the
# server's own internal errors.
_RETRYABLE_CODES: Final[frozenset[str]] = frozenset(
    {
        "AUTH006",
        "AUTH008",
        "quota_exceeded",
        "too_many_crawls",
        "internal",
        "internal_error",
        "unavailable",
    }
)
_RETRYABLE_STATUS: Final[frozenset[int]] = frozenset({408, 425, 429})

# The two codes a create answers while the first request carrying its
# ``Idempotency-Key`` is still in flight: Crawl's 409 and Batch's 409. They are
# retryable only where the body is known to be the same body, which is inside
# ``ZenrowsHook.create_job``, because Batch spends
# ``idempotency_key_conflict`` on "this key, a different body" as well, and that
# one no retry can fix.
IDEMPOTENCY_IN_FLIGHT_CODES: Final[frozenset[str]] = frozenset(
    {"idempotency_key_conflict", "idempotency_request_in_flight"}
)


def _problem(body: bytes) -> dict[str, Any]:
    try:
        parsed = json.loads(body)
    except (ValueError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def error_from_response(
    status: int,
    body: bytes,
    headers: Mapping[str, str] | None = None,
    *,
    retryable_codes: frozenset[str] = frozenset(),
) -> ZenrowsError:
    """Build the exception for a non-2xx response. Pure: body and headers only.

    ``retryable_codes`` are codes this one call may retry that the table would
    otherwise call permanent. One code can mean both things depending on what
    was sent, and only the caller knows what it sent.

    The code is read before the status because the three Zenrows vocabularies
    (``AUTH``/``REQS``/``RESP``, the Batch snake_case codes and the Crawl ones)
    collide on status alone: 403 is a permanent permission error in one and a
    not-yet-prepared domain in another.

    Nothing here reads a header other than the request id, and nothing reads a
    URL. The key travels in a header, so no message built here can carry it.
    """
    problem = _problem(body)
    code = problem.get("code") or problem.get("error_code")
    code = str(code) if code else None
    title = problem.get("title")
    detail = problem.get("detail") or problem.get("message")
    request_id = (headers or {}).get("X-Request-Id") or (headers or {}).get("x-request-id")

    said = detail or title or (body[:200].decode("utf-8", "replace") if body else "")
    message = f"Zenrows {status}{f' {code}' if code else ''}: {said}".rstrip(": ")
    if request_id:
        message = f"{message} (request {request_id})"

    kwargs: dict[str, Any] = {
        "status": status,
        "code": code,
        "title": str(title) if title else None,
        "detail": str(detail) if detail else None,
        "request_id": request_id,
    }
    return _class_for(status, code, retryable_codes)(message, **kwargs)


def _class_for(status: int, code: str | None, retryable_codes: frozenset[str]) -> type[ZenrowsError]:
    if code == "REQS007":
        return ZenrowsDomainNotPreparedError
    if code:
        if code in retryable_codes or code in _RETRYABLE_CODES:
            return ZenrowsError
        # Zenrows reached the target and could not return the page: a different
        # proxy or a later attempt genuinely can succeed.
        if code.startswith("RESP"):
            return ZenrowsError
        if code.startswith(("AUTH", "REQS")):
            return ZenrowsFatalError
    if status in _RETRYABLE_STATUS or status >= 500:
        return ZenrowsError
    if 400 <= status < 500:
        return ZenrowsFatalError
    return ZenrowsError


def is_fatal(error: BaseException) -> bool:
    """Whether Airflow will fail the task on this without spending its retries.

    The trigger uses it too: an error that crosses a deferral carries this answer
    in its event payload, so ``execute_complete`` raises the class that keeps the
    classification rather than re-reading the job to rediscover it.
    """
    return isinstance(error, AirflowFailException)
