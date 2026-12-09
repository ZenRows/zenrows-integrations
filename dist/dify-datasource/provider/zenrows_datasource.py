"""Credential validation for the Zenrows Crawl datasource.

HTTP goes through `requests`, which ships with `dify_plugin`, so the plugin
adds no dependency of its own. The same library backs Dify's own Firecrawl
datasource.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import requests
from dify_plugin.errors.tool import ToolProviderCredentialValidationError
from dify_plugin.interfaces.datasource import DatasourceProvider

SUBSCRIPTION_URL = "https://api.zenrows.com/v1/subscriptions/self/details"
TIMEOUT_SECONDS = 15.0


def _redact(text: str, api_key: str) -> str:
    """`text` with the credential replaced wherever it appears.

    A private copy of the datasource's helper: the plugin's file layout is
    fixed and these two files have nowhere shared to import it from.
    """
    if not api_key:
        return text
    return text.replace(api_key, "***")


class ZenrowsDatasourceProvider(DatasourceProvider):
    def _validate_credentials(self, credentials: Mapping[str, Any]) -> None:
        """Runs when a user saves their API key.

        Verifies against the subscription-details endpoint rather than a
        crawl or a scrape: it reads the account's own billing state and
        spends no credits, so saving a credential is free.
        """
        api_key = str(credentials.get("api_key") or "").strip()
        if not api_key:
            raise ToolProviderCredentialValidationError(
                "An API key is required. You can find yours in the Zenrows dashboard."
            )

        try:
            response = requests.get(
                SUBSCRIPTION_URL, params={"apikey": api_key}, timeout=TIMEOUT_SECONDS
            )
        except requests.RequestException as error:
            raise ToolProviderCredentialValidationError(
                f"Could not reach Zenrows to verify the API key: {_redact(str(error), api_key)}"
            ) from error

        if 200 <= response.status_code < 300:
            return
        if response.status_code in (401, 403):
            raise ToolProviderCredentialValidationError(
                "Zenrows rejected this API key. Check it in the Zenrows dashboard "
                "and paste it again."
            )
        raise ToolProviderCredentialValidationError(
            f"Could not verify the API key: Zenrows answered {response.status_code}."
        )
