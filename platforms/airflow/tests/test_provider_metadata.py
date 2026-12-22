"""What Airflow reads before it runs a line of this package's code."""

from __future__ import annotations

import json
from importlib.metadata import PackageNotFoundError, distribution
from importlib.resources import files

import jsonschema
import pytest

from zenrows_provider.get_provider_info import get_provider_info
from zenrows_provider.hooks.zenrows import ZenrowsHook
from zenrows_provider.triggers.zenrows import CLASSPATH, ZenrowsJobTrigger

INFO = get_provider_info()
CONNECTION = INFO["connection-types"][0]


def test_it_matches_the_runtime_schema():
    schema = json.loads(files("airflow").joinpath("provider_info.schema.json").read_text())
    jsonschema.validate(INFO, schema)


def test_the_package_name_matches_the_distribution():
    """A mismatch raises an uncaught error that aborts provider discovery for every
    provider in the process, not only this one."""
    try:
        metadata_name = distribution("airflow-provider-zenrows").metadata["name"]
    except PackageNotFoundError:
        pytest.skip("the package is not installed in this environment")
    assert INFO["package-name"] == metadata_name.lower().replace("_", "-").replace(".", "-")


def test_the_hook_class_attributes_agree_with_what_is_declared():
    """On a mismatch Airflow logs "Inconsistency! … This should be fixed!" and then
    registers the UI metadata and the hook under different strings."""
    assert CONNECTION["connection-type"] == ZenrowsHook.conn_type
    assert CONNECTION["hook-name"] == ZenrowsHook.hook_name
    module, _, class_name = CONNECTION["hook-class-name"].rpartition(".")
    assert module == ZenrowsHook.__module__
    assert class_name == ZenrowsHook.__name__
    assert ZenrowsHook.default_conn_name == f"{ZenrowsHook.conn_type}_default"
    assert ZenrowsHook.conn_name_attr == "zenrows_conn_id"


def test_the_connection_type_survives_a_round_trip_through_a_uri():
    """A dash decodes back to an underscore on read, and a URI scheme cannot hold
    an underscore, so a connection type with either reaches no hook."""
    assert CONNECTION["connection-type"].isalnum()
    assert CONNECTION["connection-type"].islower()


def test_the_form_declares_both_hosts_and_the_timeout():
    """The Airflow 3 UI builds the form from these keys; the hook's
    get_connection_form_widgets() is never read on that path."""
    assert set(CONNECTION["conn-fields"]) == {"batch_host", "timeout"}
    for field in CONNECTION["conn-fields"].values():
        # A placeholder on a custom field never surfaces, so the text has to be in
        # the description or nobody sees it.
        assert field["description"]
        assert "placeholder" not in field
    assert CONNECTION["ui-field-behaviour"]["relabeling"]["password"] == "API Key"


def test_the_declared_trigger_module_is_the_one_that_exists():
    """The triggerer resolves a deferral by this classpath, and a rename silently
    breaks every in-flight one."""
    assert INFO["triggers"][0]["python-modules"] == [ZenrowsJobTrigger.__module__]
    assert CLASSPATH == f"{ZenrowsJobTrigger.__module__}.{ZenrowsJobTrigger.__name__}"


def test_nothing_is_declared_that_airflow_derives_itself():
    """``versions`` is not a runtime key, and ``documentation-url`` is injected from
    the package metadata. Declaring either adds a second place to keep in step."""
    assert "versions" not in INFO
    assert "documentation-url" not in INFO
