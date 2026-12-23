"""The trigger, beyond what the job-contract suite already pins for both products."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import httpx
import pytest
import respx

from zenrows_provider.hooks.zenrows import ZenrowsHook
from zenrows_provider.triggers import zenrows as triggers
from zenrows_provider.triggers.zenrows import CLASSPATH, ZenrowsJobTrigger

CRAWL = "c_01M9ZTE04M4HRC5FDW2RTJMH0V"


def build(conn_id: str, **extra) -> ZenrowsJobTrigger:
    return ZenrowsJobTrigger(
        job_kind="crawl",
        job_id=CRAWL,
        zenrows_conn_id=conn_id,
        poll_interval=0.01,
        deadline=time.time() + 60,
        **extra,
    )


def test_it_round_trips_through_its_own_serialization(zenrows_conn):
    classpath, kwargs = build(zenrows_conn).serialize()
    assert classpath == CLASSPATH
    assert ZenrowsJobTrigger(**kwargs).serialize() == (classpath, kwargs)


@pytest.mark.asyncio
async def test_it_polls_until_the_crawl_ends(zenrows_conn):
    with respx.mock(assert_all_called=True) as router:
        route = router.get(host="api.zenrows.com", path=f"/v1/crawls/{CRAWL}").mock(
            side_effect=[
                httpx.Response(200, json={"crawl_id": CRAWL, "status": "running", "coverage": {"pages_fetched": 1}}),
                httpx.Response(200, json={"crawl_id": CRAWL, "status": "running", "coverage": {"pages_fetched": 2}}),
                httpx.Response(200, json={"crawl_id": CRAWL, "status": "completed", "coverage": {"pages_fetched": 3}}),
            ]
        )
        event = await build(zenrows_conn).run().asend(None)
        assert route.call_count == 3
    assert event.payload["outcome"] == "terminal"
    assert event.payload["job_status"] == "completed"


@pytest.mark.asyncio
async def test_it_waits_without_blocking_the_event_loop(zenrows_conn):
    """Every trigger on a host shares one loop. A blocking sleep here stalls every
    other deferred task and, past thirty seconds, loses the triggerer its workload."""
    ticks = 0

    async def tick():
        nonlocal ticks
        while True:
            ticks += 1
            await asyncio.sleep(0.005)

    with respx.mock(assert_all_called=False) as router:
        router.get(host="api.zenrows.com", path=f"/v1/crawls/{CRAWL}").mock(
            side_effect=[
                httpx.Response(200, json={"crawl_id": CRAWL, "status": "running"}),
                httpx.Response(200, json={"crawl_id": CRAWL, "status": "running"}),
                httpx.Response(200, json={"crawl_id": CRAWL, "status": "completed"}),
            ]
        )
        ticker = asyncio.create_task(tick())
        trigger = ZenrowsJobTrigger(
            job_kind="crawl",
            job_id=CRAWL,
            zenrows_conn_id=zenrows_conn,
            poll_interval=0.05,
            deadline=time.time() + 60,
        )
        await trigger.run().asend(None)
        ticker.cancel()
    assert ticks > 1


@pytest.mark.asyncio
async def test_a_kill_stops_the_crawl(zenrows_conn):
    with respx.mock(assert_all_called=True) as router:
        stop = router.post(host="api.zenrows.com", path=f"/v1/crawls/{CRAWL}/stop").mock(
            return_value=httpx.Response(200, json={})
        )
        await build(zenrows_conn).on_kill()
        assert stop.called


@pytest.mark.asyncio
async def test_a_kill_leaves_the_crawl_alone_when_asked_to(zenrows_conn):
    with respx.mock(assert_all_called=False) as router:
        stop = router.post(host="api.zenrows.com", path=f"/v1/crawls/{CRAWL}/stop")
        await build(zenrows_conn, cancel_on_kill=False).on_kill()
        assert not stop.called


@pytest.mark.asyncio
async def test_a_broken_poll_yields_an_event_rather_than_raising(zenrows_conn, monkeypatch):
    """Raising out of run() fails the task instead of resuming it, which loses both
    the chance to cancel the job and the retry classification. It is permanent,
    because Airflow's retry would buy another job."""

    async def broken(*_args, **_kwargs):
        raise RuntimeError("a bug, not an outage")

    monkeypatch.setattr(ZenrowsHook, "await_job", broken)
    event = await build(zenrows_conn).run().asend(None)
    assert event.payload["outcome"] == "error"
    assert event.payload["permanent"] is True


@pytest.mark.parametrize(
    ("state", "waits_for", "stopped"),
    [
        ("failed", CRAWL, True),
        (None, CRAWL, True),
        ("deferred", "c_of_the_next_try", True),
        ("deferred", CRAWL, False),
        (RuntimeError("the supervisor is gone"), CRAWL, False),
    ],
    ids=["killed", "cleared", "cleared and deferred again", "triggerer restart", "unknown"],
)
@pytest.mark.asyncio
async def test_before_airflow_3_4_a_kill_is_told_from_a_restart(
    zenrows_conn, monkeypatch, state, waits_for, stopped
):
    """There a kill and a triggerer shutdown both arrive as a cancelled run(), and
    only the first may stop the crawl."""

    def get_task_states(**_kwargs):
        if isinstance(state, Exception):
            raise state
        return {"r": {"t_3": state}}

    monkeypatch.setattr(triggers, "_AIRFLOW_CALLS_ON_KILL", False)
    monkeypatch.setattr(
        "airflow.sdk.execution_time.task_runner.RuntimeTaskInstance.get_task_states", get_task_states
    )
    monkeypatch.setattr(
        "airflow.sdk.execution_time.xcom.XCom.get_one",
        lambda key, **_kwargs: waits_for if key == "zenrows_crawl_id" else None,
    )
    trigger = build(zenrows_conn)
    trigger.task_instance = SimpleNamespace(dag_id="d", task_id="t", run_id="r", map_index=3)
    assert await _cancel_mid_wait(trigger) is stopped


@pytest.mark.asyncio
async def test_from_airflow_3_4_the_cancelled_wait_leaves_the_kill_to_airflow(zenrows_conn, monkeypatch):
    monkeypatch.setattr(triggers, "_AIRFLOW_CALLS_ON_KILL", True)
    assert await _cancel_mid_wait(build(zenrows_conn)) is False


async def _cancel_mid_wait(trigger: ZenrowsJobTrigger) -> bool:
    """Cancel run() while it waits, and say whether the crawl was stopped."""
    with respx.mock(assert_all_called=False) as router:
        poll = router.get(host="api.zenrows.com", path=f"/v1/crawls/{CRAWL}").mock(
            return_value=httpx.Response(200, json={"crawl_id": CRAWL, "status": "running"})
        )
        stop = router.post(host="api.zenrows.com", path=f"/v1/crawls/{CRAWL}/stop").mock(
            return_value=httpx.Response(200, json={})
        )
        wait = asyncio.create_task(trigger.run().asend(None))
        while not poll.called:
            await asyncio.sleep(0.01)
        # Airflow cancels again on every loop until the trigger has returned.
        while not wait.done():
            wait.cancel()
            await asyncio.sleep(0)
        with pytest.raises(asyncio.CancelledError):
            await wait
        return stop.called
