"""The entry point Airflow discovers this package through.

It imports nothing, from Airflow or from this package. Provider discovery calls
it while ``ProvidersManager`` initialises, in every Airflow process, so anything
imported here is imported everywhere.

``package-name`` must equal the canonicalized distribution name. It is not in
the runtime schema's required list, but discovery hard-requires it and a
mismatch raises an uncaught error that aborts discovery for every provider in
the process, not only this one.
"""

from __future__ import annotations

from typing import Any


def _server_parts(server: str) -> tuple[str, str]:
    """A server URL from the API spec, split the way a connection holds it: the
    host on its own, and the version prefix the hook adds back.

    The hook has the same four lines. They are not shared because this module
    imports nothing at all, not even from this package: provider discovery runs
    it in every Airflow process, so whatever it imports is imported everywhere.
    """
    scheme, _, rest = server.partition("://")
    host, _, path = rest.partition("/")
    return f"{scheme}://{host}", f"/{path}".rstrip("/")


API_HOST, API_PREFIX = _server_parts("https://api.zenrows.com/v1")
BATCH_HOST, BATCH_PREFIX = _server_parts("https://async.api.zenrows.com/v1")
# shared/vars.yaml holds that wait in milliseconds; the form asks for seconds.
DEFAULT_TIMEOUT_SECONDS = 180000 // 1000
# The fact behind that default, shared with every other Zenrows client.
REQUEST_TIMEOUT_FACT = "a request can take up to 3 minutes, so wait at least 180 seconds for it, and a request cut short on the client side still runs and can still be charged"


def get_provider_info() -> dict[str, Any]:
    return {
        "package-name": "airflow-provider-zenrows",
        "name": "Zenrows",
        "description": "Operators, a hook and a trigger for the Zenrows web scraping API: "
        "Fetch, Extract, Batch and Crawl.\n",
        "connection-types": [
            {
                "connection-type": "zenrows",
                "hook-class-name": "zenrows_provider.hooks.zenrows.ZenrowsHook",
                "hook-name": "Zenrows",
                # The Airflow 3 connection form is built from these two keys. The
                # hook's get_connection_form_widgets() and
                # get_ui_field_behaviour() are never read on that path, so this
                # package does not define them.
                "ui-field-behaviour": {
                    "hidden-fields": ["login", "port", "schema", "extra"],
                    "relabeling": {"password": "API Key", "host": "API URL"},
                    "placeholders": {"host": API_HOST},
                },
                "conn-fields": {
                    # A placeholder on a custom field never surfaces: the manager
                    # renames it and only looks one up for the six standard
                    # attributes. The description does surface, so it carries the
                    # default.
                    "batch_host": {
                        "label": "Batch API URL",
                        "description": f"Batch runs on its own host. Leave blank for "
                        f"{BATCH_HOST}. The path {BATCH_PREFIX} is added for you.",
                        "schema": {"type": ["string", "null"]},
                    },
                    "timeout": {
                        "label": "Timeout (s)",
                        "description": f"How long one HTTP request may take. Leave blank for "
                        f"{DEFAULT_TIMEOUT_SECONDS}: {REQUEST_TIMEOUT_FACT}.",
                        "schema": {"type": ["integer", "null"], "default": DEFAULT_TIMEOUT_SECONDS},
                    },
                },
            }
        ],
        "triggers": [
            {
                "integration-name": "Zenrows",
                "python-modules": ["zenrows_provider.triggers.zenrows"],
            }
        ],
    }
