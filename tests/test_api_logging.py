import json
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from cassandra import OperationTimedOut
from fastapi.testclient import TestClient
from google.adk.errors._stale_session_error import StaleSessionError

from src.app import app


@pytest.fixture
def client(log_output, orchestrator_factory):
    with TestClient(app) as test_client:
        yield test_client


def read_log_entries(log_output):
    return [json.loads(line) for line in log_output.getvalue().splitlines()]


def test_startup_logs_cassandra_failure_and_fails_fast(log_output, monkeypatch):
    monkeypatch.setenv("CASSANDRA_HOST", "localhost")
    monkeypatch.setattr(
        "src.app.CassandraSessionService.connect",
        AsyncMock(side_effect=OperationTimedOut("private backend data")),
    )

    with pytest.raises(OperationTimedOut), TestClient(app):
        pytest.fail("FastAPI started despite storage being unavailable")

    (failure,) = read_log_entries(log_output)
    assert failure["event"] == "api_startup_failed"
    assert failure["session_backend"] == "cassandra"
    assert failure["error_type"] == "OperationTimedOut"
    assert "private backend data" not in json.dumps(failure)


def test_validation_failure_has_a_request_id_and_omits_payload(client, log_output):
    response = client.post("/chat", json={"conversation_id": "private invalid value"})
    assert response.status_code == 422
    request_id = response.headers["X-Request-ID"]
    assert UUID(request_id)

    entries = read_log_entries(log_output)
    assert any(
        entry["event"] == "api_started" and entry["session_backend"] == "memory"
        for entry in entries
    )
    (failure,) = [entry for entry in entries if entry.get("request_id") == request_id]
    assert failure["event"] == "http_request_failed"
    assert (
        failure["level"],
        failure["method"],
        failure["route"],
        failure["status_code"],
    ) == (
        "WARNING",
        "POST",
        "/chat",
        422,
    )
    assert "private invalid value" not in json.dumps(failure)


@pytest.mark.parametrize(
    ("error", "status_code", "detail"),
    [
        (
            OperationTimedOut("private backend data"),
            503,
            "Conversation storage is temporarily unavailable.",
        ),
        (
            StaleSessionError("private backend data"),
            409,
            "The conversation changed. Retry your message.",
        ),
        (RuntimeError("private backend data"), 500, "Internal server error."),
    ],
)
def test_pre_stream_failures_are_sanitized_and_correlated(
    client, log_output, monkeypatch, error, status_code, detail
):
    store = app.state.runner.session_service
    monkeypatch.setattr(store, "get_session", AsyncMock(side_effect=error))
    conversation_id = str(uuid4())

    response = client.post(
        "/chat", json={"message": "Hello", "conversation_id": conversation_id}
    )

    assert response.status_code == status_code
    assert response.json() == {"detail": detail}
    (failure,) = [
        entry
        for entry in read_log_entries(log_output)
        if entry["event"] == "http_request_failed"
    ]
    assert failure["request_id"] == response.headers["X-Request-ID"]
    assert failure["conversation_id"] == conversation_id
    assert failure["status_code"] == status_code
    assert failure["error_type"] == type(error).__name__
    assert "chat_session" in failure["traceback"]
    assert "private backend data" not in json.dumps(failure)


def test_sse_failure_is_logged_with_both_ids_and_turn_can_retry(
    client, log_output, parse_sse
):
    response = client.post("/chat", json={"message": "Simulate a provider failure"})
    session, failure = parse_sse(response)
    assert failure[0] == "error"
    conversation_id = session[1]["conversation_id"]
    (entry,) = [
        entry
        for entry in read_log_entries(log_output)
        if entry["event"] == "chat_turn_failed"
    ]
    assert entry["request_id"] == response.headers["X-Request-ID"]
    assert entry["conversation_id"] == conversation_id
    assert entry["duration_ms"] >= 0
    assert entry["error_type"] == "AgentRunError"

    retry = client.post(
        "/chat", json={"message": "Hi", "conversation_id": conversation_id}
    )
    assert parse_sse(retry)[-1] == ("done", {})
    (completed,) = [
        entry
        for entry in read_log_entries(log_output)
        if entry["event"] == "chat_turn_completed"
    ]
    assert completed["request_id"] == retry.headers["X-Request-ID"]
    assert completed["conversation_id"] == conversation_id
