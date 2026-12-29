"""One suite over both job products.

Batch and Crawl are written out separately on purpose: their status
vocabularies, verdicts and result rows genuinely differ. What they must not
differ on is the lifecycle, and that is what this file pins. Every assertion
here runs twice, once per product.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
import respx
try:
    from airflow.sdk.exceptions import TaskDeferred
except ImportError:  # Airflow 3.1
    from airflow.exceptions import TaskDeferred

from conftest import API_KEY, CONN_TIMEOUT, FakeTaskInstance
from zenrows_provider.exceptions import ZenrowsError, ZenrowsFatalError, ZenrowsJobFatalError
from zenrows_provider.hooks.zenrows import RETRY_ATTEMPTS, ZenrowsHook
from zenrows_provider.operators.batch import ZenrowsBatchOperator
from zenrows_provider.operators.crawl import ZenrowsCrawlOperator
from zenrows_provider.triggers.zenrows import CLASSPATH, ZenrowsJobTrigger
from zenrows_provider.version_compat import AirflowFailException, AirflowTaskTimeout

BATCH_ID = "01M9ZTD3XF88J591KZ8Q4AF24R"
CRAWL_ID = "c_01M9ZTE04M4HRC5FDW2RTJMH0V"


@dataclass(frozen=True)
class Product:
    kind: str
    operator: type
    kwargs: dict[str, Any]
    job_id: str
    host: str
    create_path: str
    status_path: str
    results_path: str
    cancel_path: str
    running: dict[str, Any]
    terminal: dict[str, Any]
    unknown: dict[str, Any]
    results: dict[str, Any]
    xcom_key: str
    # Crawl polls one endpoint for status and pages the same one for results, so
    # the two reads are told apart by the page size they ask for.
    status_params: dict[str, str] = field(default_factory=dict)
    results_params: dict[str, str] = field(default_factory=dict)


BATCH = Product(
    kind="batch",
    operator=ZenrowsBatchOperator,
    kwargs={"urls": ["https://example.com/"]},
    job_id=BATCH_ID,
    host="async.api.zenrows.com",
    create_path="/v1/jobs",
    status_path=f"/v1/jobs/{BATCH_ID}",
    results_path=f"/v1/jobs/{BATCH_ID}/results",
    cancel_path=f"/v1/jobs/{BATCH_ID}/cancel",
    running={"job_id": BATCH_ID, "status": "closed", "latest_run": {"run_id": "r", "status": "running", "stats": {"total": 1}}},
    terminal={
        "job_id": BATCH_ID,
        "status": "closed",
        "latest_run": {"run_id": "r", "status": "completed", "stats": {"total": 1, "completed": 1, "successful": 1, "failed": 0}},
    },
    # An extensible enum: a status this client has never seen is still running.
    unknown={"job_id": BATCH_ID, "status": "closed", "latest_run": {"run_id": "r", "status": "draining", "stats": {"total": 1}}},
    results={"results": [{"task_id": "t1", "url": "https://example.com/", "status": "successful"}]},
    xcom_key="job_id",
)

CRAWL = Product(
    kind="crawl",
    operator=ZenrowsCrawlOperator,
    kwargs={"url": "https://books.toscrape.com/", "max_pages": 3},
    job_id=CRAWL_ID,
    host="api.zenrows.com",
    create_path="/v1/crawls",
    status_path=f"/v1/crawls/{CRAWL_ID}",
    results_path=f"/v1/crawls/{CRAWL_ID}",
    cancel_path=f"/v1/crawls/{CRAWL_ID}/stop",
    running={"crawl_id": CRAWL_ID, "status": "running", "coverage": {"pages_fetched": 1}},
    terminal={"crawl_id": CRAWL_ID, "status": "completed", "coverage": {"pages_fetched": 3, "items_found": 1}},
    unknown={"crawl_id": CRAWL_ID, "status": "paused", "coverage": {"pages_fetched": 1}},
    results={
        "crawl_id": CRAWL_ID,
        "status": "completed",
        "coverage": {"pages_fetched": 3, "items_found": 1},
        "results": [{"url": "https://books.toscrape.com/index.html"}],
    },
    xcom_key="crawl_id",
    status_params={"limit": "1"},
    results_params={"limit": "1000"},
)

PRODUCTS = [BATCH, CRAWL]
IDS = [p.kind for p in PRODUCTS]


def build(product: Product, conn_id: str, **extra: Any):
    return product.operator(
        task_id=f"{product.kind}_task", zenrows_conn_id=conn_id, poll_interval=0.01, **product.kwargs, **extra
    )


def mock_api(product: Product, *, status: dict[str, Any] | None = None) -> respx.Router:
    """The product's four endpoints, each route named so a test can ask whether it
    was called. Crawl's status read and its result drain are the same path, told
    apart by the page size, exactly as they are against the real API."""
    router = respx.mock(assert_all_called=False)
    router.post(host=product.host, path=product.create_path, name="create").mock(
        return_value=httpx.Response(201, json={product.xcom_key: product.job_id})
    )
    router.get(
        host=product.host, path=product.status_path, params__contains=product.status_params, name="status"
    ).mock(return_value=httpx.Response(200, json=status or product.terminal))
    router.get(
        host=product.host, path=product.results_path, params__contains=product.results_params, name="results"
    ).mock(return_value=httpx.Response(200, json=product.results))
    router.post(host=product.host, path=product.cancel_path, name="cancel").mock(
        return_value=httpx.Response(200, json={})
    )
    return router


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
def test_deferring_always_carries_a_real_timeout(product: Product, context, zenrows_conn):
    """A deferral with no timeout is never reaped: the scheduler's predicate is
    ``trigger_timeout < utcnow()`` and NULL never satisfies it."""
    operator = build(product, zenrows_conn, deferrable=True)
    with mock_api(product):
        with pytest.raises(TaskDeferred) as deferred:
            operator.execute(context)
    assert deferred.value.timeout is not None
    assert deferred.value.method_name == "execute_complete"


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
def test_the_deferral_outlives_the_deadline_it_gave_the_trigger(
    product: Product, context, zenrows_conn
):
    """Whichever timeout fires first decides who cancels the job. Airflow's own
    fails the task straight out, with no ``execute_complete`` and so no cancel,
    and the job goes on running and being billed; the trigger's gives up, says
    so, and the resume path cancels. So the deferral has to outlive the
    trigger's deadline by more than the trigger can take to answer it: the sleep
    it is in, and the read it makes on waking, which the hook retries up to
    RETRY_ATTEMPTS times at the connection's request timeout apiece."""
    operator = build(product, zenrows_conn, deferrable=True)
    with mock_api(product):
        with pytest.raises(TaskDeferred) as deferred:
            operator.execute(context)
    margin = deferred.value.timeout - operator.job_timeout
    assert margin.total_seconds() >= RETRY_ATTEMPTS * CONN_TIMEOUT
    assert margin.total_seconds() >= 2 * operator.poll_interval


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
def test_the_trigger_knows_which_job_it_is_waiting_for(product: Product, context, zenrows_conn):
    operator = build(product, zenrows_conn, deferrable=True)
    with mock_api(product):
        with pytest.raises(TaskDeferred) as deferred:
            operator.execute(context)
    trigger = deferred.value.trigger
    assert isinstance(trigger, ZenrowsJobTrigger)
    classpath, kwargs = trigger.serialize()
    assert classpath == CLASSPATH
    assert kwargs["job_kind"] == product.kind
    assert kwargs["job_id"] == product.job_id


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
def test_the_trigger_row_holds_primitives_and_no_credential(product: Product, context, zenrows_conn):
    operator = build(product, zenrows_conn, deferrable=True)
    with mock_api(product):
        with pytest.raises(TaskDeferred) as deferred:
            operator.execute(context)
    _, kwargs = deferred.value.trigger.serialize()
    assert all(isinstance(v, (str, int, float, bool)) for v in kwargs.values()), kwargs
    assert API_KEY not in json.dumps(kwargs)
    assert kwargs["zenrows_conn_id"] == zenrows_conn


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
def test_the_job_id_reaches_xcom_before_any_waiting(product: Product, context, zenrows_conn):
    """A task that times out or is killed still has to leave the job findable."""
    operator = build(product, zenrows_conn, deferrable=True)
    with mock_api(product):
        with pytest.raises(TaskDeferred):
            operator.execute(context)
    assert context["ti"].pushed[f"zenrows_{product.xcom_key}"] == product.job_id


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
@pytest.mark.asyncio
async def test_the_trigger_never_submits(product: Product, zenrows_conn):
    """A trigger instance can run more than once for one deferral, after a network
    partition or an HA re-launch, and a second submit is billed again."""
    trigger = ZenrowsJobTrigger(
        job_kind=product.kind,
        job_id=product.job_id,
        zenrows_conn_id=zenrows_conn,
        poll_interval=0.01,
        deadline=_far_future(),
    )
    with mock_api(product) as router:
        async for _ in trigger.run():
            break
        # respx forgets its call records when the router exits, so this is inside.
        assert not router["create"].called


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
@pytest.mark.asyncio
async def test_every_trigger_event_names_the_job(product: Product, zenrows_conn):
    trigger = ZenrowsJobTrigger(
        job_kind=product.kind,
        job_id=product.job_id,
        zenrows_conn_id=zenrows_conn,
        poll_interval=0.01,
        deadline=_far_future(),
    )
    with mock_api(product):
        event = await trigger.run().asend(None)
    assert event.payload["job_id"] == product.job_id
    assert event.payload["job_kind"] == product.kind
    assert event.payload["outcome"] == "terminal"

    failing = respx.mock(assert_all_called=False)
    failing.get(host=product.host, path=product.status_path).mock(
        return_value=httpx.Response(401, json={"code": "AUTH002", "detail": "Invalid API key."})
    )
    with failing:
        event = await trigger.run().asend(None)
    assert event.payload["job_id"] == product.job_id
    assert event.payload["outcome"] == "error"
    assert event.payload["permanent"] is True


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
@pytest.mark.asyncio
async def test_a_status_this_client_does_not_know_keeps_polling(product: Product, zenrows_conn):
    """Both status vocabularies are extensible enums, so an unknown value means
    "not finished", never "finished somehow"."""
    trigger = ZenrowsJobTrigger(
        job_kind=product.kind,
        job_id=product.job_id,
        zenrows_conn_id=zenrows_conn,
        poll_interval=0.01,
        # Already past, so the first non-terminal poll gives up instead of
        # looping for the length of this test run.
        deadline=0.0,
    )
    with mock_api(product, status=product.unknown):
        event = await trigger.run().asend(None)
    assert event.payload["outcome"] == "timeout"


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
def test_both_branches_return_the_same_xcom(product: Product, zenrows_conn):
    """The deferred branch re-reads the job rather than trusting a serialized copy,
    so one parser and one verdict serve both paths."""
    with mock_api(product):
        sync = build(product, zenrows_conn, deferrable=False).execute({"ti": FakeTaskInstance()})

        deferred_operator = build(product, zenrows_conn, deferrable=True)
        with pytest.raises(TaskDeferred):
            deferred_operator.execute({"ti": FakeTaskInstance()})
        resumed = deferred_operator.execute_complete(
            {"ti": FakeTaskInstance()},
            event={"outcome": "terminal", "job_kind": product.kind, "job_id": product.job_id},
        )
    assert sync == resumed


# Longer than one read's own retries, and the 200 is a proxy's error page.
OUTAGE = [httpx.Response(503)] * (3 * RETRY_ATTEMPTS) + [httpx.Response(200, text="<html>")]


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
def test_an_outage_while_the_job_runs_does_not_buy_a_second_one(product: Product, context, zenrows_conn, clock):
    """Failing the task here would leave the job running and start another."""
    operator = build(product, zenrows_conn, deferrable=False)
    with mock_api(product) as router:
        router["status"].side_effect = [*OUTAGE, httpx.Response(200, json=product.terminal)]
        operator.execute(context)
        assert router["create"].call_count == 1
        assert not router["cancel"].called


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
@pytest.mark.asyncio
async def test_the_trigger_outlasts_an_outage_too(product: Product, zenrows_conn, clock):
    trigger = ZenrowsJobTrigger(
        job_kind=product.kind,
        job_id=product.job_id,
        zenrows_conn_id=zenrows_conn,
        poll_interval=0.01,
        deadline=_far_future(),
    )
    with mock_api(product) as router:
        router["status"].side_effect = [*OUTAGE, httpx.Response(200, json=product.terminal)]
        event = await trigger.run().asend(None)
    assert event.payload["outcome"] == "terminal"


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
@pytest.mark.parametrize(
    "answer", [httpx.Response(503), httpx.Response(401, json={"code": "AUTH002"})], ids=["outage", "refused"]
)
def test_a_wait_that_gives_up_cancels_the_job(product: Product, answer, context, zenrows_conn, clock):
    operator = build(product, zenrows_conn, deferrable=False)
    with mock_api(product) as router:
        router["status"].mock(return_value=answer)
        with pytest.raises(ZenrowsFatalError):
            operator.execute(context)
        assert router["cancel"].called


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
def test_a_resume_after_a_broken_poll_cancels_the_job(product: Product, context, zenrows_conn):
    operator = build(product, zenrows_conn, deferrable=True)
    with mock_api(product) as router:
        with pytest.raises(ZenrowsError):
            operator.execute_complete(context, event={"outcome": "error", "job_id": product.job_id})
        assert router["cancel"].called


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
@pytest.mark.parametrize("endpoint", ["status", "results"])
def test_a_finished_job_is_never_bought_again_because_reading_it_failed(
    product: Product, endpoint, context, zenrows_conn, clock
):
    operator = build(product, zenrows_conn, deferrable=True)
    ended = {"outcome": "terminal", "job_kind": product.kind, "job_id": product.job_id}
    good = httpx.Response(200, json=product.terminal if endpoint == "status" else product.results)
    with mock_api(product) as router:
        router[endpoint].side_effect = [*OUTAGE, good]
        assert operator.execute_complete(context, event=ended)["results"]

        router[endpoint].side_effect = None
        router[endpoint].mock(return_value=httpx.Response(503))
        with pytest.raises(ZenrowsJobFatalError, match="ended, but reading it failed"):
            operator.execute_complete(context, event=ended)


class AirflowIsDown(RuntimeError):
    """What Airflow raises when its own API server does not answer."""


def _connection_outage(monkeypatch, failures: int, *, after: int = 0) -> None:
    """Fail the connection lookups after the first ``after``, ``failures`` times."""
    lookup, calls = ZenrowsHook.get_connection, []

    def get_connection(conn_id: str):
        calls.append(conn_id)
        if after < len(calls) <= after + failures:
            raise AirflowIsDown("no answer")
        return lookup(conn_id)

    async def aget_connection(conn_id: str):
        return get_connection(conn_id)

    monkeypatch.setattr(ZenrowsHook, "get_connection", staticmethod(get_connection))
    monkeypatch.setattr(ZenrowsHook, "aget_connection", staticmethod(aget_connection))


@pytest.mark.parametrize("deferrable", [False, True], ids=["worker", "deferred"])
@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
def test_an_airflow_error_after_the_create_cancels_the_job_for_good(product: Product, deferrable, zenrows_conn):
    """Airflow's retry would send a new key, and so buy a second job."""

    class Unsaved(FakeTaskInstance):
        def xcom_push(self, key: str, value: Any) -> None:
            raise AirflowIsDown("no answer")

    with mock_api(product) as router:
        with pytest.raises(ZenrowsJobFatalError, match=product.job_id):
            build(product, zenrows_conn, deferrable=deferrable).execute({"ti": Unsaved()})
        assert router["cancel"].called


@pytest.mark.parametrize("during", ["create", "status", "results"])
@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
def test_an_execution_timeout_does_not_buy_a_second_job(product: Product, during, context, zenrows_conn):
    """Airflow retries a task that reached its execution_timeout."""

    def expire(_request):
        raise AirflowTaskTimeout("Timeout")

    with mock_api(product) as router:
        router[during].side_effect = expire
        with pytest.raises(AirflowFailException):
            build(product, zenrows_conn, deferrable=False).execute(context)
        # Before the create answers there is no id to cancel, and an ended job needs none.
        assert router["cancel"].called == (during == "status")


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
def test_cancel_on_kill_false_leaves_the_job_after_an_airflow_error(product: Product, zenrows_conn):
    class Unsaved(FakeTaskInstance):
        def xcom_push(self, key: str, value: Any) -> None:
            raise AirflowIsDown("no answer")

    with mock_api(product) as router:
        with pytest.raises(ZenrowsJobFatalError):
            build(product, zenrows_conn, deferrable=False, cancel_on_kill=False).execute({"ti": Unsaved()})
        assert not router["cancel"].called


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
def test_nothing_reads_the_connection_between_the_create_and_the_deferral(
    product: Product, context, zenrows_conn, monkeypatch
):
    """A lookup there would be one more thing that can fail with a job already bought."""
    lookup = ZenrowsHook.get_connection
    with mock_api(product) as router:

        def get_connection(conn_id: str):
            assert not router["create"].called
            return lookup(conn_id)

        monkeypatch.setattr(ZenrowsHook, "get_connection", staticmethod(get_connection))
        with pytest.raises(TaskDeferred):
            build(product, zenrows_conn, deferrable=True).execute(context)


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
def test_a_wait_outlasts_a_connection_that_cannot_be_read(product: Product, context, zenrows_conn, monkeypatch, clock):
    _connection_outage(monkeypatch, failures=5, after=1)
    with mock_api(product) as router:
        assert build(product, zenrows_conn, deferrable=False).execute(context)["results"]
        assert router["create"].call_count == 1
        assert not router["cancel"].called


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
@pytest.mark.asyncio
async def test_the_trigger_outlasts_a_connection_that_cannot_be_read(product: Product, zenrows_conn, monkeypatch, clock):
    _connection_outage(monkeypatch, failures=5)
    trigger = ZenrowsJobTrigger(
        job_kind=product.kind,
        job_id=product.job_id,
        zenrows_conn_id=zenrows_conn,
        poll_interval=0.01,
        deadline=_far_future(),
    )
    with mock_api(product):
        event = await trigger.run().asend(None)
    assert event.payload["outcome"] == "terminal"


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
def test_a_finished_job_is_never_bought_again_because_its_connection_failed(
    product: Product, context, zenrows_conn, monkeypatch, clock
):
    operator = build(product, zenrows_conn, deferrable=True)
    ended = {"outcome": "terminal", "job_kind": product.kind, "job_id": product.job_id}
    with mock_api(product):
        _connection_outage(monkeypatch, failures=5)
        assert operator.execute_complete(context, event=ended)["results"]

        _connection_outage(monkeypatch, failures=10_000)
        with pytest.raises(ZenrowsJobFatalError, match="ended, but reading it failed"):
            operator.execute_complete(context, event=ended)


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
def test_a_cancel_that_fails_does_not_make_the_timeout_retryable(product: Product, context, zenrows_conn, monkeypatch):
    _connection_outage(monkeypatch, failures=10_000)
    with pytest.raises(ZenrowsFatalError):
        build(product, zenrows_conn, deferrable=True).execute_complete(
            context, event={"outcome": "timeout", "job_id": product.job_id}
        )


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
def test_a_kill_cancels_the_job(product: Product, context, zenrows_conn):
    operator = build(product, zenrows_conn, deferrable=False)
    with mock_api(product) as router:
        operator.execute(context)
        operator.on_kill()
        assert router["cancel"].called


@pytest.mark.parametrize("product", PRODUCTS, ids=IDS)
def test_a_resume_with_no_event_fails_loudly(product: Product, context, zenrows_conn):
    """The resume method can legitimately be called with no event."""
    with pytest.raises(ZenrowsError):
        build(product, zenrows_conn, deferrable=True).execute_complete(context, event=None)


def _far_future() -> float:
    import time

    return time.time() + 3600
