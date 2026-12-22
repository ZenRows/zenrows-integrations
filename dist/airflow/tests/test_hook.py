"""The hook: where the key goes, which host serves what, and how a drain ends."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from conftest import API_KEY
from zenrows_provider.exceptions import ZenrowsError, ZenrowsFatalError
from zenrows_provider.hooks.zenrows import RETRY_ATTEMPTS, PageResponse, ZenrowsHook, poll_delays

JOB = "01M9ZTD3XF88J591KZ8Q4AF24R"


@pytest.fixture
def hook(zenrows_conn: str) -> ZenrowsHook:
    return ZenrowsHook(zenrows_conn)


def test_the_connection_parses_into_both_hosts_and_a_number(hook: ZenrowsHook):
    settings = hook.get_conn()
    assert settings.api_key == API_KEY
    assert settings.api_url == "https://api.zenrows.com"
    assert settings.batch_url == "https://async.api.zenrows.com"
    # Airflow hands extras back as strings whatever the declared schema says.
    assert settings.timeout == 5.0


def test_a_connection_without_a_key_fails_the_task_rather_than_the_request(monkeypatch):
    monkeypatch.setenv("AIRFLOW_CONN_NO_KEY", '{"conn_type": "zenrows", "host": "https://api.zenrows.com"}')
    with pytest.raises(ZenrowsFatalError, match="no Zenrows API key"):
        ZenrowsHook("no_key").get_conn()


def test_a_connection_that_names_no_host_reaches_the_servers_from_the_spec(monkeypatch):
    """The connection holds a host and the hook adds the version prefix, so the
    two defaults have to come apart exactly where the spec's server URLs do: a
    prefix kept in the host would send every request to /v1/v1/."""
    monkeypatch.setenv("AIRFLOW_CONN_BARE", '{"conn_type": "zenrows", "password": "k"}')
    bare = ZenrowsHook("bare")
    with respx.mock(assert_all_called=True) as router:
        page = router.get(url__startswith="https://api.zenrows.com/v1/?").mock(
            return_value=httpx.Response(200, text="ok", headers={"Content-Type": "text/plain"})
        )
        job = router.get(url=f"https://async.api.zenrows.com/v1/jobs/{JOB}").mock(
            return_value=httpx.Response(200, json={"job_id": JOB, "latest_run": {"status": "completed"}})
        )
        bare.fetch("https://example.com/")
        bare.get_job("batch", JOB)
        assert page.called and job.called


@pytest.mark.parametrize(
    "typed",
    ["api.example.com", "https://api.example.com/", "https://api.example.com/v1", " api.example.com/v1/ "],
)
def test_a_host_is_read_the_way_people_paste_it(monkeypatch, typed):
    monkeypatch.setenv(
        "AIRFLOW_CONN_TYPED",
        json.dumps({"conn_type": "zenrows", "password": "k", "host": typed, "extra": {"batch_host": typed}}),
    )
    settings = ZenrowsHook("typed").get_conn()
    assert (settings.api_url, settings.batch_url) == ("https://api.example.com",) * 2


def test_the_key_travels_in_a_header_and_never_in_the_url(hook: ZenrowsHook):
    with respx.mock(assert_all_called=False) as router:
        route = router.get(host="api.zenrows.com", path="/v1/").mock(
            return_value=httpx.Response(200, text="<html></html>", headers={"Content-Type": "text/html"})
        )
        hook.fetch("https://example.com/", {"js_render": True})
        request = route.calls.last.request
    assert request.headers["X-API-Key"] == API_KEY
    assert request.headers["X-ZenRows-Client"] == "airflow"
    assert API_KEY not in str(request.url)
    assert "apikey" not in str(request.url)
    assert request.url.params["js_render"] == "true"


def test_a_redirect_is_never_followed(hook: ZenrowsHook):
    """httpx strips only ``Authorization`` on a cross-host redirect, so a followed
    one would hand ``X-API-Key`` to whatever the ``Location`` names. The API does
    not redirect, so refusing to follow costs nothing."""
    with respx.mock(assert_all_called=False) as router:
        router.get(host="api.zenrows.com", path="/v1/").mock(
            return_value=httpx.Response(302, headers={"Location": "https://elsewhere.example/v1/"})
        )
        elsewhere = router.get(host="elsewhere.example").mock(
            return_value=httpx.Response(200, text="not ours", headers={"Content-Type": "text/plain"})
        )
        with pytest.raises(ZenrowsError):
            hook.fetch("https://example.com/")
        assert not elsewhere.called


@pytest.mark.asyncio
async def test_the_triggerer_follows_no_redirect_either(hook: ZenrowsHook):
    """The async client is the one a deferred task polls through, and it carries
    the same key."""
    with respx.mock(assert_all_called=False) as router:
        router.get(host="api.zenrows.com", path="/v1/crawls/c_1").mock(
            # Retry-After keeps this off the backoff schedule: a 302 is not a
            # code the hook gives up on, so it spends its attempts first.
            return_value=httpx.Response(
                302,
                headers={"Location": "https://elsewhere.example/v1/crawls/c_1", "Retry-After": "0"},
            )
        )
        elsewhere = router.get(host="elsewhere.example").mock(
            return_value=httpx.Response(200, json={"crawl_id": "c_1", "status": "completed"})
        )
        with pytest.raises(ZenrowsError):
            await hook.aget_job("crawl", "c_1")
        assert not elsewhere.called


def test_a_parameter_left_unset_is_not_sent(hook: ZenrowsHook):
    """``mode=auto`` plus an explicit ``js_render=false`` is a 400, so an unset
    parameter has to stay unsent rather than default to False."""
    with respx.mock(assert_all_called=False) as router:
        route = router.get(host="api.zenrows.com", path="/v1/").mock(
            return_value=httpx.Response(200, text="ok", headers={"Content-Type": "text/plain"})
        )
        hook.fetch("https://example.com/", {"mode": "auto", "js_render": None})
        params = route.calls.last.request.url.params
    assert params["mode"] == "auto"
    assert "js_render" not in params


def test_batch_goes_to_the_async_host_and_crawl_does_not(hook: ZenrowsHook):
    with respx.mock(assert_all_called=True) as router:
        batch = router.get(host="async.api.zenrows.com", path=f"/v1/jobs/{JOB}").mock(
            return_value=httpx.Response(200, json={"job_id": JOB, "latest_run": {"status": "completed"}})
        )
        crawl = router.get(host="api.zenrows.com", path="/v1/crawls/c_1").mock(
            return_value=httpx.Response(200, json={"crawl_id": "c_1", "status": "completed"})
        )
        hook.get_job("batch", JOB)
        hook.get_job("crawl", "c_1")
        assert batch.called and crawl.called


def test_the_drain_follows_the_cursor_to_the_end(hook: ZenrowsHook):
    pages = [
        httpx.Response(200, json={"results": [{"task_id": "a"}], "next_cursor": "c1"}),
        httpx.Response(200, json={"results": [{"task_id": "b"}], "next_cursor": "c2"}),
        httpx.Response(200, json={"results": [{"task_id": "c"}]}),
    ]
    with respx.mock(assert_all_called=False) as router:
        router.get(host="async.api.zenrows.com", path=f"/v1/jobs/{JOB}/results").mock(side_effect=pages)
        rows = list(hook.iter_results("batch", JOB))
    assert [row["task_id"] for row in rows] == ["a", "b", "c"]


def test_a_cursor_that_does_not_advance_stops_instead_of_looping(hook: ZenrowsHook):
    with respx.mock(assert_all_called=False) as router:
        router.get(host="async.api.zenrows.com", path=f"/v1/jobs/{JOB}/results").mock(
            return_value=httpx.Response(200, json={"results": [{"task_id": "a"}], "next_cursor": "same"})
        )
        with pytest.raises(ZenrowsError, match="same results cursor twice"):
            list(hook.iter_results("batch", JOB))


def test_a_running_crawl_cannot_be_drained(hook: ZenrowsHook):
    """A running crawl never returns a null cursor, so draining one would page for
    as long as the crawl runs."""
    with respx.mock(assert_all_called=False) as router:
        router.get(host="api.zenrows.com", path="/v1/crawls/c_1").mock(
            return_value=httpx.Response(200, json={"crawl_id": "c_1", "status": "running", "next_cursor": "c1"})
        )
        with pytest.raises(ZenrowsFatalError, match="still running"):
            list(hook.iter_results("crawl", "c_1"))


def test_a_failure_the_same_request_would_hit_again_is_not_retried(hook: ZenrowsHook):
    with respx.mock(assert_all_called=False) as router:
        route = router.get(host="async.api.zenrows.com", path=f"/v1/jobs/{JOB}").mock(
            return_value=httpx.Response(401, json={"code": "AUTH002", "detail": "Invalid API key."})
        )
        with pytest.raises(ZenrowsFatalError):
            hook.get_job("batch", JOB)
        assert route.call_count == 1


def test_a_read_that_failed_once_is_tried_again(hook: ZenrowsHook):
    with respx.mock(assert_all_called=False) as router:
        # Retry-After keeps the test off the backoff schedule.
        route = router.get(host="async.api.zenrows.com", path=f"/v1/jobs/{JOB}").mock(
            side_effect=[
                httpx.Response(503, headers={"Retry-After": "0"}, json={"code": "internal"}),
                httpx.Response(200, json={"job_id": JOB, "latest_run": {"status": "completed"}}),
            ]
        )
        assert hook.get_job("batch", JOB).status == "completed"
        assert route.call_count == 2


def test_a_create_whose_first_attempt_is_still_in_flight_is_tried_again(hook: ZenrowsHook):
    """Batch answers 409 ``idempotency_key_conflict`` both for "same key, another
    body" and for "the first request with this key has not finished". Inside
    ``create_job`` the body is the same body, so only the second reading applies
    and giving up there would fail a task over a race with itself."""
    with respx.mock(assert_all_called=False) as router:
        route = router.post(host="async.api.zenrows.com", path="/v1/jobs").mock(
            side_effect=[
                httpx.Response(
                    409,
                    headers={"Retry-After": "0"},
                    json={"code": "idempotency_key_conflict", "detail": "Request in flight."},
                ),
                httpx.Response(201, json={"job_id": JOB}),
            ]
        )
        assert hook.create_job("batch", {"tasks": []}, idempotency_key="k") == JOB
        assert route.call_count == 2


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(503),
        httpx.ReadTimeout("no answer"),
        httpx.Response(409, json={"code": "idempotency_request_in_flight"}),
        httpx.Response(409, json={"code": "idempotency_key_conflict"}),
    ],
    ids=["503", "timeout", "crawl in flight", "batch in flight"],
)
def test_a_create_that_may_have_started_a_job_is_not_left_to_airflows_retry(
    hook: ZenrowsHook, clock, answer
):
    """Airflow's retry sends a new key, so it would start and bill a second job."""
    with respx.mock(assert_all_called=False) as router:
        router.post(host="async.api.zenrows.com", path="/v1/jobs").mock(side_effect=[answer] * 200)
        with pytest.raises(ZenrowsFatalError, match="may have started"):
            hook.create_job("batch", {"tasks": []}, idempotency_key="k")


def test_a_batch_create_that_timed_out_waits_for_its_own_first_attempt(hook: ZenrowsHook, clock):
    conflict = httpx.Response(409, json={"code": "idempotency_key_conflict"})
    with respx.mock(assert_all_called=False) as router:
        router.post(host="async.api.zenrows.com", path="/v1/jobs").mock(
            side_effect=[
                httpx.ReadTimeout("no answer"),
                *[conflict] * (3 * RETRY_ATTEMPTS),
                httpx.Response(201, json={"job_id": JOB}),
            ]
        )
        assert hook.create_job("batch", {"tasks": []}, idempotency_key="k") == JOB


def test_a_batch_key_used_for_another_body_fails_soon(hook: ZenrowsHook, clock):
    with respx.mock(assert_all_called=False) as router:
        router.post(host="async.api.zenrows.com", path="/v1/jobs").mock(
            return_value=httpx.Response(409, json={"code": "idempotency_key_conflict"})
        )
        with pytest.raises(ZenrowsFatalError):
            hook.create_job("batch", {"tasks": []}, idempotency_key="k")
    assert sum(clock) < 60


def test_a_create_waits_an_outage_out_under_one_key(hook: ZenrowsHook, clock):
    down = [httpx.Response(503)] * (3 * RETRY_ATTEMPTS)
    with respx.mock(assert_all_called=False) as router:
        route = router.post(host="async.api.zenrows.com", path="/v1/jobs").mock(
            side_effect=[*down, httpx.Response(201, json={"job_id": JOB})]
        )
        assert hook.create_job("batch", {"tasks": []}, idempotency_key="k") == JOB
        assert {call.request.headers["Idempotency-Key"] for call in route.calls} == {"k"}


def test_a_create_the_api_refused_for_now_is_left_to_airflows_retry(hook: ZenrowsHook, clock):
    """A quota refusal started nothing, so a new key later is safe."""
    with respx.mock(assert_all_called=False) as router:
        router.post(host="api.zenrows.com", path="/v1/crawls").mock(
            return_value=httpx.Response(429, json={"code": "too_many_crawls"})
        )
        with pytest.raises(ZenrowsError) as failure:
            hook.create_job("crawl", {"url": "https://example.com/"}, idempotency_key="k")
    assert not isinstance(failure.value, ZenrowsFatalError)


def test_a_conflict_outside_a_create_is_not_retried(hook: ZenrowsHook):
    """``idempotency_key_conflict`` means "a different body" everywhere else, and
    the same body is exactly what a retry would send again."""
    with respx.mock(assert_all_called=False) as router:
        route = router.get(host="async.api.zenrows.com", path=f"/v1/jobs/{JOB}").mock(
            return_value=httpx.Response(
                409, headers={"Retry-After": "0"}, json={"code": "idempotency_key_conflict"}
            )
        )
        with pytest.raises(ZenrowsFatalError):
            hook.get_job("batch", JOB)
        assert route.call_count == 1


def test_a_fetch_is_never_retried_inside_the_hook(hook: ZenrowsHook):
    """A Fetch that timed out on our side may have succeeded and been billed on
    theirs, so that budget belongs to the task's own retries."""
    with respx.mock(assert_all_called=False) as router:
        route = router.get(host="api.zenrows.com", path="/v1/").mock(
            return_value=httpx.Response(503, json={"code": "internal", "detail": "Try again."})
        )
        with pytest.raises(ZenrowsError):
            hook.fetch("https://example.com/")
        assert route.call_count == 1


def test_the_idempotency_key_varies_with_the_try_number(context):
    """A retry and a Clear must reach the API as a new job. Without the try number
    the API replays the original one for 24 hours, so a retry after a failure
    re-reads the same failed job and a cleared green task returns stale results."""
    body = {"url": "https://example.com/"}
    first = ZenrowsHook.idempotency_key(context, body)
    assert ZenrowsHook.idempotency_key(context, body) == first
    context["ti"].try_number = 2
    assert ZenrowsHook.idempotency_key(context, body) != first
    assert ZenrowsHook.idempotency_key(context, {"url": "https://other.example/"}) != first
    assert len(first) == 64


def test_the_connection_test_spends_no_credit(hook: ZenrowsHook):
    with respx.mock(assert_all_called=True) as router:
        router.get(host="api.zenrows.com", path="/v1/extract/domains").mock(
            return_value=httpx.Response(200, json={"domains": []})
        )
        assert hook.test_connection() == (True, "Connected to Zenrows.")


def test_a_bad_key_is_reported_rather_than_raised(hook: ZenrowsHook):
    with respx.mock(assert_all_called=False) as router:
        router.get(host="api.zenrows.com", path="/v1/extract/domains").mock(
            return_value=httpx.Response(401, json={"code": "AUTH002", "detail": "Invalid API key."})
        )
        ok, message = hook.test_connection()
    assert ok is False
    assert "AUTH002" in message


def test_the_first_polls_come_quickly_then_settle_at_the_interval():
    delays = poll_delays(30.0)
    assert [round(next(delays), 2) for _ in range(5)] == [2.0, 3.0, 4.5, 6.75, 10.12]
    assert [next(delays) for _ in range(20)][-1] == 30.0


@pytest.mark.asyncio
async def test_the_connection_resolves_where_the_async_lookup_cannot(hook: ZenrowsHook, monkeypatch):
    """Airflow 3.1's async connection lookup goes only through the task supervisor,
    which a triggerer process does not have, so it raises there."""

    async def unavailable(_conn_id):
        raise ImportError("cannot import name 'SUPERVISOR_COMMS'")

    monkeypatch.setattr(hook, "aget_connection", unavailable)
    assert (await hook.aget_conn()).api_key == API_KEY


def test_a_body_that_is_not_text_still_reaches_xcom():
    page = PageResponse(b"%PDF-1.7", "application/pdf", 200, "r1", 5.0)
    pushed = page.to_xcom()
    assert pushed["content_encoding"] == "base64"
    assert pushed["content"] == "JVBERi0xLjc="
    assert PageResponse(b"hi", "text/html", 200, None, None).to_xcom()["content"] == "hi"

def test_crawl_content_takes_the_row_url_or_a_bare_id(zenrows_conn):
    """A crawl result row carries `content_url` as a path. Both forms must reach
    the same endpoint, or every DAG starts by splitting a URL by hand."""
    hook = ZenrowsHook(zenrows_conn)
    seen = []
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(url__regex=r".*/crawls/.*/contents/.*").mock(
            return_value=httpx.Response(200, text="<html></html>", headers={"Content-Type": "text/html"})
        )
        hook.get_crawl_content("c_1", "/v1/crawls/c_1/contents/ct_abc")
        hook.get_crawl_content("c_1", "ct_abc")
        seen = [str(call.request.url) for call in route.calls]
    assert len(seen) == 2
    assert seen[0] == seen[1], seen
    assert seen[0].endswith("/crawls/c_1/contents/ct_abc")
