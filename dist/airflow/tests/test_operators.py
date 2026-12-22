"""Each operator's own surface: what it sends, what it returns, what it calls a failure."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from zenrows_provider.exceptions import ZenrowsJobError, ZenrowsJobFatalError
from zenrows_provider.jobs import BatchRun, CrawlState
from zenrows_provider.operators.batch import ZenrowsBatchOperator
from zenrows_provider.operators.crawl import ZenrowsCrawlOperator
from zenrows_provider.operators.extract import ZenrowsExtractOperator
from zenrows_provider.operators.fetch import ZenrowsFetchOperator

JOB = "01M9ZTD3XF88J591KZ8Q4AF24R"


def fetch_mock(**kwargs):
    router = respx.mock(assert_all_called=False)
    router.get(host="api.zenrows.com", path="/v1/", name="fetch").mock(
        return_value=httpx.Response(200, **kwargs)
    )
    return router


class TestFetch:
    def test_it_returns_the_page_and_pushes_the_request_id(self, context, zenrows_conn):
        operator = ZenrowsFetchOperator(
            task_id="t", url="https://example.com/", zenrows_conn_id=zenrows_conn, js_render=True
        )
        with fetch_mock(text="<title>Example</title>", headers={"Content-Type": "text/html", "X-Request-Id": "r1", "X-Request-Credits": "5"}):
            result = operator.execute(context)
        assert result["content"] == "<title>Example</title>"
        assert result["status_code"] == 200
        assert result["credits"] == 5.0
        assert context["ti"].pushed["zenrows_request_id"] == "r1"

    def test_it_returns_the_status_the_target_gave(self, context, zenrows_conn):
        operator = ZenrowsFetchOperator(
            task_id="t", url="https://example.com/", zenrows_conn_id=zenrows_conn, allowed_status_codes="404"
        )
        with fetch_mock(text="gone", headers={"Zr-Status-Code": "404"}):
            result = operator.execute(context)
        assert (result["status_code"], result["target_status_code"]) == (200, 404)
        with fetch_mock(text="here"):
            assert operator.execute(context)["target_status_code"] is None

    def test_a_named_argument_wins_over_the_escape_hatch(self, zenrows_conn):
        operator = ZenrowsFetchOperator(
            task_id="t",
            url="https://example.com/",
            zenrows_conn_id=zenrows_conn,
            premium_proxy=True,
            zenrows_params={"premium_proxy": False, "proxy_country": "us"},
        )
        assert operator._params() == {"premium_proxy": True, "proxy_country": "us"}

    def test_the_url_is_templated(self, zenrows_conn):
        operator = ZenrowsFetchOperator(
            task_id="t", url="https://example.com/{{ params.page }}", zenrows_conn_id=zenrows_conn
        )
        operator.render_template_fields({"params": {"page": "catalogue"}})
        assert operator.url == "https://example.com/catalogue"


class TestExtract:
    def test_it_returns_the_parsed_fields_and_drops_the_page(self, context, zenrows_conn):
        """The real `extract=auto` body, recorded from a live response: the fields
        arrive wrapped next to a full copy of the page. XCom is the metadata
        database, so the page must not travel in it."""
        operator = ZenrowsExtractOperator(
            task_id="t", url="https://example.com/", extract="auto", zenrows_conn_id=zenrows_conn
        )
        envelope = {"html": "<html>" + "x" * 31000 + "</html>", "parsed": {"products": [{"name": "Book"}]}}
        with fetch_mock(json=envelope, headers={"X-Request-Id": "r2"}):
            result = operator.execute(context)
        assert result["data"] == {"products": [{"name": "Book"}]}
        assert "html" not in json.dumps(result)
        assert result["request_id"] == "r2"

    def test_a_css_extractor_body_passes_through(self, context, zenrows_conn):
        """Recorded from a live response too: a css_extractor request answers the
        caller's own keys with no envelope, so there is nothing to unwrap."""
        operator = ZenrowsExtractOperator(
            task_id="t",
            url="https://example.com/",
            css_extractor='{"titles": "h1"}',
            zenrows_conn_id=zenrows_conn,
        )
        with fetch_mock(json={"titles": "Test Sites"}, headers={"X-Request-Id": "r3"}):
            result = operator.execute(context)
        assert result["data"] == {"titles": "Test Sites"}

    @pytest.mark.parametrize(
        "kwargs",
        [{}, {"extract": "auto", "css_extractor": '{"title": "h1"}'}],
        ids=["neither", "both"],
    )
    def test_it_refuses_to_be_a_fetch_in_disguise(self, kwargs, zenrows_conn):
        """At construction, so the DAG fails to import rather than at three in the morning."""
        with pytest.raises(ValueError, match="exactly one"):
            ZenrowsExtractOperator(
                task_id="t", url="https://example.com/", zenrows_conn_id=zenrows_conn, **kwargs
            )


class TestBatch:
    def test_urls_become_tasks(self, zenrows_conn):
        operator = ZenrowsBatchOperator(
            task_id="t",
            urls=["https://a.example/", "https://b.example/"],
            zenrows_params={"js_render": True},
            zenrows_conn_id=zenrows_conn,
        )
        assert operator._body() == {
            "type": "regular",
            "status": "closed",
            "tasks": [{"url": "https://a.example/"}, {"url": "https://b.example/"}],
            "zenrows_params": {"js_render": True},
        }

    def test_a_rendered_list_arrives_as_text_and_is_still_a_list(self, zenrows_conn):
        """A template renders to a string unless the DAG sets render_template_as_native_obj."""
        operator = ZenrowsBatchOperator(
            task_id="t", urls='["https://a.example/"]', zenrows_conn_id=zenrows_conn
        )
        assert operator._body()["tasks"] == [{"url": "https://a.example/"}]

    def test_it_needs_exactly_one_of_urls_and_tasks(self, zenrows_conn):
        with pytest.raises(ValueError, match="exactly one"):
            ZenrowsBatchOperator(task_id="t", zenrows_conn_id=zenrows_conn)

    @pytest.mark.parametrize(
        ("status", "successful", "failed", "fail_on_task_failures", "expected"),
        [
            ("completed", 3, 0, False, None),
            ("completed", 2, 1, False, None),
            ("completed", 2, 1, True, ZenrowsJobError),
            ("completed", 0, 3, False, ZenrowsJobError),
            ("stopped", 1, 0, False, ZenrowsJobFatalError),
            ("deleted", 1, 0, False, ZenrowsJobFatalError),
        ],
    )
    def test_the_verdict(self, status, successful, failed, fail_on_task_failures, expected, zenrows_conn):
        """``stopped`` is a failure here, as it is for a crawl. The verdicts still
        diverge elsewhere (a run that hit no task, a capped crawl), which is why
        the two are written out instead of shared."""
        operator = ZenrowsBatchOperator(
            task_id="t",
            urls=["https://a.example/"],
            zenrows_conn_id=zenrows_conn,
            fail_on_task_failures=fail_on_task_failures,
        )
        run = BatchRun(
            job_id=JOB,
            run_id="r",
            status=status,
            total=successful + failed,
            completed=successful + failed,
            successful=successful,
            failed=failed,
            failure_reasons={"bad_target": failed} if failed else {},
            credits=1.0,
        )
        if expected is None:
            operator._verdict(run)
        else:
            with pytest.raises(expected):
                operator._verdict(run)

    def test_a_failed_run_reports_the_cause_the_api_gave(self, zenrows_conn):
        """A run that fails as a whole puts its cause in latest_run.failure_reason
        and failure_detail. stats.failure_reasons is the per-task rollup and is
        empty here, so reading only that said "no reason reported"."""
        run = BatchRun.from_payload(
            {
                "job_id": JOB,
                "latest_run": {
                    "run_id": "r",
                    "status": "failed",
                    "failure_reason": "insufficient_credits",
                    "failure_detail": "Subscription has no credit available.",
                    "stats": {"total": 3, "completed": 0},
                },
            }
        )
        operator = ZenrowsBatchOperator(
            task_id="t", urls=["https://a.example/"], zenrows_conn_id=zenrows_conn
        )
        with pytest.raises(ZenrowsJobFatalError) as failure:
            operator._verdict(run)
        assert "insufficient_credits" in str(failure.value)
        assert "Subscription has no credit available." in str(failure.value)

    @pytest.mark.parametrize("reason", ["something_new", None])
    def test_a_run_that_failed_for_an_unknown_reason_can_be_retried(self, reason, zenrows_conn):
        run = BatchRun.from_payload(
            {"job_id": JOB, "latest_run": {"run_id": "r", "status": "failed", "failure_reason": reason}}
        )
        operator = ZenrowsBatchOperator(task_id="t", urls=["https://a.example/"], zenrows_conn_id=zenrows_conn)
        with pytest.raises(ZenrowsJobError) as failure:
            operator._verdict(run)
        assert not isinstance(failure.value, ZenrowsJobFatalError)

    def test_a_long_result_set_is_capped_and_says_so(self, zenrows_conn):
        operator = ZenrowsBatchOperator(
            task_id="t", urls=["https://a.example/"], zenrows_conn_id=zenrows_conn, max_results=2
        )
        run = BatchRun(JOB, "r", "completed", 5, 5, 5, 0, {}, 5.0)
        rows = [{"task_id": f"t{i}", "url": f"https://a.example/{i}", "status": "successful"} for i in range(5)]
        with respx.mock(assert_all_called=False) as router:
            router.get(host="async.api.zenrows.com", path=f"/v1/jobs/{JOB}/results").mock(
                return_value=httpx.Response(200, json={"results": rows})
            )
            from zenrows_provider.hooks.zenrows import ZenrowsHook

            result = operator._finish(ZenrowsHook(zenrows_conn), run)
        assert len(result["results"]) == 2
        assert result["results_truncated"] is True

    def test_a_result_row_keeps_no_link_that_expires(self, zenrows_conn):
        operator = ZenrowsBatchOperator(task_id="t", urls=["https://a.example/"], zenrows_conn_id=zenrows_conn)
        run = BatchRun(JOB, "r", "completed", 1, 1, 1, 0, {}, 1.0)
        row = {
            "task_id": "t1",
            "url": "https://a.example/",
            "status": "failed",
            "result_url": "https://signed.example/expires-in-two-hours",
            "error": {"code": "RESP002", "detail": "The page returned 404."},
        }
        with respx.mock(assert_all_called=False) as router:
            router.get(host="async.api.zenrows.com", path=f"/v1/jobs/{JOB}/results").mock(
                return_value=httpx.Response(200, json={"results": [row]})
            )
            from zenrows_provider.hooks.zenrows import ZenrowsHook

            result = operator._finish(ZenrowsHook(zenrows_conn), run)
        assert result["results"] == [
            {
                "task_id": "t1",
                "url": "https://a.example/",
                "status": "failed",
                "error_code": "RESP002",
                "error_detail": "The page returned 404.",
            }
        ]


class TestCrawl:
    def test_only_what_was_asked_for_is_sent(self, zenrows_conn):
        operator = ZenrowsCrawlOperator(
            task_id="t",
            url="https://books.toscrape.com/",
            max_pages=25,
            include_patterns=["/catalogue/"],
            zenrows_conn_id=zenrows_conn,
        )
        assert operator._body() == {
            "url": "https://books.toscrape.com/",
            "max_pages": 25,
            "include_patterns": ["/catalogue/"],
        }

    @pytest.mark.parametrize(
        ("status", "stop_reason", "error_code", "expected"),
        [
            ("completed", None, None, None),
            ("completed", "max_items", None, None),
            ("completed", "max_pages", None, None),
            # Only a person or this operator stops a crawl, so its results are a
            # prefix of what was asked for, not the answer.
            ("stopped", "user", None, ZenrowsJobFatalError),
            ("failed", None, "insufficient_credits", ZenrowsJobFatalError),
            ("failed", None, "seed_unreachable", ZenrowsJobError),
            ("failed", None, "internal_error", ZenrowsJobError),
            ("failed", None, "domain_not_allowed", ZenrowsJobFatalError),
            # A crawl that matched nothing matches nothing again; retrying the
            # same start URL and patterns only spends the task's retry budget.
            ("failed", None, "no_items_found", ZenrowsJobFatalError),
        ],
    )
    def test_the_verdict(self, status, stop_reason, error_code, expected, zenrows_conn):
        """A crawl that hit a cap did what it was told. Only a failure is a failure."""
        operator = ZenrowsCrawlOperator(
            task_id="t", url="https://books.toscrape.com/", zenrows_conn_id=zenrows_conn
        )
        crawl = CrawlState("c_1", status, stop_reason, error_code, None, 3, 0, 20)
        if expected is None:
            operator._verdict(crawl)
        else:
            with pytest.raises(expected):
                operator._verdict(crawl)
