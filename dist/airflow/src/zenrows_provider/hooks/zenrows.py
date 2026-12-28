"""The one thing in this package that talks to Zenrows.

Everything that knows about HTTP lives here: the two base URLs the spec gives,
header auth, the retry policy, cursor pagination and the poll-to-terminal loop.
Everything that names a product's own status field or result row lives in
``jobs.py`` or in that product's operator. A reviewer can tell the two apart
with one question: if a line mentions httpx, a cursor, a status code or a
delay, it belongs here, and a second copy of it is a bug.

The job methods take the product as a string, never a class, because that string
is also what the trigger serializes.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import random
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from urllib.parse import quote, urlsplit
from dataclasses import dataclass
from typing import Any, TypeVar

import httpx
from airflow.sdk import BaseHook

from zenrows_provider import __version__
from zenrows_provider.exceptions import (
    IDEMPOTENCY_IN_FLIGHT_CODES,
    ZenrowsError,
    ZenrowsFatalError,
    ZenrowsJobFatalError,
    ZenrowsWaitTimeout,
    error_from_response,
    is_fatal,
)
from zenrows_provider.jobs import BATCH, JobRequest, JobSnapshot, kind_for
from zenrows_provider.version_compat import AirflowTaskTimeout

__all__ = ["PageResponse", "RETRY_ATTEMPTS", "ZenrowsHook", "poll_delays", "slowest_call"]


def _server_parts(server: str) -> tuple[str, str]:
    """A server URL from the API spec, split the way a connection holds it.

    The connection form asks for a host and nothing else, so the version prefix
    travels separately and ``_url`` puts the two back together. Splitting here
    rather than writing "/v1" out means a version bump in the spec reaches this
    package through the render.
    """
    split = urlsplit(server)
    return f"{split.scheme}://{split.netloc}", split.path.rstrip("/")


# Fetch, Extract and every Crawl call go to one host; every Batch call goes to
# the other. Both come from the spec.
DEFAULT_API_URL, API_PREFIX = _server_parts("https://api.zenrows.com/v1")
DEFAULT_BATCH_URL, BATCH_PREFIX = _server_parts("https://async.api.zenrows.com/v1")
# The wait every Zenrows client gives one request, which shared/vars.yaml holds
# in milliseconds and httpx takes in seconds.
DEFAULT_TIMEOUT = 180000 / 1000
# The id the gateway counts this host's traffic under. It must match the folder
# name of this host in the integrations repository.
CLIENT_ID = "airflow"

# How many times one call is attempted before the error is the caller's. Public
# because a deferral's timeout has to clear the longest a call can take.
RETRY_ATTEMPTS = 4
# The ceiling _delay() puts on a Retry-After, and so on one wait between
# attempts.
MAX_RETRY_WAIT = 60.0
# How long an outage is waited out where giving up could buy a job twice: a
# create that may already have started one, and the reads of a job that ended.
# The wait for a running job has job_timeout for this instead.
OUTAGE_PATIENCE = 600.0
_T = TypeVar("_T")
_TEXT_TYPES = ("text/", "application/json", "application/xml", "application/javascript")


@dataclass(frozen=True)
class _Settings:
    api_key: str
    api_url: str
    batch_url: str
    timeout: float


@dataclass(frozen=True)
class PageResponse:
    """One Fetch or Extract response, or one stored page body."""

    content: bytes
    content_type: str
    status_code: int
    request_id: str | None
    credits: float | None
    # The target's own status, which the API sends only when it differs from the
    # one it answered with: allowed_status_codes=404 is a 200 with a 404 here.
    target_status_code: int | None = None

    @property
    def is_text(self) -> bool:
        return self.content_type.lower().startswith(_TEXT_TYPES)

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", "replace")

    def json(self) -> Any:
        try:
            return json.loads(self.content)
        except ValueError as err:
            raise ZenrowsFatalError(
                f"Zenrows returned {self.content_type or 'no content type'} where JSON was "
                f"expected: {err}"
            ) from None

    def to_xcom(self) -> dict[str, Any]:
        """A JSON-safe dict. XCom goes to the metadata database, which stores JSON,
        so a PDF or a screenshot travels base64-encoded rather than failing."""
        text = self.is_text
        return {
            "content": self.text if text else base64.b64encode(self.content).decode("ascii"),
            "content_encoding": "utf-8" if text else "base64",
            "content_type": self.content_type,
            "status_code": self.status_code,
            "target_status_code": self.target_status_code,
            "request_id": self.request_id,
            "credits": self.credits,
        }


def poll_delays(cap: float) -> Iterator[float]:
    """2.0, 3.0, 4.5, … then ``cap`` forever.

    A three-URL batch finishes in seconds, and waiting a full poll interval for
    it would make the common case feel broken.
    """
    delay = min(2.0, cap)
    while True:
        yield delay
        delay = min(delay * 1.5, cap)


def slowest_call(timeout: float) -> float:
    """The longest one call through this hook can take, in seconds.

    Every attempt may spend the whole request timeout, and every wait between
    two of them may be the Retry-After ceiling. Nothing here is a guess about
    the API: it is this module's own retry policy, read back.
    """
    return RETRY_ATTEMPTS * timeout + (RETRY_ATTEMPTS - 1) * MAX_RETRY_WAIT


def _headers(settings: _Settings) -> dict[str, str]:
    return {
        # Never the apikey query parameter. Airflow stores a failed task's
        # traceback in its log, and anyone with UI access can read it.
        "X-API-Key": settings.api_key,
        "X-ZenRows-Client": CLIENT_ID,
        "User-Agent": f"airflow-provider-zenrows/{__version__}",
        "Accept": "application/json",
    }


def _query(params: Mapping[str, Any] | None) -> dict[str, str]:
    """Fetch parameters as the API takes them. A parameter left as ``None`` is not
    sent at all, so the server's own defaults stay the server's: sending
    ``js_render=false`` next to ``mode=auto`` is a 400, and a client-side default
    of ``False`` would make Adaptive Stealth Mode unusable."""
    out: dict[str, str] = {}
    for name, value in (params or {}).items():
        if value is None:
            continue
        if isinstance(value, bool):
            out[name] = "true" if value else "false"
        elif isinstance(value, (dict, list)):
            out[name] = json.dumps(value, separators=(",", ":"))
        else:
            out[name] = str(value)
    return out


def _retry_after(response: httpx.Response | None) -> float | None:
    if response is None:
        return None
    try:
        return float(response.headers.get("Retry-After", ""))
    except ValueError:
        return None


def _delay(attempt: int, response: httpx.Response | None) -> float:
    after = _retry_after(response)
    if after is not None:
        return min(after, MAX_RETRY_WAIT)
    return min(2.0**attempt, 30.0) + random.uniform(0.0, 1.0)


def _transport_error(request: JobRequest | str, err: Exception) -> ZenrowsError:
    where = request if isinstance(request, str) else f"{request.method} {request.path}"
    return ZenrowsError(f"Zenrows {where} failed: {type(err).__name__}: {err}")


def _json(response: httpx.Response) -> Any:
    """A job endpoint's body. One that is not JSON came from something in between,
    such as a proxy's error page, so a later read can get past it."""
    try:
        return response.json()
    except ValueError as err:
        raise ZenrowsError(f"Zenrows answered {response.status_code} with a body that is not JSON: {err}") from None


def _is_outage(error: ZenrowsError) -> bool:
    """No answer, or the server's own failure, rather than a refusal."""
    return not is_fatal(error) and (error.status is None or error.status >= 500)


def _page_response(response: httpx.Response) -> PageResponse:
    credits = response.headers.get("X-Request-Credits")
    try:
        parsed = float(credits) if credits is not None else None
    except ValueError:
        parsed = None
    target_status = response.headers.get("Zr-Status-Code", "")
    return PageResponse(
        content=response.content,
        content_type=response.headers.get("Content-Type", ""),
        status_code=response.status_code,
        request_id=response.headers.get("X-Request-Id"),
        credits=parsed,
        target_status_code=int(target_status) if target_status.isdecimal() else None,
    )


class ZenrowsHook(BaseHook):
    """Talks to the Zenrows API. Builds its clients per operation, caches none.

    The connection holds the API key in its password, the API base URL in its
    host and the Batch base URL in its ``batch_host`` extra, because Batch is
    served by a different host from Fetch, Extract and Crawl.
    """

    conn_name_attr = "zenrows_conn_id"
    default_conn_name = "zenrows_default"
    conn_type = "zenrows"
    hook_name = "Zenrows"

    def __init__(self, zenrows_conn_id: str = default_conn_name) -> None:
        super().__init__()
        self.zenrows_conn_id = zenrows_conn_id

    # --- connection ----------------------------------------------------

    def get_conn(self) -> _Settings:
        try:
            conn = self.get_connection(self.zenrows_conn_id)
        except Exception as err:
            raise self._lookup_error(err) from err
        return _parse_settings(conn)

    async def aget_conn(self) -> _Settings:
        try:
            try:
                # The documented path: calling the sync get_connection from the
                # event loop thread can deadlock against the supervisor when
                # another coroutine is already talking to it.
                conn = await self.aget_connection(self.zenrows_conn_id)
            except ImportError:
                # Airflow 3.1's async lookup reads the connection only through the
                # task supervisor, which a triggerer process does not have, so it
                # raises on the import of SUPERVISOR_COMMS. A worker thread keeps
                # the event loop free, which is the part that actually matters.
                conn = await asyncio.to_thread(self.get_connection, self.zenrows_conn_id)
        except Exception as err:
            raise self._lookup_error(err) from err
        return _parse_settings(conn)

    def _lookup_error(self, err: Exception) -> ZenrowsError:
        """Not fatal, even for "not defined": Airflow 3.4 says that too when its own
        API server or a secrets backend did not answer."""
        return ZenrowsError(f"Could not read connection {self.zenrows_conn_id}: {type(err).__name__}: {err}")

    def test_connection(self) -> tuple[bool, str]:
        """Read the prepared Extract domains, which is free and answers 401 on a
        bad key, so testing a connection never spends a credit."""
        settings = self.get_conn()
        try:
            with self._client(settings) as client:
                self._send(client, settings, JobRequest("GET", "api", "/extract/domains"), retry=False)
        except ZenrowsError as err:
            return False, str(err)
        return True, "Connected to Zenrows."

    # --- page requests --------------------------------------------------

    def fetch(self, url: str, params: Mapping[str, Any] | None = None) -> PageResponse:
        """One Fetch or Extract request. They are one API operation; the
        parameters decide which.

        It is never retried here. A Fetch that timed out on our side may have
        succeeded and been billed on theirs, so that budget belongs to the task's
        own ``retries``, where the DAG author can see and set it.
        """
        settings = self.get_conn()
        request = JobRequest("GET", "api", "/", _query({**(params or {}), "url": url}))
        with self._client(settings) as client:
            return _page_response(self._send(client, settings, request, retry=False))

    def get_batch_task_content(self, job_id: str, task_id: str) -> PageResponse:
        """The scraped body of one task of a batch job's latest run."""
        return self._content(JobRequest("GET", BATCH, f"/jobs/{job_id}/tasks/{task_id}/content"))

    def get_crawl_content(self, crawl_id: str, content_id: str) -> PageResponse:
        """One kept page of a crawl started with ``output_format``.

        A result row carries ``content_url`` as a path, not a bare id, so this
        takes either. Without that, every DAG that reads a crawled page would
        start by splitting a URL the operator just handed it.
        """
        return self._content(
            JobRequest(
                "GET", "api", f"/crawls/{quote(crawl_id, safe='')}/contents/{quote(_content_id(content_id), safe='')}"
            )
        )

    def _content(self, request: JobRequest) -> PageResponse:
        settings = self.get_conn()
        with self._client(settings) as client:
            return _page_response(self._send(client, settings, request, retry=True))

    # --- jobs -----------------------------------------------------------

    def create_job(
        self, kind: str, body: Mapping[str, Any], *, idempotency_key: str | None = None
    ) -> str:
        """Create a Batch job or start a Crawl. Returns its id. This one is billed.

        Retrying it is safe only because of the idempotency key: the same key with
        the same body returns the original job for 24 hours rather than starting
        and billing a second one. This is also the only place that may retry a
        conflict on that key, because it is the only place that knows the body
        has not changed.

        A create that never got a clear answer may have started the job, and
        Airflow's retry would send a new key and buy a second one. So an outage
        is waited out under this key, and what is still unclear after that fails
        for good.
        """
        product = kind_for(kind)
        settings = self.get_conn()
        request = product.create_request()
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        seen: list[ZenrowsError] = []

        def worth_waiting(err: ZenrowsError) -> bool:
            # Batch gives "still in flight" and "this key, another body" one
            # code. After an attempt that got no answer it is the first.
            return (
                _is_outage(err)
                or err.code == "idempotency_request_in_flight"
                or (err.code == "idempotency_key_conflict" and any(map(_is_outage, seen)))
            )

        with self._client(settings) as client:

            def create() -> str:
                response = self._send(
                    client,
                    settings,
                    request,
                    retry=True,
                    json_body=body,
                    headers=headers,
                    retryable_codes=IDEMPOTENCY_IN_FLIGHT_CODES,
                    seen=seen,
                )
                return product.id_from_create(_json(response))

            try:
                return self._outlast(create, worth_waiting)
            except AirflowTaskTimeout as err:
                raise ZenrowsFatalError(
                    f"execution_timeout ended the task before Zenrows confirmed this {product.noun}. "
                    "It is not retried, because a retry could start and bill another one; check "
                    "your Zenrows dashboard before you clear the task."
                ) from err
            except ZenrowsError as err:
                if not _is_outage(err) and err.code not in IDEMPOTENCY_IN_FLIGHT_CODES:
                    raise
                raise ZenrowsFatalError(
                    f"Zenrows may have started this {product.noun} without confirming it: {err}. "
                    "It is not retried, because a retry would start and bill another one; check "
                    "your Zenrows dashboard before you clear the task.",
                    status=err.status,
                    code=err.code,
                    request_id=err.request_id,
                ) from err

    def get_job(self, kind: str, job_id: str, *, ended: bool = False) -> JobSnapshot:
        """One status read. ``ended`` is what it means on ``iter_results``."""
        settings = self._read_ended(kind, job_id, self.get_conn) if ended else self.get_conn()
        with self._client(settings) as client:

            def read() -> JobSnapshot:
                return self._snapshot(client, settings, kind, job_id)

            return self._read_ended(kind, job_id, read) if ended else read()

    async def aget_job(self, kind: str, job_id: str) -> JobSnapshot:
        settings = await self.aget_conn()
        async with self._aclient(settings) as client:
            return await self._asnapshot(client, settings, kind, job_id)

    def wait_for_job(
        self, kind: str, job_id: str, *, poll_interval: float, deadline: float
    ) -> JobSnapshot:
        """Poll until terminal, holding the worker. ``deadline`` is epoch seconds.

        A read that fails for a reason that can pass counts as "still running",
        so an outage shorter than the deadline costs a wait and not the job.
        """
        delays = poll_delays(poll_interval)
        while True:
            try:
                settings = self.get_conn()
                break
            except ZenrowsError as err:
                self._tolerate(err, kind, job_id)
            time.sleep(self._after_poll(None, kind, job_id, deadline, next(delays)))
        with self._client(settings) as client:
            while True:
                snapshot: JobSnapshot | None = None
                try:
                    snapshot = self._snapshot(client, settings, kind, job_id)
                except ZenrowsError as err:
                    self._tolerate(err, kind, job_id)
                wait = self._after_poll(snapshot, kind, job_id, deadline, next(delays))
                if wait is None:
                    return snapshot
                time.sleep(wait)

    async def await_job(
        self, kind: str, job_id: str, *, poll_interval: float, deadline: float
    ) -> JobSnapshot:
        """The same wait on the triggerer's event loop.

        Every trigger on a host shares one loop, so this must never block it: a
        blocking call here stalls every other deferred task on the machine and,
        past thirty seconds, gets the triggerer's whole workload reassigned.
        """
        delays = poll_delays(poll_interval)
        while True:
            try:
                settings = await self.aget_conn()
                break
            except ZenrowsError as err:
                self._tolerate(err, kind, job_id)
            await asyncio.sleep(self._after_poll(None, kind, job_id, deadline, next(delays)))
        async with self._aclient(settings) as client:
            while True:
                snapshot: JobSnapshot | None = None
                try:
                    snapshot = await self._asnapshot(client, settings, kind, job_id)
                except ZenrowsError as err:
                    self._tolerate(err, kind, job_id)
                wait = self._after_poll(snapshot, kind, job_id, deadline, next(delays))
                if wait is None:
                    return snapshot
                await asyncio.sleep(wait)

    def iter_results(
        self, kind: str, job_id: str, *, results_filter: str | None = None, ended: bool = False
    ) -> Iterator[dict[str, Any]]:
        """Every result row, following the cursor to the end.

        One read of either product's results endpoint is a page, not the result
        set. This is the only place that knows that.

        The operators pass ``ended``: the job is over and paid for, and a retry
        of their task would buy it again. So an outage is waited out, and a read
        that still fails is final. A task that only reads needs neither, because
        its own retry costs nothing.
        """
        product = kind_for(kind)
        settings = self._read_ended(kind, job_id, self.get_conn) if ended else self.get_conn()
        cursor: str | None = None
        with self._client(settings) as client:
            while True:
                request = product.results_request(job_id, cursor, results_filter)

                def read(request: JobRequest = request) -> tuple[list[dict[str, Any]], str | None]:
                    return product.results_page(_json(self._send(client, settings, request, retry=True)))

                rows, next_cursor = self._read_ended(kind, job_id, read) if ended else read()
                yield from rows
                if not next_cursor:
                    return
                if next_cursor == cursor:
                    raise ZenrowsFatalError(
                        f"Zenrows returned the same results cursor twice for {job_id}; "
                        "stopping rather than paging forever."
                    )
                cursor = next_cursor

    def cancel_job(self, kind: str, job_id: str) -> None:
        """Stop the job server-side. Cancelling one that already ended is a no-op.

        It never raises a ``ZenrowsError``: callers cancel on their way to raising
        the error that decides whether Airflow retries, and this must not replace it.
        """
        product = kind_for(kind)
        try:
            settings = self.get_conn()
            with self._client(settings) as client:
                self._send(client, settings, product.cancel_request(job_id), retry=True)
        except ZenrowsError as err:
            self.log.warning("Could not cancel %s %s: %s", product.noun, job_id, err)

    async def acancel_job(self, kind: str, job_id: str) -> None:
        product = kind_for(kind)
        try:
            settings = await self.aget_conn()
            async with self._aclient(settings) as client:
                await self._asend(client, settings, product.cancel_request(job_id), retry=True)
        except ZenrowsError as err:
            self.log.warning("Could not cancel %s %s: %s", product.noun, job_id, err)

    @contextmanager
    def paid_job(self, kind: str, job_id: str, *, cancel: bool) -> Iterator[None]:
        """Everything an operator does between buying a job and its end.

        A failure in here is final, Airflow's own included, such as an XCom that
        could not be saved: Airflow's retry would send a new key and buy a second
        job. The one already bought is cancelled if ``cancel`` allows it.

        ``execution_timeout`` is named because it is not an ``Exception``. Neither
        is a deferral, which passes through.
        """
        try:
            yield
        except (Exception, AirflowTaskTimeout) as err:
            if cancel:
                self.cancel_job(kind, job_id)
            if is_fatal(err):
                raise
            raise ZenrowsJobFatalError(
                f"The task stopped waiting for Zenrows {kind_for(kind).noun} {job_id}: "
                f"{type(err).__name__}: {err}. It is not retried, because a retry would start and "
                "bill another one."
            ) from err

    def defer_margin(self, poll_interval: float) -> float:
        """How much longer than its own deadline a deferral has to live, in
        seconds.

        The trigger polls to the deadline and then answers, and two things can
        delay that answer: the sleep it is in, which is at most one poll
        interval, and the read it makes when it wakes, which the retry policy
        above bounds. Whichever timeout fires first decides who cancels the job.
        Airflow's own fails the task with no ``execute_complete``, so nothing
        cancels and the job keeps running and being billed; the trigger's own
        resumes the task, which cancels. So the margin takes whichever of the two
        is longer, and a sixty-second guess would not have covered the read.
        """
        return max(2 * poll_interval, slowest_call(self.get_conn().timeout))

    @staticmethod
    def idempotency_key(context: Mapping[str, Any], body: Mapping[str, Any]) -> str:
        """A key over who is asking, what they are asking for, and which try.

        The try number is in it because the API replays the job this key already
        created for 24 hours. Without it a retry after a failed job would re-read
        that same failed job, so the retry and fatal split in ``exceptions.py``
        would never reach the API, and clearing a green task to re-scrape would
        quietly return the old results.

        Every HTTP attempt inside one try still shares the key, so a create whose
        response was lost gets that job back on the hook's own retry rather than
        a second billed one. A worker that dies after submitting comes back as a
        new try, and so starts a new job. Pass the operators an
        ``idempotency_key`` of your own to widen or narrow this.
        """
        ti = context.get("ti") or context.get("task_instance")
        identity = [
            str(getattr(ti, name, "") or "")
            for name in ("dag_id", "task_id", "run_id", "map_index", "try_number")
        ]
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256("|".join([*identity, canonical]).encode("utf-8")).hexdigest()

    # --- the parts both branches share -----------------------------------

    def _outlast(self, call: Callable[[], _T], worth_waiting: Callable[[ZenrowsError], bool]) -> _T:
        """Repeat ``call`` through the failures ``worth_waiting`` accepts, for up to
        ``OUTAGE_PATIENCE``. Each call has already spent the transport's retries."""
        deadline = time.time() + OUTAGE_PATIENCE
        for delay in poll_delays(30.0):
            try:
                return call()
            except ZenrowsError as err:
                remaining = deadline - time.time()
                if remaining <= 0 or not worth_waiting(err):
                    raise
                self.log.warning("Zenrows is not answering, trying again: %s", err)
            time.sleep(min(delay, remaining))
        raise AssertionError("poll_delays never ends")

    def _read_ended(self, kind: str, job_id: str, read: Callable[[], _T]) -> _T:
        try:
            return self._outlast(read, lambda err: not is_fatal(err))
        except (ZenrowsError, AirflowTaskTimeout) as err:
            why = err if isinstance(err, ZenrowsError) else ZenrowsError("execution_timeout ended the task")
            raise ZenrowsJobFatalError(
                f"Zenrows {kind_for(kind).noun} {job_id} ended, but reading it failed: {why}. It is "
                "not retried, because a retry would start and bill another one; its results can "
                "still be read with ZenrowsHook.iter_results.",
                status=why.status,
                code=why.code,
                request_id=why.request_id,
            ) from err

    def _tolerate(self, err: ZenrowsError, kind: str, job_id: str) -> None:
        if is_fatal(err):
            raise err
        self.log.warning("Could not read Zenrows %s %s, polling on: %s", kind_for(kind).noun, job_id, err)

    def _after_poll(
        self, snapshot: JobSnapshot | None, kind: str, job_id: str, deadline: float, delay: float
    ) -> float | None:
        """How long to wait before the next poll, or ``None`` once terminal. A
        ``snapshot`` of ``None`` is a poll that could not be read.

        One copy of the decision, so the worker's loop and the triggerer's loop
        cannot drift apart on what terminal means or when to give up.
        """
        if snapshot is not None:
            self.log.info("Zenrows %s %s: %s", kind_for(kind).noun, job_id, snapshot.progress)
            if snapshot.is_terminal:
                return None
        remaining = deadline - time.time()
        if remaining <= 0:
            state = f"still {snapshot.status}" if snapshot is not None else "not readable"
            raise ZenrowsWaitTimeout(
                f"Zenrows {kind_for(kind).noun} {job_id} was {state} at the job_timeout."
            )
        return min(delay, remaining)

    def _snapshot(self, client: httpx.Client, settings: _Settings, kind: str, job_id: str) -> JobSnapshot:
        product = kind_for(kind)
        response = self._send(client, settings, product.status_request(job_id), retry=True)
        return product.snapshot(_json(response))

    async def _asnapshot(
        self, client: httpx.AsyncClient, settings: _Settings, kind: str, job_id: str
    ) -> JobSnapshot:
        product = kind_for(kind)
        response = await self._asend(client, settings, product.status_request(job_id), retry=True)
        return product.snapshot(_json(response))

    # --- transport --------------------------------------------------------

    # follow_redirects stays off on both. httpx strips only Authorization on a
    # cross-host redirect, so a followed one would hand X-API-Key to whatever the
    # Location names. The API does not redirect, so this costs nothing.
    def _client(self, settings: _Settings) -> httpx.Client:
        return httpx.Client(timeout=settings.timeout, headers=_headers(settings), follow_redirects=False)

    def _aclient(self, settings: _Settings) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=settings.timeout, headers=_headers(settings), follow_redirects=False
        )

    def _send(
        self,
        client: httpx.Client,
        settings: _Settings,
        request: JobRequest,
        *,
        retry: bool,
        json_body: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        retryable_codes: frozenset[str] = frozenset(),
        seen: list[ZenrowsError] | None = None,
    ) -> httpx.Response:
        """``seen`` collects every attempt's error, the retried ones included."""
        url = _url(settings, request)
        for attempt in range(RETRY_ATTEMPTS):
            response: httpx.Response | None = None
            try:
                response = client.request(
                    request.method, url, params=dict(request.params), json=json_body, headers=headers
                )
            except httpx.HTTPError as err:
                error: ZenrowsError = _transport_error(request, err)
            else:
                if response.is_success:
                    return response
                error = error_from_response(
                    response.status_code,
                    response.content,
                    response.headers,
                    retryable_codes=retryable_codes,
                )
            if seen is not None:
                seen.append(error)
            if not retry or is_fatal(error) or attempt == RETRY_ATTEMPTS - 1:
                raise error
            self.log.warning("Retrying Zenrows %s %s: %s", request.method, request.path, error)
            time.sleep(_delay(attempt, response))
        raise error

    async def _asend(
        self,
        client: httpx.AsyncClient,
        settings: _Settings,
        request: JobRequest,
        *,
        retry: bool,
        json_body: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        retryable_codes: frozenset[str] = frozenset(),
    ) -> httpx.Response:
        url = _url(settings, request)
        for attempt in range(RETRY_ATTEMPTS):
            response: httpx.Response | None = None
            try:
                response = await client.request(
                    request.method, url, params=dict(request.params), json=json_body, headers=headers
                )
            except httpx.HTTPError as err:
                error: ZenrowsError = _transport_error(request, err)
            else:
                if response.is_success:
                    return response
                error = error_from_response(
                    response.status_code,
                    response.content,
                    response.headers,
                    retryable_codes=retryable_codes,
                )
            if not retry or is_fatal(error) or attempt == RETRY_ATTEMPTS - 1:
                raise error
            self.log.warning("Retrying Zenrows %s %s: %s", request.method, request.path, error)
            await asyncio.sleep(_delay(attempt, response))
        raise error


def _url(settings: _Settings, request: JobRequest) -> str:
    if request.base == BATCH:
        return f"{settings.batch_url}{BATCH_PREFIX}{request.path}"
    return f"{settings.api_url}{API_PREFIX}{request.path}"


def _base_url(value: Any, default: str, prefix: str) -> str:
    """A host as people paste it: with or without the scheme, and with the version
    prefix that ``_url`` adds itself."""
    url = str(value or "").strip()
    if not url:
        return default
    if "://" not in url:
        url = f"https://{url}"
    return url.rstrip("/").removesuffix(prefix).rstrip("/")


def _parse_settings(conn: Any) -> _Settings:
    extra = conn.extra_dejson or {}
    if not conn.password:
        raise ZenrowsFatalError(
            f"Connection {conn.conn_id} has no Zenrows API key; put it in the Password field."
        )
    return _Settings(
        api_key=conn.password,
        api_url=_base_url(conn.host, DEFAULT_API_URL, API_PREFIX),
        batch_url=_base_url(extra.get("batch_host"), DEFAULT_BATCH_URL, BATCH_PREFIX),
        # Airflow stringifies extra values whichever way the connection was
        # created, so {"timeout": 180} reads back as "180".
        timeout=float(extra.get("timeout") or DEFAULT_TIMEOUT),
    )


def _content_id(value: str) -> str:
    """The id out of a crawl result's ``content_url``, or the id if that is what
    was passed. The row gives ``/v1/crawls/<crawl id>/contents/<content id>``."""
    return value.rstrip("/").rsplit("/", 1)[-1]
