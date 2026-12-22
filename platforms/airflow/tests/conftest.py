"""Fixtures a third party can actually have.

Airflow's own ``dag_maker``, ``create_runtime_ti`` and ``create_connection_without_db``
live in ``apache-airflow-devel-common``, which upstream marks "Private :: Do Not
Upload" and which declares no pytest plugin entry point, so nothing here can use
them. Airflow's best-practices guide prescribes what is left, and it is enough:
instantiate the operator and call ``execute()`` with the context keys the code
actually reads.
"""

from __future__ import annotations

import os
import tempfile

os.environ.setdefault("AIRFLOW_HOME", tempfile.mkdtemp(prefix="airflow-home-"))
os.environ.setdefault("AIRFLOW__CORE__LOAD_EXAMPLES", "False")
os.environ.setdefault("AIRFLOW__CORE__UNIT_TEST_MODE", "True")

import asyncio  # noqa: E402
import json  # noqa: E402
import time  # noqa: E402
from dataclasses import dataclass, field  # noqa: E402
from typing import Any  # noqa: E402

import pytest  # noqa: E402

CONN_ID = "zenrows_test"
API_KEY = "test-key-not-a-real-one"
API_HOST = "https://api.zenrows.com"
BATCH_HOST = "https://async.api.zenrows.com"
# Short, so a test that exercises the retry policy does not wait on it.
CONN_TIMEOUT = 5.0


@dataclass
class FakeTaskInstance:
    """What the operators read off ``context["ti"]`` and nothing more."""

    dag_id: str = "zenrows_dag"
    task_id: str = "zenrows_task"
    run_id: str = "manual__2026-12-16T00:00:00"
    map_index: int = -1
    try_number: int = 1
    pushed: dict[str, Any] = field(default_factory=dict)

    def xcom_push(self, key: str, value: Any) -> None:
        self.pushed[key] = value


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Time that passes only when the code sleeps, so an outage of minutes takes
    none. Returns the sleeps."""
    slept: list[float] = []
    start = time.time()

    def sleep(seconds: float) -> None:
        slept.append(seconds)

    async def asleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(time, "time", lambda: start + sum(slept))
    monkeypatch.setattr(time, "sleep", sleep)
    monkeypatch.setattr(asyncio, "sleep", asleep)
    return slept


@pytest.fixture
def ti() -> FakeTaskInstance:
    return FakeTaskInstance()


@pytest.fixture
def context(ti: FakeTaskInstance) -> dict[str, Any]:
    return {"ti": ti}


@pytest.fixture(autouse=True)
def zenrows_conn(monkeypatch: pytest.MonkeyPatch) -> str:
    """A connection without a database, through the environment-variables backend."""
    monkeypatch.setenv(
        f"AIRFLOW_CONN_{CONN_ID.upper()}",
        json.dumps(
            {
                "conn_type": "zenrows",
                "host": API_HOST,
                "password": API_KEY,
                # Airflow hands extra values back as strings whichever way the
                # connection was made, so the fixture writes what it would read.
                "extra": {"timeout": str(CONN_TIMEOUT), "batch_host": BATCH_HOST},
            }
        ),
    )
    return CONN_ID
