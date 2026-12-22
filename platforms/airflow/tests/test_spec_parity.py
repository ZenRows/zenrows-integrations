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
FETCH_QUERY = json.loads(r"""{{api:fetch query}}""")
EXTRACT_QUERY = json.loads(r"""{{api:extract query}}""")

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
