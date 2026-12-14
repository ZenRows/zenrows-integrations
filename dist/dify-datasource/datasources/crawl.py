"""Import a site into a Dify knowledge base with the Zenrows Crawl API.

A crawl is a job: `create` answers at once and the crawl's URLs grow as
pages finish. This module therefore makes two passes over the same crawl.
`discover` follows `next_cursor` to its end, which is how the crawl says it
has stopped finding URLs. `collect` then re-reads the results from the
start, without a cursor, and fetches the Markdown of every URL whose page
has arrived.

The two passes cannot be folded into one cursor loop. The cursor tracks URL
discovery, not content readiness, and a page's content lands against a URL
the cursor has already passed. Crawl `c_01M9DSD4BWW4W6BMFP1EAQQSQZ` showed
it: the first read returned four URLs, all `pending`; the cursored read
returned nothing and a null cursor; the cursorless re-read returned the same
four, all `fetched`. A single loop imports zero pages.
"""

import json
import logging
import re
import time
import uuid
from collections.abc import Callable, Generator, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any
from urllib.parse import unquote, urlsplit

from dify_plugin.entities.datasource import (
    WebSiteInfo,
    WebSiteInfoDetail,
    WebsiteCrawlMessage,
)
from dify_plugin.interfaces.datasource.website import WebsiteCrawlDatasource
from zenrows import ZenRowsCrawlClient
from zenrows.crawl.errors import CrawlAPIError
from zenrows.crawl.models import (
    ContentStatus,
    Crawl,
    CrawlErrorCode,
    CrawlStatus,
    CrawlWithResults,
    RunError,
)

_log = logging.getLogger(__name__)

OUTPUT_FORMAT = "markdown"
DEFAULT_MAX_PAGES = 10

POLL_SECONDS = 3.0
DISCOVERY_DEADLINE_SECONDS = 1800.0

TOO_MANY_CRAWLS = "too_many_crawls"
RETRY_AFTER_FALLBACK_SECONDS = 5.0
MAX_RETRY_AFTER_SECONDS = 60.0

MIN_DESCRIPTION_CHARS = 40
MAX_DESCRIPTION_CHARS = 200

EMPTY_CRAWL_WARNING = (
    "The crawl finished without keeping any page. The include and exclude "
    "patterns are the usual cause: when no URL matches them, the crawl ends "
    "normally with nothing to import."
)


# ----- parameters -----


def split_patterns(value: object) -> list[str]:
    """The comma-separated patterns in a form field, as a list.

    Empty for anything that is not a string with content, and never a list
    holding an empty pattern: an empty include pattern would match nothing
    and an empty exclude pattern would reject every URL.
    """
    if not isinstance(value, str):
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def _as_int(value: object) -> int | None:
    """A form number as an int, or None when the host left it unset.

    Dify sends numbers as strings often enough to parse rather than cast.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str) and value.strip():
        try:
            return int(float(value.strip()))
        except ValueError:
            return None
    return None


def build_create_kwargs(parameters: Mapping[str, Any]) -> dict[str, Any]:
    """The arguments for `ZenRowsCrawlClient.create`, from the form fields.

    `max_pages` bounds both the pages fetched and the URLs kept, so the
    import never returns more documents than the user asked for. A field the
    user left empty is left out of the call rather than sent as a zero value:
    the API's own defaults are what an unset field means, and an empty
    `include_patterns` is not documented as the same thing as no patterns.
    """
    max_pages = _as_int(parameters.get("max_pages")) or DEFAULT_MAX_PAGES
    kwargs: dict[str, Any] = {
        "url": str(parameters.get("url") or "").strip(),
        "max_pages": max_pages,
        "max_items": max_pages,
        "output_format": OUTPUT_FORMAT,
    }
    for name in ("include_patterns", "exclude_patterns"):
        patterns = split_patterns(parameters.get(name))
        if patterns:
            kwargs[name] = patterns
    depth = _as_int(parameters.get("max_depth"))
    if depth is not None:
        kwargs["depth"] = depth
    return kwargs


# ----- outcomes -----


class Delivery(Enum):
    DELIVER = "deliver"
    DELIVER_PARTIAL = "partial"
    FAIL = "fail"


@dataclass(frozen=True)
class Outcome:
    delivery: Delivery
    message: str


TERMINAL_OUTCOMES: dict[tuple[CrawlStatus, CrawlErrorCode | None], Outcome] = {
    (CrawlStatus.COMPLETED, None): Outcome(Delivery.DELIVER, ""),
    (CrawlStatus.STOPPED, None): Outcome(
        Delivery.DELIVER_PARTIAL,
        "The crawl was stopped before it ran out of links, so this import "
        "holds only the pages it had reached.",
    ),
    (CrawlStatus.STOPPED, CrawlErrorCode.INSUFFICIENT_CREDITS): Outcome(
        Delivery.DELIVER_PARTIAL,
        "The account ran out of credits and the crawl stopped. This import "
        "holds only the pages fetched before that.",
    ),
    (CrawlStatus.STOPPED, CrawlErrorCode.API_KEY_CAP_REACHED): Outcome(
        Delivery.DELIVER_PARTIAL,
        "This API key reached its credit cap and the crawl stopped. This "
        "import holds only the pages fetched before that.",
    ),
    (CrawlStatus.FAILED, CrawlErrorCode.SEED_UNREACHABLE): Outcome(
        Delivery.FAIL,
        "The start URL could not be read. It was blocked, came back empty, "
        "or had no link to follow.",
    ),
    (CrawlStatus.FAILED, CrawlErrorCode.NO_ITEMS_FOUND): Outcome(
        Delivery.FAIL,
        "The start page had nothing to follow. Start the crawl from a "
        "listing page that links to the pages you want.",
    ),
}


def outcome_for(status: CrawlStatus, error: RunError | None) -> Outcome:
    """What to do about a crawl that ended, and what to tell the user.

    An unlisted combination is a failure carrying the API's own `detail`
    unreworded, because the API knows what happened and this plugin does not.
    """
    known = TERMINAL_OUTCOMES.get((status, error.code if error else None))
    if known is not None:
        return known
    detail = error.detail if error else ""
    if detail:
        return Outcome(Delivery.FAIL, detail)
    return Outcome(Delivery.FAIL, f"The crawl ended {status.value} with nothing to import.")


def over_budget_outcome(kept: int) -> Outcome:
    """Why an import that the host cannot carry is refused rather than cut.

    Everything a crawl keeps is delivered in one message, and the host reads
    it as one line it has a maximum size for. A short import would import
    cleanly and read as the whole site, so the knowledge base would answer
    for pages it never saw. The count is measured on this site's own pages,
    so running again with it imports everything that will fit.
    """
    if kept == 0:
        return Outcome(
            Delivery.FAIL,
            "The first page alone is larger than Dify accepts in one import. "
            "Exclude it, or start the crawl somewhere else.",
        )
    return Outcome(
        Delivery.FAIL,
        f"This crawl returned more content than Dify accepts in one import. "
        f"It fits about {kept} of this site's pages. Set the maximum number "
        f"of pages to {kept} or fewer, or narrow the include patterns, and "
        f"run it again.",
    )


def timed_out_outcome(crawl_id: str) -> Outcome:
    minutes = int(DISCOVERY_DEADLINE_SECONDS // 60)
    return Outcome(
        Delivery.DELIVER_PARTIAL,
        f"Crawl {crawl_id} was still running after {minutes} minutes, so it "
        "was stopped. This import holds the pages it had reached by then.",
    )


class Disposition(Enum):
    DELIVER = "deliver"
    WARN = "warn"
    RAISE = "raise"


def disposition_for(outcome: Outcome, page_count: int) -> tuple[Disposition, str]:
    """What the host should be handed, and the message that goes with it.

    A short import is worth delivering with a warning, but a short import of
    nothing is only its reason, so it is raised instead. A complete crawl
    that kept no page is not an error at all: patterns that match nothing
    end a crawl normally.
    """
    if outcome.delivery is Delivery.FAIL:
        return Disposition.RAISE, outcome.message
    if outcome.delivery is Delivery.DELIVER_PARTIAL:
        if page_count == 0:
            return Disposition.RAISE, outcome.message
        return Disposition.WARN, outcome.message
    if page_count == 0:
        return Disposition.WARN, EMPTY_CRAWL_WARNING
    return Disposition.DELIVER, ""


def redact(text: str, api_key: str) -> str:
    """`text` with the credential replaced wherever it appears."""
    if not api_key:
        return text
    return text.replace(api_key, "***")


# ----- running the crawl -----


@dataclass(frozen=True)
class Progress:
    total: int
    completed: int


# The host reads each message a plugin writes as one line, with a scanner
# whose buffer defaults to 5 MiB (`PLUGIN_RUNTIME_MAX_BUFFER_SIZE`). A longer
# line kills the plugin mid-import, and the plugin cannot read that setting:
# a plugin subprocess inherits an explicit allowlist of environment variables
# and this is not one of them. So the import stops under the default instead.
#
# Measured against this host: 4.56 MiB of pages was delivered, and a larger
# payload killed the plugin. The margin covers the difference between the
# line measured there and the one the host's own scanner reads, which wraps
# the same pages differently.
MAX_DELIVERY_BYTES = 4_718_592

# What a page costs beyond its URL and its Markdown: the field names, the
# separators, and `title` and `description`, which are derived from the
# Markdown and bounded by `summarize`.
PAGE_FIELD_OVERHEAD = 512


def delivery_cost(url: str, markdown: str) -> int:
    """Bytes a page adds to the one line the host has to read.

    Measured as the JSON it becomes, not as its length: Markdown is full of
    newlines and quotes, and each one costs two bytes once escaped. Against
    three crawls between 0.44 and 4.56 MiB this ran 0.5% over the real line,
    which is the side a budget should err on.
    """
    return len(json.dumps(url)) + len(json.dumps(markdown)) + PAGE_FIELD_OVERHEAD


@dataclass(frozen=True)
class Page:
    url: str
    markdown: str


@dataclass(frozen=True)
class Collected:
    pages: list[Page]
    # True when the delivery budget stopped the collection early. The pages
    # gathered so far are kept, so the message can say how many fit.
    over_budget: bool


@dataclass(frozen=True)
class Discovered:
    crawl: CrawlWithResults
    progress: Progress
    timed_out: bool


@dataclass(frozen=True)
class CrawlRun:
    pages: list[Page]
    outcome: Outcome
    progress: Progress


def _progress(crawl: CrawlWithResults) -> Progress:
    return Progress(total=crawl.coverage.items_found, completed=crawl.coverage.pages_fetched)


def _retry_wait(retry_after: float | None) -> float:
    """Seconds to wait before the one retry of a crawl the account cannot
    start yet, bounded so a large server value cannot hang the import."""
    if retry_after is None or retry_after < 0:
        return RETRY_AFTER_FALLBACK_SECONDS
    return min(retry_after, MAX_RETRY_AFTER_SECONDS)


def _is_too_many_crawls(error: CrawlAPIError) -> bool:
    return error.status_code == 429 and error.code == TOO_MANY_CRAWLS


def create_crawl(
    client: ZenRowsCrawlClient,
    kwargs: Mapping[str, Any],
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> Crawl:
    """Start the crawl, retrying once when the account is at its limit of
    concurrent jobs.

    The idempotency key is reused on the retry, so a crawl the first request
    did start is returned rather than started a second time.
    """
    body = dict(kwargs)
    body.setdefault("idempotency_key", str(uuid.uuid4()))
    try:
        return client.create(**body)
    except CrawlAPIError as error:
        if not _is_too_many_crawls(error):
            raise
        sleep(_retry_wait(error.retry_after))
        return client.create(**body)


def discover(
    client: ZenRowsCrawlClient,
    crawl_id: str,
    *,
    sleep: Callable[[float], None] = time.sleep,
    deadline: float = DISCOVERY_DEADLINE_SECONDS,
    poll_seconds: float = POLL_SECONDS,
) -> Generator[Progress, None, Discovered]:
    """Follow the crawl's cursor until it runs out, yielding its progress.

    The pages read here are deliberately not mined for content: a URL the
    cursor has passed can still be `pending`. Returns the last page read,
    marked `timed_out` when the deadline cut the polling short.
    """
    expires_at = time.monotonic() + deadline
    crawl = client.get(crawl_id, cursor=None)
    while True:
        progress = _progress(crawl)
        yield progress
        if crawl.next_cursor is None:
            return Discovered(crawl=crawl, progress=progress, timed_out=False)
        if time.monotonic() >= expires_at:
            return Discovered(crawl=crawl, progress=progress, timed_out=True)
        if not crawl.results:
            sleep(poll_seconds)
        crawl = client.get(crawl_id, cursor=crawl.next_cursor)


def collect(
    client: ZenRowsCrawlClient, crawl_id: str, progress: Progress
) -> Generator[Progress, None, Collected]:
    """Every kept URL whose page has arrived, with its Markdown.

    Starts from the first result with no cursor, so it sees the URLs
    `discover` passed while their content was still pending.

    Yields after every page. The numbers do not move: the crawl has ended,
    so its counts are final, and `progress` is what discovery last reported.
    The yield is what matters. `MAX_REQUEST_TIMEOUT` is an idle limit on
    Dify's serverless runtime, which closes a connection the plugin has left
    silent, and reading a page at a time makes this the longest phase of the
    import. Each message resets that clock.
    """
    pages: list[Page] = []
    spent = 0
    skipped = 0
    cursor: str | None = None
    while True:
        crawl = client.get(crawl_id, cursor=cursor)
        for result in crawl.results:
            if result.content_status is ContentStatus.FETCHED:
                markdown = client.content(crawl_id, result)
                spent += delivery_cost(result.url, markdown)
                if spent > MAX_DELIVERY_BYTES:
                    # Everything gathered goes out in one message, so the page
                    # that crosses the budget cannot be delivered and neither
                    # can any after it. Stop here and let the outcome say how
                    # many fit, which is the number the user needs.
                    return Collected(pages=pages, over_budget=True)
                pages.append(Page(url=result.url, markdown=markdown))
            else:
                skipped += 1
            yield progress
        if not crawl.results or crawl.next_cursor is None:
            if skipped:
                # Dify shows the shortfall as a smaller completed count and
                # nothing else, so the reason only exists here.
                _log.warning(
                    "crawl %s: %d of %d kept URLs had no page to import",
                    crawl_id,
                    skipped,
                    skipped + len(pages),
                )
            return Collected(pages=pages, over_budget=False)
        cursor = crawl.next_cursor


def stop_quietly(client: ZenRowsCrawlClient, crawl_id: str) -> None:
    """Stop a crawl we are walking away from, and carry on if that fails.

    A crawl left running keeps fetching and billing pages that no import will
    ever deliver. Stop is idempotent, and one that already ended answers as it
    ended, so this is safe to call on any path out.

    Every failure is swallowed, not only `CrawlAPIError`: the SDK raises that
    for a response it received, while a connection that never got one surfaces
    as the underlying `httpx` error. Letting one out of here would replace the
    exception the caller is already carrying out, including the `GeneratorExit`
    Dify sends when it cancels an import.
    """
    try:
        client.stop(crawl_id)
    except Exception as error:
        _log.warning("could not stop crawl %s: %s", crawl_id, error)


def run_crawl(
    client: ZenRowsCrawlClient,
    crawl_id: str,
    *,
    sleep: Callable[[float], None] = time.sleep,
    deadline: float = DISCOVERY_DEADLINE_SECONDS,
) -> Generator[Progress, None, CrawlRun]:
    """Discover every URL, then collect the pages, yielding progress."""
    discovered = yield from discover(client, crawl_id, sleep=sleep, deadline=deadline)
    if discovered.timed_out:
        stop_quietly(client, crawl_id)
    collected = yield from collect(client, crawl_id, discovered.progress)
    if collected.over_budget:
        # Refusing beats delivering a prefix: the budget says nothing about
        # what the user wanted, only about what fits in one message.
        outcome = over_budget_outcome(len(collected.pages))
    elif discovered.timed_out:
        outcome = timed_out_outcome(crawl_id)
    else:
        outcome = outcome_for(discovered.crawl.status, discovered.crawl.error)
    return CrawlRun(
        pages=collected.pages, outcome=outcome, progress=discovered.progress
    )


# ----- titles and descriptions -----

# Matched as a prefix against the cleaned line, never as a substring: a page
# genuinely titled "Sign in with OAuth" or "Cookie policy explained" has to
# survive, and only a line that opens with boilerplate is boilerplate.
CHROME_PREFIXES = (
    "skip to ",
    "skip navigation",
    "back to top",
    "on this page",
    "table of contents",
    "edit this page",
    "was this page helpful",
    "responses are generated",
    "copyright ©",
    "all rights reserved",
    "cookie policy",
    "accept all cookies",
)

_HEADING = re.compile(r"^(#{1,2})\s+(.*?)\s*#*$")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MARKERS = re.compile(r"[*`]")
_ONLY_LINK = re.compile(r"\[[^\]]*\]\([^)]*\)[.,;:]?")
_ORDERED_ITEM = re.compile(r"^\d+[.)]\s")
_EXTENSION = re.compile(r"\.[a-z0-9]{1,5}$", re.IGNORECASE)


def _plain(text: str) -> str:
    """One line of Markdown as the sentence a reader would see."""
    text = _IMAGE.sub("", text)
    text = _LINK.sub(r"\1", text)
    text = _MARKERS.sub("", text)
    return " ".join(text.split())


def _is_chrome(text: str) -> bool:
    key = _plain(text).lower().strip(" #>-_'\"().,:;!?")
    return any(key.startswith(prefix) for prefix in CHROME_PREFIXES)


def _outside_code(lines: list[str], start: int = 0) -> Generator[tuple[int, str], None, None]:
    """Yield each line's index and stripped text, fenced code blocks left out.

    Fences are tracked from the first line whatever `start` is, so a start
    inside a code block cannot leak the block's contents.
    """
    fence = ""
    for index, raw in enumerate(lines):
        line = raw.strip()
        if fence:
            if line.startswith(fence):
                fence = ""
            continue
        if line.startswith("```") or line.startswith("~~~"):
            fence = line[:3]
            continue
        if index >= start:
            yield index, line


def _title_from_headings(lines: list[str]) -> tuple[str, int]:
    for index, line in _outside_code(lines):
        match = _HEADING.match(line)
        if not match:
            continue
        text = _plain(match.group(2))
        if text and not _is_chrome(text):
            return text, index
    return "", -1


def _deslug(segment: str) -> str:
    name = _EXTENSION.sub("", unquote(segment))
    words = " ".join(re.sub(r"[-_]+", " ", name).split())
    return words[:1].upper() + words[1:]


def _title_from_url(url: str) -> str:
    parts = urlsplit(url)
    segments = [segment for segment in parts.path.split("/") if segment]
    if segments:
        title = _deslug(segments[-1])
        if title:
            return title
    return parts.netloc or url


def _trim(text: str) -> str:
    if len(text) <= MAX_DESCRIPTION_CHARS:
        return text
    cut = text[:MAX_DESCRIPTION_CHARS]
    space = cut.rfind(" ")
    if space > 0:
        cut = cut[:space]
    return cut.rstrip(" ,;:.") + "…"


def _description_after(lines: list[str], start: int) -> str:
    for _, line in _outside_code(lines, start):
        if not line or line.startswith(("#", "|", "![", ">")):
            continue
        if line.startswith(("- ", "* ", "+ ")) or _ORDERED_ITEM.match(line):
            continue
        if _ONLY_LINK.fullmatch(line):
            continue
        text = _plain(line)
        if len(text) < MIN_DESCRIPTION_CHARS or _is_chrome(text):
            continue
        return _trim(text)
    return ""


def summarize(markdown: str, url: str) -> tuple[str, str]:
    """A title and a one-line description for a crawled page.

    Taking the first heading and the first paragraph is what the obvious
    implementation does, and on a real documentation page that yields "Skip
    to main content" and "Responses are generated using AI and may contain
    mistakes." Both are navigation and disclaimer text the whole site
    repeats, so the knowledge base fills with documents nobody can tell
    apart. Boilerplate is skipped instead, and a page with no heading worth
    having is named after its URL.
    """
    lines = markdown.splitlines()
    title, heading_at = _title_from_headings(lines)
    if not title:
        title = _title_from_url(url)
    return title, _description_after(lines, heading_at + 1)


# ----- the datasource -----


class ZenrowsCrawlDatasource(WebsiteCrawlDatasource):
    def _get_website_crawl(
        self, datasource_parameters: Mapping[str, Any]
    ) -> Generator[WebsiteCrawlMessage, None, None]:
        api_key = str(self.runtime.credentials.get("api_key") or "").strip()
        if not api_key:
            raise ValueError("An API key is required. You can find yours in the Zenrows dashboard.")

        kwargs = build_create_kwargs(datasource_parameters)
        if not kwargs["url"]:
            raise ValueError("A start URL is required.")

        with ZenRowsCrawlClient(api_key) as client:
            try:
                crawl = create_crawl(client, kwargs)
            except CrawlAPIError as error:
                raise ValueError(redact(str(error), api_key)) from error

            try:
                run = yield from self._progress_messages(client, crawl.crawl_id)
            except CrawlAPIError as error:
                stop_quietly(client, crawl.crawl_id)
                raise ValueError(redact(str(error), api_key)) from error
            except BaseException:
                # Dify closing the generator arrives as GeneratorExit, and the
                # crawl would otherwise run on. Everything else gets the same
                # treatment on its way out.
                stop_quietly(client, crawl.crawl_id)
                raise

            details: list[WebSiteInfoDetail] = []
            for page in run.pages:
                title, description = summarize(page.markdown, page.url)
                details.append(
                    WebSiteInfoDetail(
                        source_url=page.url,
                        content=page.markdown,
                        title=title,
                        description=description,
                    )
                )

        action, message = disposition_for(run.outcome, len(details))
        message = redact(message, api_key)
        if action is Disposition.RAISE:
            raise ValueError(message)
        if action is Disposition.WARN:
            _log.warning(message)

        yield self.create_crawl_message(
            WebSiteInfo(
                status="completed",
                web_info_list=details,
                total=max(run.progress.total, len(details)),
                completed=len(details),
            )
        )

    def _progress_messages(
        self, client: ZenRowsCrawlClient, crawl_id: str
    ) -> Generator[WebsiteCrawlMessage, None, CrawlRun]:
        """Relay the crawl's progress to the host and return what it kept."""
        stream = run_crawl(client, crawl_id)
        while True:
            try:
                progress = next(stream)
            except StopIteration as done:
                return done.value
            yield self.create_crawl_message(
                WebSiteInfo(
                    status="processing",
                    web_info_list=[],
                    total=progress.total,
                    completed=progress.completed,
                )
            )
