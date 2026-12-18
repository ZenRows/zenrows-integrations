"""The retry decision, which is the only thing the exception tree exists for."""

from __future__ import annotations

import json

import pytest

from zenrows_provider.exceptions import (
    IDEMPOTENCY_IN_FLIGHT_CODES,
    ZenrowsDomainNotPreparedError,
    ZenrowsError,
    ZenrowsFatalError,
    ZenrowsWaitTimeout,
    error_from_response,
    is_fatal,
)


def problem(**fields: object) -> bytes:
    return json.dumps(fields).encode()


@pytest.mark.parametrize(
    ("status", "body", "expected", "retried"),
    [
        (403, problem(code="REQS007", detail="Domain not prepared."), ZenrowsDomainNotPreparedError, False),
        (401, problem(code="AUTH002", detail="Invalid API key."), ZenrowsFatalError, False),
        (402, problem(code="AUTH004", detail="No credits left."), ZenrowsFatalError, False),
        (400, problem(code="REQS004", detail="Incompatible parameters."), ZenrowsFatalError, False),
        (404, problem(code="not_found", detail="Job not found."), ZenrowsFatalError, False),
        (429, problem(code="AUTH008", detail="Too many requests."), ZenrowsError, True),
        (404, problem(code="RESP002", detail="The page returned 404."), ZenrowsError, True),
        (422, problem(code="RESP001", detail="Could not return the page."), ZenrowsError, True),
        (503, b"upstream is down", ZenrowsError, True),
        (429, b"", ZenrowsError, True),
        # Both in-flight codes, which only a create can meet, and only a create
        # may retry: see the test below.
        (409, problem(code="idempotency_request_in_flight"), ZenrowsFatalError, False),
        (409, problem(code="idempotency_key_conflict"), ZenrowsFatalError, False),
    ],
)
def test_the_code_decides_before_the_status(status, body, expected, retried):
    """``RESP002`` is a 404 Airflow should retry and ``not_found`` is a 404 it must
    not, so reading the status first would get both wrong."""
    error = error_from_response(status, body, {})
    assert type(error) is expected
    assert is_fatal(error) is not retried


@pytest.mark.parametrize("code", sorted(IDEMPOTENCY_IN_FLIGHT_CODES))
def test_a_conflict_on_an_idempotency_key_is_retryable_only_where_the_body_is_known(code):
    """Batch spends ``idempotency_key_conflict`` on "this key, a different body"
    as well as on "the first request with it is still running", and only the
    caller knows which it sent. A create knows; nothing else does."""
    body = problem(code=code, detail="Request in flight.")
    assert is_fatal(error_from_response(409, body, {}))
    assert not is_fatal(error_from_response(409, body, {}, retryable_codes=IDEMPOTENCY_IN_FLIGHT_CODES))


def test_the_message_carries_what_a_support_ticket_needs():
    error = error_from_response(
        401,
        problem(code="AUTH002", detail="Invalid API key.", title="Invalid apikey provided (AUTH002)"),
        {"X-Request-Id": "6b22ba32"},
    )
    assert str(error) == "Zenrows 401 AUTH002: Invalid API key. (request 6b22ba32)"
    assert error.code == "AUTH002"
    assert error.status == 401
    assert error.request_id == "6b22ba32"


def test_a_body_that_is_not_a_problem_document_still_classifies():
    error = error_from_response(500, b"<html>502 Bad Gateway</html>", {})
    assert type(error) is ZenrowsError
    assert error.code is None


def test_a_timeout_does_not_burn_the_retry_budget():
    """Waiting longer for a job that already ran past its job_timeout only wastes
    another job_timeout."""
    assert is_fatal(ZenrowsWaitTimeout("too slow"))
