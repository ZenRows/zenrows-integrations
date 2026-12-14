"""Unit checks for the datasource logic that has actually gone wrong.

Everything pinned here reproduces a real failure: a cursor loop that
imported zero pages because content lands behind the cursor, and titles
reading "Skip to main content" on every document of a site.

No test framework and no dependencies — run it directly:

    python tests/test_units.py

Prints every failure and exits non-zero. Excluded from the packaged plugin
via `.difyignore`.
"""

from __future__ import annotations

import sys
import types
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


# --- fakes ---------------------------------------------------------------
# These are FAKES, not the SDK and not Dify. They exist so this check runs
# with nothing installed, on any machine, in under a second. They prove
# nothing about the real `dify_plugin` or `zenrows` packages: that the module
# imports and calls them correctly is proved by `python -m compileall` and by
# the packaging gate in `platforms/dify-datasource/scripts/check.sh`, which
# installs both. The enum values below are copied from the SDK so the outcome
# table is keyed on the same members the server's responses parse into.


def _module(name: str, **attributes: Any) -> types.ModuleType:
    module = types.ModuleType(name)
    for key, value in attributes.items():
        setattr(module, key, value)
    sys.modules[name] = module
    parent, _, child = name.rpartition(".")
    if parent:
        setattr(sys.modules[parent], child, module)
    return module


class CrawlStatus(Enum):
    RUNNING = "running"
    COMPLETED = "completed"
    STOPPED = "stopped"
    FAILED = "failed"


class ContentStatus(Enum):
    PENDING = "pending"
    FETCHED = "fetched"
    FAILED = "failed"


class CrawlErrorCode(Enum):
    INSUFFICIENT_CREDITS = "insufficient_credits"
    API_KEY_CAP_REACHED = "api_key_cap_reached"
    SEED_UNREACHABLE = "seed_unreachable"
    DOMAIN_NOT_ALLOWED = "domain_not_allowed"
    NO_ITEMS_FOUND = "no_items_found"
    INTERNAL_ERROR = "internal_error"


@dataclass(frozen=True)
class RunError:
    code: CrawlErrorCode
    detail: str


class CrawlAPIError(Exception):
    """Carries the attributes the datasource reads off the real error.

    The real class parses an HTTP response; this one takes the parsed values
    directly, so a check can state the case it means.
    """

    def __init__(
        self,
        status_code: int,
        code: str | None = None,
        detail: str | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(f"{status_code} {code or 'error'}" + (f": {detail}" if detail else ""))
        self.status_code = status_code
        self.code = code
        self.detail = detail
        self.retry_after = retry_after


class WebSiteInfoDetail:
    def __init__(self, source_url: str, content: str, title: str, description: str) -> None:
        self.source_url = source_url
        self.content = content
        self.title = title
        self.description = description


class WebSiteInfo:
    def __init__(
        self,
        status: str | None = None,
        web_info_list: list[WebSiteInfoDetail] | None = None,
        total: int | None = 0,
        completed: int | None = 0,
    ) -> None:
        self.status = status
        self.web_info_list = web_info_list
        self.total = total
        self.completed = completed


class WebsiteCrawlMessage:
    def __init__(self, result: WebSiteInfo) -> None:
        self.result = result


class WebsiteCrawlDatasource:
    def create_crawl_message(self, website_info: WebSiteInfo) -> WebsiteCrawlMessage:
        return WebsiteCrawlMessage(result=website_info)


class DatasourceProvider:
    pass


class ToolProviderCredentialValidationError(Exception):
    pass


class ZenRowsCrawlClient:
    def __init__(self, api_key: str, **kwargs: Any) -> None:
        self.api_key = api_key


_module("dify_plugin")
_module("dify_plugin.entities")
_module(
    "dify_plugin.entities.datasource",
    WebSiteInfo=WebSiteInfo,
    WebSiteInfoDetail=WebSiteInfoDetail,
    WebsiteCrawlMessage=WebsiteCrawlMessage,
)
_module("dify_plugin.errors")
_module(
    "dify_plugin.errors.tool",
    ToolProviderCredentialValidationError=ToolProviderCredentialValidationError,
)
_module("dify_plugin.interfaces")
_module("dify_plugin.interfaces.datasource", DatasourceProvider=DatasourceProvider)
_module(
    "dify_plugin.interfaces.datasource.website",
    WebsiteCrawlDatasource=WebsiteCrawlDatasource,
)
_module("zenrows", ZenRowsCrawlClient=ZenRowsCrawlClient)
_module("zenrows.crawl")
_module("zenrows.crawl.errors", CrawlAPIError=CrawlAPIError)
# The plugin imports these for real, not under TYPE_CHECKING: Dify's loader
# executes the module without registering it in sys.modules, so a string
# annotation it has to resolve later has nowhere to look.
_module(
    "zenrows.crawl.models",
    ContentStatus=ContentStatus,
    Crawl=object,
    CrawlErrorCode=CrawlErrorCode,
    CrawlStatus=CrawlStatus,
    CrawlWithResults=object,
    RunError=RunError,
)

from datasources.crawl import (  # noqa: E402
    EMPTY_CRAWL_WARNING,
    MAX_RETRY_AFTER_SECONDS,
    RETRY_AFTER_FALLBACK_SECONDS,
    Delivery,
    Disposition,
    Outcome,
    Page,
    Progress,
    ZenrowsCrawlDatasource,
    build_create_kwargs,
    create_crawl,
    discover,
    disposition_for,
    outcome_for,
    redact,
    run_crawl,
    MAX_DELIVERY_BYTES,
    delivery_cost,
    over_budget_outcome,
    split_patterns,
    stop_quietly,
    summarize,
    timed_out_outcome,
)
import datasources.crawl as crawl_module  # noqa: E402

PAGE_FIELD_OVERHEAD_FOR_TEST = 512

FAILURES: list[str] = []


def check(name: str, got: object, expected: object) -> None:
    if got != expected:
        FAILURES.append(f"{name}\n    got:      {got!r}\n    expected: {expected!r}")


def drain(generator: Any) -> tuple[list[Any], Any]:
    """Everything a generator yielded, and the value it returned."""
    yielded: list[Any] = []
    while True:
        try:
            yielded.append(next(generator))
        except StopIteration as done:
            return yielded, done.value


# --- summarize -----------------------------------------------------------
# The first heading of a real documentation page is "Skip to main content"
# and its first paragraph is the AI disclaimer. Importing those gave every
# document in the knowledge base the same title and the same description.

CHROME_DOC = """# Skip to main content

Responses are generated using AI and may contain mistakes.

## Crawl API

The Crawl API starts from one URL, follows the links it finds, and returns
every page it kept as Markdown ready to index.
"""


def test_summarize_rejects_the_real_chrome() -> None:
    title, description = summarize(CHROME_DOC, "https://docs.zenrows.com/crawl/api")
    check("chrome heading is not the title", title, "Crawl API")
    check(
        "AI disclaimer is not the description",
        description,
        "The Crawl API starts from one URL, follows the links it finds, and returns",
    )


def test_summarize_picks_the_first_real_paragraph() -> None:
    document = """Skip to main content

# Residential Proxies

![banner](/img/banner.png)

[Pricing](/pricing)

- A bullet that is long enough to pass the length filter on its own
| col | another column that is long enough to pass the length filter |

```python
This fenced line is long enough to pass the length filter as well.
```

Residential proxies route each request through a real home connection, which
is what sites check first.
"""
    title, description = summarize(document, "https://www.zenrows.com/products/proxies")
    check("title from the first real heading", title, "Residential Proxies")
    check(
        "description skips images, links, bullets, tables and code",
        description,
        "Residential proxies route each request through a real home connection, which",
    )


def test_summarize_falls_back_to_the_url() -> None:
    body = "A page the converter gave no heading at all, only this one paragraph of text."
    for url, expected in [
        ("https://example.com/docs/getting-started.html", "Getting started"),
        ("https://example.com/blog/how_we_built_it/", "How we built it"),
        ("https://example.com/", "example.com"),
    ]:
        title, _ = summarize(body, url)
        check(f"url fallback for {url}", title, expected)


def test_summarize_trims_at_a_word_boundary() -> None:
    paragraph = "Zenrows returns the page as Markdown. " * 20
    _, description = summarize(f"# Long page\n\n{paragraph}\n", "https://example.com/long")
    check("trimmed length", len(description) <= 201, True)
    check("trim marker", description.endswith("…"), True)
    check("cut on a word boundary", paragraph.startswith(description[:-1]), True)


# --- split_patterns ------------------------------------------------------


def test_split_patterns() -> None:
    for value, expected in [
        ("/docs/, /blog/", ["/docs/", "/blog/"]),
        ("/docs/", ["/docs/"]),
        ("", []),
        (None, []),
        (" , ", []),
        (",,", []),
        (12, []),
    ]:
        check(f"split_patterns({value!r})", split_patterns(value), expected)


# --- create parameters ---------------------------------------------------


def test_build_create_kwargs() -> None:
    bare = build_create_kwargs({"url": " https://example.com/ "})
    check("url is trimmed", bare["url"], "https://example.com/")
    check("output format is pinned", bare["output_format"], "markdown")
    check("default max_pages", bare["max_pages"], 10)
    check("max_items follows max_pages", bare["max_items"], 10)
    check("depth is absent when unset", "depth" in bare, False)
    # An unset field is left out of the call entirely, so the API applies its
    # own default. An empty include_patterns is not documented as meaning the
    # same thing as no include_patterns, and sending one would gamble on it.
    check("include patterns absent when unset", "include_patterns" in bare, False)
    check("exclude patterns absent when unset", "exclude_patterns" in bare, False)
    blank = build_create_kwargs({"url": "https://example.com/", "include_patterns": " , "})
    check("a field holding only separators is absent too", "include_patterns" in blank, False)

    filled = build_create_kwargs(
        {
            "url": "https://example.com/",
            "max_pages": "25",
            "max_depth": "2",
            "include_patterns": "/docs/",
            "exclude_patterns": "/tag/, /author/",
        }
    )
    check("max_pages parsed from a string", filled["max_pages"], 25)
    check("max_items follows it", filled["max_items"], 25)
    check("depth parsed from a string", filled["depth"], 2)
    check("exclude patterns", filled["exclude_patterns"], ["/tag/", "/author/"])

    for empty in ["", None, "   ", "not a number"]:
        kwargs = build_create_kwargs({"url": "https://example.com/", "max_depth": empty})
        check(f"depth omitted for {empty!r}", "depth" in kwargs, False)


# --- the terminal outcome table -----------------------------------------


def test_outcome_table() -> None:
    cases = [
        (CrawlStatus.COMPLETED, None, Delivery.DELIVER, ""),
        (CrawlStatus.STOPPED, None, Delivery.DELIVER_PARTIAL, "stopped"),
        (
            CrawlStatus.STOPPED,
            CrawlErrorCode.INSUFFICIENT_CREDITS,
            Delivery.DELIVER_PARTIAL,
            "credits",
        ),
        (
            CrawlStatus.STOPPED,
            CrawlErrorCode.API_KEY_CAP_REACHED,
            Delivery.DELIVER_PARTIAL,
            "credit cap",
        ),
        (CrawlStatus.FAILED, CrawlErrorCode.SEED_UNREACHABLE, Delivery.FAIL, "start URL"),
        (CrawlStatus.FAILED, CrawlErrorCode.NO_ITEMS_FOUND, Delivery.FAIL, "listing page"),
    ]
    for status, code, delivery, fragment in cases:
        error = RunError(code=code, detail="whatever the API said") if code else None
        outcome = outcome_for(status, error)
        check(f"delivery for {status.value}/{code}", outcome.delivery, delivery)
        check(f"message for {status.value}/{code}", fragment in outcome.message, True)


def test_outcome_fallback_keeps_the_api_detail() -> None:
    detail = "The crawler hit an internal error (apikey=KEY123)"
    outcome = outcome_for(
        CrawlStatus.FAILED, RunError(code=CrawlErrorCode.INTERNAL_ERROR, detail=detail)
    )
    check("unknown code fails", outcome.delivery, Delivery.FAIL)
    check("detail is passed through unreworded", outcome.message, detail)
    check(
        "the credential is redacted",
        redact(outcome.message, "KEY123"),
        "The crawler hit an internal error (apikey=***)",
    )

    bare = outcome_for(CrawlStatus.FAILED, None)
    check("no detail falls back to the status", bare.delivery, Delivery.FAIL)
    check("the status is named", "failed" in bare.message, True)


def test_redact() -> None:
    check("empty key changes nothing", redact("plain text", ""), "plain text")
    check("every occurrence", redact("k=KEY and KEY", "KEY"), "k=*** and ***")


# --- what gets delivered -------------------------------------------------


def test_disposition() -> None:
    partial = Outcome(Delivery.DELIVER_PARTIAL, "credits ran out")
    failed = Outcome(Delivery.FAIL, "the start URL could not be read")
    done = Outcome(Delivery.DELIVER, "")

    check("complete crawl with pages", disposition_for(done, 3), (Disposition.DELIVER, ""))
    check(
        "complete crawl with no page is not an error",
        disposition_for(done, 0),
        (Disposition.WARN, EMPTY_CRAWL_WARNING),
    )
    check(
        "the empty-crawl warning blames the patterns",
        "patterns" in EMPTY_CRAWL_WARNING,
        True,
    )
    check(
        "short import with pages is delivered with a warning",
        disposition_for(partial, 2),
        (Disposition.WARN, "credits ran out"),
    )
    check(
        "short import with no page is only its reason",
        disposition_for(partial, 0),
        (Disposition.RAISE, "credits ran out"),
    )
    check(
        "a failure is raised whatever was collected",
        disposition_for(failed, 5)[0],
        Disposition.RAISE,
    )


# --- the two passes ------------------------------------------------------
# Production crawl c_01M9DSD4BWW4W6BMFP1EAQQSQZ: the first read returned four
# URLs, all pending, with a cursor; reading that cursor returned nothing and a
# null cursor; re-reading from the start returned the same four, all fetched.
# An implementation that keeps one cursor across both passes collects from a
# spent cursor and imports zero pages.

URLS = [
    "https://example.com/docs/one",
    "https://example.com/docs/two",
    "https://example.com/docs/three",
]
MARKDOWN = {url: f"# Page {index}\n\nBody of {url}" for index, url in enumerate(URLS)}


@dataclass
class _Coverage:
    items_found: int
    pages_fetched: int


@dataclass
class _Result:
    url: str
    content_status: ContentStatus
    content_url: str | None = None


@dataclass
class _CrawlPage:
    status: CrawlStatus
    results: list[_Result]
    next_cursor: str | None
    coverage: _Coverage
    error: RunError | None = None


@dataclass
class ContentLagsCursorClient:
    """A crawl whose content arrives behind the cursor that passed its URL."""

    cursors: list[str | None] = field(default_factory=list)
    cursor_spent: bool = False

    def get(
        self, crawl_id: str, *, cursor: str | None = None, limit: int | None = None
    ) -> _CrawlPage:
        self.cursors.append(cursor)
        found = len(URLS)
        if cursor is not None:
            self.cursor_spent = True
            return _CrawlPage(CrawlStatus.COMPLETED, [], None, _Coverage(found, found))
        if self.cursor_spent:
            fetched = [
                _Result(url, ContentStatus.FETCHED, f"/v1/crawls/{crawl_id}/contents/ct_{index}")
                for index, url in enumerate(URLS)
            ]
            return _CrawlPage(CrawlStatus.COMPLETED, fetched, None, _Coverage(found, found))
        pending = [_Result(url, ContentStatus.PENDING) for url in URLS]
        return _CrawlPage(CrawlStatus.RUNNING, pending, "cursor-1", _Coverage(found, 0))

    def content(self, crawl_id: str, result: _Result) -> str:
        return MARKDOWN[result.url]


def test_run_collects_content_that_was_pending_during_discovery() -> None:
    client = ContentLagsCursorClient()
    progress, run = drain(run_crawl(client, "c_01M9DSD4BWW4W6BMFP1EAQQSQZ", sleep=lambda _: None))

    check("collection re-reads from the start", client.cursors, [None, "cursor-1", None])
    check(
        "every page is imported with its content",
        run.pages,
        [Page(url=url, markdown=MARKDOWN[url]) for url in URLS],
    )
    check("a complete crawl is delivered", run.outcome.delivery, Delivery.DELIVER)
    check(
        "discovery reports per poll, then collection reports per page",
        progress,
        [Progress(3, 0), Progress(3, 3)] + [Progress(3, 3)] * len(URLS),
    )


def test_discovery_deadline_delivers_what_is_there() -> None:
    client = ContentLagsCursorClient()
    polls, discovered = drain(
        discover(client, "c_x", sleep=lambda _: None, deadline=0.0)
    )
    check("the deadline stops the polling", discovered.timed_out, True)
    check("one page was read", len(polls), 1)

    outcome = timed_out_outcome("c_x")
    check("a timeout is partial, not a failure", outcome.delivery, Delivery.DELIVER_PARTIAL)
    check("the message names the crawl", "c_x" in outcome.message, True)


@dataclass
class StoppableClient(ContentLagsCursorClient):
    """A crawl whose pages become readable once it is stopped, as production's do."""

    stopped: list[str] = field(default_factory=list)
    refuse_stop: bool = False

    def stop(self, crawl_id: str) -> None:
        if self.refuse_stop:
            raise CrawlAPIError(409, None, b"", retry_after=None)
        self.stopped.append(crawl_id)
        self.cursor_spent = True


def test_the_deadline_stops_the_crawl() -> None:
    client = StoppableClient()
    _, run = drain(run_crawl(client, "c_x", sleep=lambda _: None, deadline=0.0))

    check("the crawl is stopped, so it bills no further pages", client.stopped, ["c_x"])
    check("the pages reached by then are still delivered", len(run.pages), len(URLS))
    check("the outcome stays partial", run.outcome.delivery, Delivery.DELIVER_PARTIAL)


def test_collection_reports_progress_while_it_downloads() -> None:
    """The host closes a connection the plugin leaves silent.

    `MAX_REQUEST_TIMEOUT` is an idle limit on Dify's serverless runtime.
    Discovery reports on every poll, but collection reads a page at a time
    and used to return everything at the end, saying nothing in between. A
    crawl large enough for that gap to pass the limit was cut off.
    """
    client = ContentLagsCursorClient()
    progress, run = drain(run_crawl(client, "c_x", sleep=lambda _: None))

    check("every page delivered", len(run.pages), len(URLS))
    # Two reads during discovery, then one report per page collected.
    check("collection is never silent", len(progress) >= 2 + len(URLS), True)


@dataclass
class HeavyPageClient(ContentLagsCursorClient):
    """Pages large enough that the delivery budget stops the collection."""

    page_bytes: int = MAX_DELIVERY_BYTES // 3

    def content(self, crawl_id: str, result: _Result) -> str:
        return "x" * self.page_bytes


def test_delivery_cost_counts_the_escaped_form() -> None:
    """Markdown is mostly newlines and quotes, and each costs two bytes
    once escaped. Counting characters would miss that, and the budget is
    there to keep one line under what the host will read."""
    plain = delivery_cost("https://example.com/", "abcdefghij")
    escaped = delivery_cost("https://example.com/", '"\n"\n"\n"\n"')
    # '"https://example.com/"' is 22 bytes, '"abcdefghij"' is 12.
    check("a page costs its JSON, plus the fixed fields", plain, 22 + 12 + PAGE_FIELD_OVERHEAD_FOR_TEST)
    check("ten escaped ones cost more", escaped > plain, True)


def test_a_crawl_too_large_to_deliver_is_refused() -> None:
    """Everything kept goes out in one message, and the host caps the line.

    Delivering a prefix would import cleanly and read as the whole site, so
    the knowledge base would answer for pages it never saw. The refusal
    carries the count that makes the next run work.
    """
    client = HeavyPageClient()
    _, run = drain(run_crawl(client, "c_x", sleep=lambda _: None))

    check("nothing is delivered", run.outcome.delivery, Delivery.FAIL)
    check("the message names how many fit", "about 2 of this site's pages" in run.outcome.message, True)
    action, message = disposition_for(run.outcome, len(run.pages))
    check("the host is told, not handed a short import", action, Disposition.RAISE)
    check("the reason travels with it", "Set the maximum number of pages" in message, True)


def test_a_crawl_within_the_budget_is_untouched() -> None:
    client = ContentLagsCursorClient()
    _, run = drain(run_crawl(client, "c_x", sleep=lambda _: None))

    check("every page is delivered", len(run.pages), len(URLS))
    check("the budget does not interfere", run.outcome.delivery, Delivery.DELIVER)


def test_a_single_page_over_the_budget_says_so() -> None:
    outcome = over_budget_outcome(0)
    check("the first page alone is named", "first page alone" in outcome.message, True)
    check("and it is still a refusal", outcome.delivery, Delivery.FAIL)


def test_a_refused_stop_still_finishes_the_import() -> None:
    client = StoppableClient(refuse_stop=True)
    _, run = drain(run_crawl(client, "c_x", sleep=lambda _: None, deadline=0.0))

    check("a stop the API refuses does not end the run", run.outcome.delivery, Delivery.DELIVER_PARTIAL)
    check("the message still names the crawl", "c_x" in run.outcome.message, True)


# --- the ways out of an import -------------------------------------------
# Every exit calls `stop_quietly`, so a crawl the host walked away from stops
# billing for pages nobody will read. These pin that it is called on each way
# out, and that it cannot itself raise on the way.


class _TransportFailure(Exception):
    """Stands in for `httpx.ConnectError`.

    The SDK raises `CrawlAPIError` for a response it received. A connection
    that never got one fails with the underlying `httpx` error instead, which
    is an ordinary exception and not a `CrawlAPIError`.
    """


@dataclass
class _RefusingStopClient:
    failure: BaseException
    attempts: int = 0

    def stop(self, crawl_id: str) -> None:
        self.attempts += 1
        raise self.failure


def test_stop_quietly_swallows_a_network_failure() -> None:
    client = _RefusingStopClient(_TransportFailure("connection refused"))
    escaped: BaseException | None = None
    try:
        stop_quietly(client, "c_x")
    except BaseException as error:  # noqa: BLE001 - whether one escapes is the check
        escaped = error

    check("a transport failure does not escape stop_quietly", escaped, None)
    check("the stop was attempted", client.attempts, 1)


class _ExitPathClient(ContentLagsCursorClient):
    """Reports progress once, then fails or waits, as the check asks."""

    def __init__(self, fail_with: BaseException | None = None) -> None:
        super().__init__()
        self.fail_with = fail_with
        self.stops: list[str] = []

    def __enter__(self) -> "_ExitPathClient":
        return self

    def __exit__(self, *exception: Any) -> bool:
        return False

    def create(self, **body: Any) -> _Crawl:
        return _Crawl("c_exit")

    def get(
        self, crawl_id: str, *, cursor: str | None = None, limit: int | None = None
    ) -> _CrawlPage:
        if self.fail_with is not None:
            raise self.fail_with
        return super().get(crawl_id, cursor=cursor, limit=limit)

    def stop(self, crawl_id: str) -> None:
        self.stops.append(crawl_id)


class _Runtime:
    def __init__(self, api_key: str) -> None:
        self.credentials = {"api_key": api_key}


def _wired_to(client: _ExitPathClient) -> ZenrowsCrawlDatasource:
    """The datasource, talking to `client` instead of the real SDK."""
    source = ZenrowsCrawlDatasource()
    source.runtime = _Runtime("zr_test_key")
    crawl_module.ZenRowsCrawlClient = lambda api_key, **kwargs: client
    return source


def test_an_api_error_mid_discovery_stops_the_crawl() -> None:
    client = _ExitPathClient(fail_with=CrawlAPIError(500, code="internal_error"))
    original = crawl_module.ZenRowsCrawlClient
    reported = ""
    try:
        source = _wired_to(client)
        try:
            drain(source._get_website_crawl({"url": "https://example.com/"}))
        except ValueError as error:
            reported = str(error)
    finally:
        crawl_module.ZenRowsCrawlClient = original

    check("the crawl is stopped once", client.stops, ["c_exit"])
    check("the API's own message reaches the host", "internal_error" in reported, True)


def test_closing_the_generator_stops_the_crawl() -> None:
    client = _ExitPathClient()
    original = crawl_module.ZenRowsCrawlClient
    try:
        source = _wired_to(client)
        pages = source._get_website_crawl({"url": "https://example.com/"})
        next(pages)
        pages.close()
    finally:
        crawl_module.ZenRowsCrawlClient = original

    check("cancelling the import stops the crawl once", client.stops, ["c_exit"])


# --- starting the crawl --------------------------------------------------


class _Crawl:
    def __init__(self, crawl_id: str) -> None:
        self.crawl_id = crawl_id


@dataclass
class CapacityClient:
    """Answers 429 `too_many_crawls` for the first `refusals` creates."""

    refusals: int = 1
    retry_after: float | None = 2.5
    code: str = "too_many_crawls"
    bodies: list[dict[str, Any]] = field(default_factory=list)

    def create(self, **kwargs: Any) -> _Crawl:
        self.bodies.append(kwargs)
        if len(self.bodies) <= self.refusals:
            raise CrawlAPIError(429, code=self.code, retry_after=self.retry_after)
        return _Crawl("c_started")


def test_create_retries_once_when_the_account_is_at_its_limit() -> None:
    slept: list[float] = []
    client = CapacityClient()
    crawl = create_crawl(client, {"url": "https://example.com/"}, sleep=slept.append)

    check("the crawl starts on the retry", crawl.crawl_id, "c_started")
    check("it waits what the server asked", slept, [2.5])
    check("it tries twice", len(client.bodies), 2)
    check(
        "the retry carries the same idempotency key",
        client.bodies[0]["idempotency_key"] == client.bodies[1]["idempotency_key"],
        True,
    )

    for label, retry_after, expected in [
        ("missing", None, RETRY_AFTER_FALLBACK_SECONDS),
        ("negative", -1.0, RETRY_AFTER_FALLBACK_SECONDS),
        ("huge", 86400.0, MAX_RETRY_AFTER_SECONDS),
    ]:
        waits: list[float] = []
        create_crawl(
            CapacityClient(retry_after=retry_after),
            {"url": "https://example.com/"},
            sleep=waits.append,
        )
        check(f"retry-after {label}", waits, [expected])


def test_create_raises_on_a_second_refusal() -> None:
    for label, client in [
        ("twice refused", CapacityClient(refusals=2)),
        ("another 429 code", CapacityClient(refusals=2, code="rate_limited")),
    ]:
        raised = ""
        try:
            create_crawl(client, {"url": "https://example.com/"}, sleep=lambda _: None)
        except CrawlAPIError as error:
            raised = str(error)
        check(f"{label} propagates", raised.startswith("429"), True)

    unrelated = CapacityClient(refusals=2, code="rate_limited")
    try:
        create_crawl(unrelated, {"url": "https://example.com/"}, sleep=lambda _: None)
    except CrawlAPIError:
        pass
    check("a 429 that is not a capacity limit is not retried", len(unrelated.bodies), 1)


def main() -> int:
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
    if FAILURES:
        print(f"{len(FAILURES)} failure(s):\n")
        for failure in FAILURES:
            print(f"  {failure}\n")
        return 1
    print(f"all checks passed ({len(tests)} groups)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
