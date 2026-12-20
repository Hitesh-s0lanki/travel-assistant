from uuid import UUID, uuid4

import pytest
from conftest import AMBIGUOUS_MUMBAI_REQUEST, RAILWAY_DATE_REQUEST
from fastapi.testclient import TestClient
from google.adk.sessions import InMemorySessionService

from src.app import app


@pytest.fixture
def client(orchestrator_factory):
    with TestClient(app) as test_client:
        yield test_client


def test_startup_builds_orchestrator_and_exposes_api_routes(
    client, orchestrator_factory
):
    assert client.get("/").json() == {"message": "IRCTC Ticket Assistant API"}
    assert client.get("/health").json() == {"status": "ok"}
    assert "/chat" in client.get("/openapi.json").json()["paths"]
    assert len(orchestrator_factory) == 2
    assert app.state.runner.agent is orchestrator_factory[0]
    assert not app.state.runner.agent.sub_agents
    assert [tool.name for tool in app.state.runner.agent.tools] == [
        "run_sub_agent",
        "create_plan",
        "extend_plan",
    ]
    assert isinstance(app.state.runner.session_service, InMemorySessionService)


@pytest.mark.parametrize("field", ["conversation_id", "session_id"])
def test_chat_streams_tool_backed_reply_and_preserves_history(client, parse_sse, field):
    first = parse_sse(client.post("/chat", json={"message": RAILWAY_DATE_REQUEST}))
    assert first[0][0] == "session"
    identity = first[0][1]
    assert UUID(identity["conversation_id"]) == UUID(identity["session_id"])
    assert first[1:] == [
        ("text", {"text": "यात्रा"}),
        ("text", {"text": "\nDate checked."}),
        ("done", {}),
    ]

    follow_up = parse_sse(
        client.post(
            "/chat",
            json={
                "message": "Continue the trip",
                field: identity[field],
            },
        )
    )
    assert follow_up == [
        first[0],
        ("text", {"text": "Continuing the trip."}),
        ("done", {}),
    ]

    separate_chat = parse_sse(client.post("/chat", json={"message": "Hello"}))
    assert separate_chat[0][1]["conversation_id"] != identity["conversation_id"]
    assert not app.state.active_sessions


@pytest.mark.parametrize(
    ("message", "reply"),
    [
        ("Find a bus for this trip instead", "Bus planning."),
        ("Find a flight to Mumbai", "Flight planning."),
        ("Help me drive to Mumbai", "Roadway planning."),
    ],
)
def test_chat_can_switch_from_railway_to_another_mode(
    client, parse_sse, message, reply
):
    railway = parse_sse(client.post("/chat", json={"message": RAILWAY_DATE_REQUEST}))
    session = railway[0]
    assert railway[-1] == ("done", {})
    switched = parse_sse(client.post("/chat", json={"message": message, **session[1]}))
    assert switched == [session, ("text", {"text": reply}), ("done", {})]


@pytest.mark.parametrize(
    ("message", "reply"),
    [
        (AMBIGUOUS_MUMBAI_REQUEST, "Where are you starting from?"),
        ("What is 2 + 2?", "4"),
    ],
)
def test_chat_handles_new_general_questions_after_specialist_use(
    client, parse_sse, message, reply
):
    first = parse_sse(client.post("/chat", json={"message": RAILWAY_DATE_REQUEST}))
    session = first[0]
    next_turn = parse_sse(client.post("/chat", json={"message": message, **session[1]}))
    assert next_turn == [session, ("text", {"text": reply}), ("done", {})]


@pytest.mark.parametrize(
    "body", [{}, {"message": " \n "}, {"message": "Hi", "conversation_id": "invalid"}]
)
def test_chat_validation_rejects_invalid_requests(client, body):
    assert client.post("/chat", json=body).status_code == 422


def test_chat_returns_404_for_unknown_conversation(client):
    response = client.post(
        "/chat", json={"message": "Hi", "conversation_id": str(uuid4())}
    )
    assert response.status_code == 404


def test_chat_streams_error_and_releases_conversation(client, parse_sse):
    events = parse_sse(
        client.post("/chat", json={"message": "Simulate a provider failure"})
    )
    assert events[0][0] == "session"
    assert events[1:] == [
        ("error", {"message": "The assistant could not complete this turn."})
    ]
    identity = events[0][1]["conversation_id"]

    retry = parse_sse(
        client.post("/chat", json={"message": "Hi", "conversation_id": identity})
    )
    assert retry == [events[0], ("text", {"text": "How can I help?"}), ("done", {})]


def test_chat_compares_both_formats_and_preserves_history_when_switching(
    client, parse_sse
):
    first = parse_sse(
        client.post(
            "/chat",
            json={
                "message": RAILWAY_DATE_REQUEST,
                "prompt_format": "og",
                "include_usage": True,
            },
        )
    )
    assert first[-2][0] == "usage"
    usage = first[-2][1]
    assert usage["prompt_format"] == "og"
    root, railway = usage["agents"]
    for agent in (root, railway):
        assert (
            agent["model_calls"]
            == agent["reported_calls"]
            == agent["compared_calls"]
            == 2
        )
        assert (
            agent["input_tokens"],
            agent["output_tokens"],
            agent["total_tokens"],
        ) == (200, 30, 230)
    assert railway["agent"] == "railway_assistant"
    markdown = app.state.runners["md"].agent.instruction
    assert root["instruction_characters"]["md"] == 2 * len(markdown)
    assert (
        railway["instruction_characters"]["md"]
        > railway["instruction_characters"]["og"]
    )
    assert (
        railway["estimated_instruction_tokens"]["md"]
        > railway["estimated_instruction_tokens"]["og"]
    )

    next_turn = parse_sse(
        client.post(
            "/chat",
            json={
                "conversation_id": first[0][1]["conversation_id"],
                "message": "Continue the trip",
                "prompt_format": "md",
                "include_usage": True,
            },
        )
    )
    assert next_turn[:2] == [first[0], ("text", {"text": "Continuing the trip."})]
    assert next_turn[-2][0] == "usage"
    assert next_turn[-2][1]["prompt_format"] == "md"
    assert next_turn[-1] == ("done", {})
