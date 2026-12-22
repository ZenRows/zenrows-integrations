"""The trigger, beyond what the job-contract suite already pins for both products."""

from __future__ import annotations

import asyncio
import time

import httpx
import pytest
import respx

from zenrows_provider.hooks.zenrows import ZenrowsHook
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
    the chance to cancel the job and the retry classification."""


    async def broken(*_args, **_kwargs):
        raise RuntimeError("a bug, not an outage")

    monkeypatch.setattr(ZenrowsHook, "await_job", broken)
    event = await build(zenrows_conn).run().asend(None)
    assert event.payload["outcome"] == "error"
    assert event.payload["permanent"] is False
