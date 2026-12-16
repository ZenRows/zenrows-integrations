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
                    "placeholders": {"host": "https://api.zenrows.com"},
                },
                "conn-fields": {
                    # A placeholder on a custom field never surfaces: the manager
                    # renames it and only looks one up for the six standard
                    # attributes. The description does surface, so it carries the
                    # default.
                    "batch_host": {
                        "label": "Batch API URL",
                        "description": "Batch runs on its own host. Leave blank for "
                        "https://async.api.zenrows.com. The path /v1 is added for you.",
                        "schema": {"type": ["string", "null"]},
                    },
                    "timeout": {
                        "label": "Timeout (s)",
                        "description": "How long one HTTP request may take. Leave blank for 180: "
                        "a Fetch request can legitimately take that long.",
                        "schema": {"type": ["integer", "null"], "default": 180},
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
