"""The two page operators against the API spec that defines them.

Their signatures are written out by hand, because a Python signature carries
types, defaults and per-parameter documentation the spec does not have, and
because a DAG author reading the operator should see what it takes. What the
spec does define is *which* parameters exist, and that is what drifts: a
parameter added to the ``fetch`` or ``extract`` slice in
``shared/endpoints.yaml`` reaches Zapier, Activepieces, Mastra and Monid
through their renderers, and would reach this host through nobody.

So the render fills both query schemas in here, and these tests fail until the
operator catches up. The failure names the parameter.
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


def _named(operator: type) -> set[str]:
    """The API parameters the operator offers as arguments of its own."""
    parameters = inspect.signature(operator.__init__).parameters.values()
    return {
        p.name
        for p in parameters
        if p.kind is not inspect.Parameter.VAR_KEYWORD and p.name not in NOT_FROM_THE_SPEC
    }


def test_the_fetch_operator_offers_exactly_the_parameters_the_spec_lists():
    assert _named(ZenrowsFetchOperator) == set(FETCH_QUERY["properties"])


def test_the_extract_operator_offers_exactly_the_parameters_the_spec_lists():
    assert _named(ZenrowsExtractOperator) == set(EXTRACT_QUERY["properties"])


def test_every_fetch_parameter_but_the_url_is_sent():
    """The url travels as the operator's subject, not as one of its parameters:
    the hook puts it in the query itself."""
    operator = ZenrowsFetchOperator(task_id="t", **{n: SENT for n in _named(ZenrowsFetchOperator)})
    assert set(operator._params()) == set(FETCH_QUERY["properties"]) - {"url"}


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
    assert sent == set(EXTRACT_QUERY["properties"]) - {"url"}
