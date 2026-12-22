"""The two page operators against the API spec that defines them.

Their signatures are written out by hand, because a Python signature carries
types, defaults and per-parameter documentation the spec does not have, and
because a DAG author reading the operator should see what it takes. What the
spec does define is *which* parameters exist, and that is what drifts: a
parameter added to the ``fetch`` or ``extract`` slice in
``shared/endpoints.yaml`` reaches Zapier, Activepieces, Mastra and Monid
through their renderers, and would reach this host through nobody.

So the render fills both query schemas in here, and these tests fail until the
operator catches up, or until ``LEFT_OUT`` says why it does not. The failure
names the parameter.
"""

from __future__ import annotations

import inspect
import json

from zenrows_provider.operators.extract import ZenrowsExtractOperator
from zenrows_provider.operators.fetch import ZenrowsFetchOperator

# Raw strings: the spec's descriptions contain backslash escapes that Python
# would read before json does.
FETCH_QUERY = json.loads(r"""{"type":"object","properties":{"url":{"type":"string","format":"uri","pattern":"^https?://","examples":["https://www.scrapingcourse.com/ecommerce/"],"description":"The URL of the page to retrieve. Only `http` and `https` URLs are accepted."},"mode":{"type":"string","enum":["auto"],"description":"Adaptive Stealth Mode. `auto` starts from the cheapest viable configuration and escalates to JavaScript rendering or premium proxies only when the target requires it. You are billed for the configuration that succeeds. It manages `js_render` and `premium_proxy` itself, so setting either alongside it answers 400 `REQS004`; `proxy_country` is allowed."},"js_render":{"type":"boolean","default":false,"description":"Render the page in a headless browser before returning it. Required for content that only exists after JavaScript runs. Not allowed with `mode=auto` (400 `REQS004`)."},"js_instructions":{"type":"string","description":"JSON array of browser instructions (click, fill, scroll, wait) executed on the page before the content is returned. Requires `js_render=true` or `mode=auto`; without either the request answers 400 `REQS004`."},"premium_proxy":{"type":"boolean","default":false,"description":"Route the request through residential IPs. Required by most protected sites. Not allowed with `mode=auto` (400 `REQS004`)."},"proxy_country":{"type":"string","pattern":"^[a-z]{2}$","examples":["us"],"description":"Two-letter country code for the exit IP. Requires `premium_proxy=true` or `mode=auto`, which then routes through premium proxies, so the request costs at least 10 credits. Alone, or with only `js_render`, the request answers 400 `REQS004`."},"response_type":{"type":"string","enum":["markdown","plaintext","pdf"],"description":"Convert the page before returning it: Markdown, plaintext or PDF. `pdf` requires `js_render=true`; without it the request answers 400 `REQS004`. Any `response_type` together with `outputs` also answers 400 `REQS004`."},"wait_for":{"type":"string","description":"CSS selector to wait for before returning. Requires js_render."},"wait":{"type":"integer","default":0,"minimum":0,"description":"Milliseconds to wait after load before returning. Requires js_render."},"block_resources":{"type":"string","description":"Comma-separated resource types to block (for example `image,media,font`). Blocking is on by default."},"json_response":{"type":"string","description":"Return a JSON envelope that also carries the network requests (XHR/fetch) the page made. Requires `js_render=true` or `mode=auto`; without either the request answers 400 `REQS004`."},"outputs":{"type":"string","description":"Comma-separated data types to pull out of the retrieved HTML (for example `emails,phone_numbers`). Not allowed with `response_type` (400 `REQS004`); with `screenshot` the request answers 200 with no image and an empty result."},"session_id":{"type":"integer","description":"Reuse the same IP across requests for up to 10 minutes. Any integer you choose identifies the session."},"original_status":{"type":"boolean","default":false,"description":"Return the target's own HTTP status code instead of the Zenrows one."},"allowed_status_codes":{"type":"string","description":"Comma-separated status codes whose body should be returned instead of raising an error, for example `404,500`."},"include":{"type":"string","x-extensible-enum":["credits"],"examples":["credits"],"description":"Comma-separated list of extra keys to return next to the page, in one JSON object. Today it takes one value, `credits`: the response becomes `{\"content\": ..., \"encoding\": ..., \"credits\": N}` (schema `IncludeCreditsResponse`). `content` is the body you get without `include`, always as a string, also when that body is JSON (`extract`, `css_extractor`, `outputs`, `json_response`), so parse it yourself. `encoding` is `utf8`, or `base64` for a binary body such as a screenshot or `response_type=pdf`. `credits` is what the call was billed, the same value as the `X-Request-Credits` header. Only a 2xx response is wrapped: errors keep `application/problem+json`. The response size limit of your plan applies to the body before it is wrapped."}},"required":["url"]}""")
EXTRACT_QUERY = json.loads(r"""{"type":"object","properties":{"url":{"type":"string","format":"uri","pattern":"^https?://","examples":["https://www.scrapingcourse.com/ecommerce/"],"description":"The URL of the page to retrieve. Only `http` and `https` URLs are accepted."},"extract":{"type":"string","enum":["auto","native","standard"],"description":"Return structured JSON extracted from the page with no selectors to write (Extract). Omit it and Extract is off. `auto` and `native` return the website's own field names; `standard` returns a canonical schema shared by every website in a vertical (real estate only for now). Extract works on any prepared domain, with any active API key (prepare a new one with `POST /extract/prepared-domains`), and is currently free on top of the Fetch cost. A domain, or a kind of page on it, that is not prepared yet answers 403 `REQS007`: see `requestExtractDomain`."},"extract_fields":{"type":"string","examples":["products.name,products.price"],"description":"Comma-separated list of the fields `extract` should return, dot-notated for fields inside a group (for example `products.name,products.price`). Omit it to receive every field."},"css_extractor":{"type":"string","examples":["{\"title\":\"h1\",\"price\":\".price\"}"],"description":"JSON object mapping output keys to CSS selectors, applied to the retrieved page."},"mode":{"type":"string","enum":["auto"],"description":"Adaptive Stealth Mode. `auto` starts from the cheapest viable configuration and escalates to JavaScript rendering or premium proxies only when the target requires it. You are billed for the configuration that succeeds. It manages `js_render` and `premium_proxy` itself, so setting either alongside it answers 400 `REQS004`; `proxy_country` is allowed."},"js_render":{"type":"boolean","default":false,"description":"Render the page in a headless browser before returning it. Required for content that only exists after JavaScript runs. Not allowed with `mode=auto` (400 `REQS004`)."},"premium_proxy":{"type":"boolean","default":false,"description":"Route the request through residential IPs. Required by most protected sites. Not allowed with `mode=auto` (400 `REQS004`)."},"proxy_country":{"type":"string","pattern":"^[a-z]{2}$","examples":["us"],"description":"Two-letter country code for the exit IP. Requires `premium_proxy=true` or `mode=auto`, which then routes through premium proxies, so the request costs at least 10 credits. Alone, or with only `js_render`, the request answers 400 `REQS004`."}},"required":["url"]}""")

# Not API parameters: the connection to use, and the escape hatch that passes
# anything through.
NOT_FROM_THE_SPEC = {"self", "zenrows_params", "zenrows_conn_id"}
# Any value that is not None, so _params() keeps it.
SENT = "x"

# Spec parameters an operator does not offer as an argument, each with why. A DAG
# can still send one through ``zenrows_params``. Leaving one out is a decision
# written here, never a parameter nobody noticed.
LEFT_OUT: dict[str, dict[str, str]] = {
    "fetch": {
        "include": "include=credits wraps the page in a JSON envelope next to the "
        "credits billed, and the operator already returns those credits from the "
        "X-Request-Credits header with the page as it came",
        "original_status": "the API would answer with the site's status, and the hook fails the "
        "task on a non-2xx, so the page would be lost; allowed_status_codes keeps it",
    },
    "extract": {},
}


def _named(operator: type) -> set[str]:
    """The API parameters the operator offers as arguments of its own."""
    parameters = inspect.signature(operator.__init__).parameters.values()
    return {
        p.name
        for p in parameters
        if p.kind is not inspect.Parameter.VAR_KEYWORD and p.name not in NOT_FROM_THE_SPEC
    }


def _offered(query: dict, slice_name: str) -> set[str]:
    return set(query["properties"]) - set(LEFT_OUT[slice_name])


def test_every_parameter_left_out_is_still_in_the_spec():
    """A reason for a parameter the spec dropped is stale, and so is the list."""
    assert set(LEFT_OUT["fetch"]) <= set(FETCH_QUERY["properties"])
    assert set(LEFT_OUT["extract"]) <= set(EXTRACT_QUERY["properties"])


def test_the_fetch_operator_offers_exactly_the_parameters_the_spec_lists():
    assert _named(ZenrowsFetchOperator) == _offered(FETCH_QUERY, "fetch")


def test_the_extract_operator_offers_exactly_the_parameters_the_spec_lists():
    assert _named(ZenrowsExtractOperator) == _offered(EXTRACT_QUERY, "extract")


def test_every_fetch_parameter_but_the_url_is_sent():
    """The url travels as the operator's subject, not as one of its parameters:
    the hook puts it in the query itself."""
    operator = ZenrowsFetchOperator(task_id="t", **{n: SENT for n in _named(ZenrowsFetchOperator)})
    assert set(operator._params()) == _offered(FETCH_QUERY, "fetch") - {"url"}


def test_every_extract_parameter_but_the_url_is_sent():
    """Twice, because the operator refuses ``extract`` and ``css_extractor``
    together, so neither call alone can cover the whole list."""
    names = _named(ZenrowsExtractOperator)
    sent: set[str] = set()
    for dropped in ("css_extractor", "extract"):
        operator = ZenrowsExtractOperator(
            task_id="t", **{n: SENT for n in names if n != dropped}
        )
        sent |= set(operator._params())
    assert sent == _offered(EXTRACT_QUERY, "extract") - {"url"}
