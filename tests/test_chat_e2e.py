import asyncio
import json

import pytest
from conftest import RAILWAY_DATE_REQUEST, live_client
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from src.agents import Orchestrator
from src.app import LOCAL_USER_ID, app
from src.clients.cassandra_sessions import CassandraSessionService


@pytest.mark.asyncio
async def test_live_chat_flushes_chunks_and_cleans_up_after_disconnect(
    monkeypatch, log_output
):
    cleaned = asyncio.Event()

    class PausedModel(BaseLlm):
        model: str = "paused-test-model"

        async def generate_content_async(self, llm_request, stream=False):
            assert stream
            try:
                yield LlmResponse(
                    partial=True,
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part(text="First chunk"),
                        ],
                    ),
                )
                await asyncio.Future()
            finally:
                cleaned.set()

    monkeypatch.delenv("CASSANDRA_HOST", raising=False)
    monkeypatch.setattr(
        "src.app.Orchestrator",
        lambda **kwargs: Orchestrator(model=PausedModel(), **kwargs),
    )
    async with live_client() as client, asyncio.timeout(10):
        async with client.stream(
            "POST", "/chat", json={"message": "Hello", "include_usage": True}
        ) as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            request_id = response.headers["X-Request-ID"]
            lines = response.aiter_lines()
            assert await anext(lines) == "event: session"
            identity = json.loads((await anext(lines)).removeprefix("data: "))
            assert await anext(lines) == ""
            assert await anext(lines) == "event: text"
            assert json.loads((await anext(lines)).removeprefix("data: ")) == {
                "text": "First chunk"
            }

            response = await client.post(
                "/chat",
                json={
                    "message": "Another turn",
                    "conversation_id": identity["conversation_id"],
                },
            )
            assert response.status_code == 409

        await cleaned.wait()
        while app.state.active_sessions:
            await asyncio.sleep(0.01)

    entries = [json.loads(line) for line in log_output.getvalue().splitlines()]
    (cancelled,) = [
        entry for entry in entries if entry["event"] == "chat_turn_cancelled"
    ]
    assert cancelled["request_id"] == request_id
    assert cancelled["conversation_id"] == identity["conversation_id"]


@pytest.mark.cassandra
@pytest.mark.asyncio
async def test_live_chat_resumes_after_restart_and_keeps_tool_events(
    monkeypatch, cassandra_address, orchestrator_factory, parse_sse
):
    host, port = cassandra_address
    monkeypatch.setenv("CASSANDRA_HOST", host)
    monkeypatch.setenv("CASSANDRA_PORT", str(port))
    store = await CassandraSessionService.connect(host=host, port=port)
    conversation_id = None
    try:
        async with live_client() as client:
            original_runner = app.state.runner
            started = parse_sse(
                await client.post("/chat", json={"message": RAILWAY_DATE_REQUEST})
            )
        assert started[0][0] == "session"
        conversation_id = started[0][1]["conversation_id"]
        assert started[1:] == [
            ("text", {"text": "यात्रा"}),
            ("text", {"text": "\nDate checked."}),
            ("done", {}),
        ]

        async with live_client() as client:
            assert app.state.runner is not original_runner
            continued = parse_sse(
                await client.post(
                    "/chat",
                    json={
                        "message": "Continue the trip",
                        "conversation_id": conversation_id,
                    },
                )
            )
        assert continued == [
            started[0],
            ("text", {"text": "Continuing the trip."}),
            ("done", {}),
        ]

        stored = await store.get_session(
            app_name="agents", user_id=LOCAL_USER_ID, session_id=conversation_id
        )
        assert stored is not None
        assert [
            event.content.parts[0].text
            for event in stored.events
            if event.author == "user"
        ] == [
            RAILWAY_DATE_REQUEST,
            "Continue the trip",
        ]
        assert [
            call.name for event in stored.events for call in event.get_function_calls()
        ] == ["run_sub_agent", "run_sub_agent"]
        assert [
            call.args["agent_id"] for event in stored.events for call in event.get_function_calls()
        ] == ["railway_assistant", "railway_assistant"]
        assert [
            result.name
            for event in stored.events
            for result in event.get_function_responses()
        ] == ["run_sub_agent", "run_sub_agent"]
        assert {event.author for event in stored.events} == {"user", "orchestrator"}
        assert [
            part.text
            for event in stored.events
            if event.content
            for part in event.content.parts or []
            if part.thought
        ] == ["Checked the India date tool."]
        assert all(not event.partial for event in stored.events)
    finally:
        try:
            if conversation_id:
                await store.delete_session(
                    app_name="agents", user_id=LOCAL_USER_ID, session_id=conversation_id
                )
        finally:
            await store.close()
