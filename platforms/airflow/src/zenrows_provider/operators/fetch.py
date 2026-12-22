"""Retrieve one page through Zenrows."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Literal

from airflow.sdk import BaseOperator

from zenrows_provider.hooks.zenrows import ZenrowsHook

if TYPE_CHECKING:
    from airflow.sdk import Context

__all__ = ["ZenrowsFetchOperator"]

ZENROWS_COLOR = "#2f6df6"


class ZenrowsFetchOperator(BaseOperator):
    """Fetch one URL and return its body.

    Every parameter defaults to ``None`` and an unset one is not sent, so the
    server's defaults stay the server's. That is load-bearing rather than tidy:
    ``mode="auto"`` and an explicit ``js_render=False`` together answer 400, so a
    client-side default of ``False`` would make Adaptive Stealth Mode unusable.

    :param url: the page to retrieve. Templated.
    :param mode: ``auto`` for Adaptive Stealth Mode, which manages ``js_render``
        and ``premium_proxy`` itself and refuses to be given either.
    :param response_type: convert the page to ``markdown``, ``plaintext`` or
        ``pdf`` before returning it. ``pdf`` needs ``js_render``.
    :param allowed_status_codes: keep the page when the site answers with one of
        these, for example ``"404,410"``. The result carries the site's own
        status in ``target_status_code``.
    :param zenrows_params: any other Fetch parameter, sent as given. A named
        argument wins over the same key here.
    :param zenrows_conn_id: the Zenrows connection to use.
    """

    template_fields: Sequence[str] = ("url", "js_instructions", "wait_for", "zenrows_params")
    template_fields_renderers = {"js_instructions": "json", "zenrows_params": "json"}
    ui_color = ZENROWS_COLOR

    def __init__(
        self,
        *,
        url: str,
        mode: Literal["auto"] | None = None,
        js_render: bool | None = None,
        js_instructions: str | list[dict[str, Any]] | None = None,
        premium_proxy: bool | None = None,
        proxy_country: str | None = None,
        response_type: Literal["markdown", "plaintext", "pdf"] | None = None,
        wait_for: str | None = None,
        wait: int | None = None,
        block_resources: str | None = None,
        json_response: bool | None = None,
        outputs: str | None = None,
        session_id: int | None = None,
        allowed_status_codes: str | None = None,
        zenrows_params: Mapping[str, Any] | None = None,
        zenrows_conn_id: str = ZenrowsHook.default_conn_name,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.url = url
        self.mode = mode
        self.js_render = js_render
        self.js_instructions = js_instructions
        self.premium_proxy = premium_proxy
        self.proxy_country = proxy_country
        self.response_type = response_type
        self.wait_for = wait_for
        self.wait = wait
        self.block_resources = block_resources
        self.json_response = json_response
        self.outputs = outputs
        self.session_id = session_id
        self.allowed_status_codes = allowed_status_codes
        self.zenrows_params = zenrows_params
        self.zenrows_conn_id = zenrows_conn_id

    def _params(self) -> dict[str, Any]:
        named = {
            "mode": self.mode,
            "js_render": self.js_render,
            "js_instructions": self.js_instructions,
            "premium_proxy": self.premium_proxy,
            "proxy_country": self.proxy_country,
            "response_type": self.response_type,
            "wait_for": self.wait_for,
            "wait": self.wait,
            "block_resources": self.block_resources,
            "json_response": self.json_response,
            "outputs": self.outputs,
            "session_id": self.session_id,
            "allowed_status_codes": self.allowed_status_codes,
        }
        return {**dict(self.zenrows_params or {}), **{k: v for k, v in named.items() if v is not None}}

    def execute(self, context: Context) -> dict[str, Any]:
        page = ZenrowsHook(self.zenrows_conn_id).fetch(self.url, self._params())
        self.log.info("Fetched %s: HTTP %s, %s bytes", self.url, page.status_code, len(page.content))
        # Its own key as well as the return value, so a support ticket can quote
        # the request id without unpacking an XCom.
        context["ti"].xcom_push(key="zenrows_request_id", value=page.request_id)
        return page.to_xcom()
