"""What the unit suite cannot prove: that Airflow finds the installed package.

Run inside the gate's container, against `airflow providers get --full -o json`
on stdin. The two Airflow releases this package supports print different shapes:
3.1 prints the provider-info dict itself, later ones wrap it with the
distribution's name and version. Both are accepted; what is asserted is the
content.
"""

from __future__ import annotations

import json
import os
import sys

NAME = "airflow-provider-zenrows"

entry = json.load(sys.stdin)[0]
info = entry.get("provider_info", entry)

assert info["package-name"] == NAME, info
expected_version = os.environ.get("EXPECTED_VERSION")
if "version" in entry and expected_version:
    assert entry["version"] == expected_version, entry["version"]

connection = info["connection-types"][0]
assert connection["connection-type"] == "zenrows", connection
assert connection["hook-class-name"] == "zenrows_provider.hooks.zenrows.ZenrowsHook", connection
assert set(connection["conn-fields"]) == {"batch_host", "timeout"}, connection
assert connection["ui-field-behaviour"]["relabeling"]["password"] == "API Key", connection
assert info["triggers"][0]["python-modules"] == ["zenrows_provider.triggers.zenrows"], info

print(f"discovery: {NAME} {entry.get('version', expected_version or '')} registered")
