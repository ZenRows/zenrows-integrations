"""Return structured JSON from one page."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Literal

from airflow.sdk import BaseOperator

from zenrows_provider.hooks.zenrows import ZenrowsHook
from zenrows_provider.operators.fetch import ZENROWS_COLOR

if TYPE_CHECKING:
    from airflow.sdk import Context

__all__ = ["ZenrowsExtractOperator"]


class ZenrowsExtractOperator(BaseOperator):
    """Fetch one URL and return the fields Zenrows extracted from it.

    It is the Fetch request with extraction parameters, so it costs what the
    Fetch it runs costs and nothing more. A domain Zenrows has not prepared yet
    answers 403 ``REQS007``, which raises ``ZenrowsDomainNotPreparedError`` and
    fails the task without spending a retry, because waiting does not prepare a
    domain.

    :param extract: ``auto`` or ``native`` for the site's own field names,
        ``standard`` for a canonical schema.
    :param css_extractor: your own keys mapped to CSS selectors, instead of
        ``extract``. Templated. A dict is serialized for you.
    :param extract_fields: narrow what ``extract`` returns, dot-notated.
    """

    template_fields: Sequence[str] = ("url", "extract_fields", "css_extractor", "zenrows_params")
    template_fields_renderers = {"css_extractor": "json", "zenrows_params": "json"}
    ui_color = ZENROWS_COLOR

    def __init__(
        self,
        *,
        url: str,
        extract: Literal["auto", "native", "standard"] | None = None,
        extract_fields: str | None = None,
        css_extractor: str | Mapping[str, str] | None = None,
        mode: Literal["auto"] | None = None,
        js_render: bool | None = None,
        premium_proxy: bool | None = None,
        proxy_country: str | None = None,
        zenrows_params: Mapping[str, Any] | None = None,
        zenrows_conn_id: str = ZenrowsHook.default_conn_name,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        # At construction, so a DAG that asks for neither breaks on import rather
        # than silently running a plain Fetch at three in the morning.
        if bool(extract) == bool(css_extractor):
            raise ValueError(
                "ZenrowsExtractOperator needs exactly one of extract and css_extractor; "
                f"got extract={extract!r} and css_extractor={css_extractor!r}."
            )
        self.url = url
        self.extract = extract
        self.extract_fields = extract_fields
        self.css_extractor = css_extractor
        self.mode = mode
        self.js_render = js_render
        self.premium_proxy = premium_proxy
        self.proxy_country = proxy_country
        self.zenrows_params = zenrows_params
        self.zenrows_conn_id = zenrows_conn_id

    def _params(self) -> dict[str, Any]:
        named = {
            "extract": self.extract,
            "extract_fields": self.extract_fields,
            "css_extractor": self.css_extractor,
            "mode": self.mode,
            "js_render": self.js_render,
            "premium_proxy": self.premium_proxy,
            "proxy_country": self.proxy_country,
        }
        return {**dict(self.zenrows_params or {}), **{k: v for k, v in named.items() if v is not None}}

    def execute(self, context: Context) -> dict[str, Any]:
        page = ZenrowsHook(self.zenrows_conn_id).fetch(self.url, self._params())
        context["ti"].xcom_push(key="zenrows_request_id", value=page.request_id)
        return {"data": page.json(), "request_id": page.request_id, "credits": page.credits}
