import asyncio
import json
import socket
from contextlib import asynccontextmanager
from io import StringIO
from os import getenv

import httpx
import pytest
import uvicorn
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from src.agents import Orchestrator
from src.app import app
from src.config.logging import application_logging

RAILWAY_DATE_REQUEST = "What date is tomorrow for my train?"
AMBIGUOUS_MUMBAI_REQUEST = (
    "I want to travel to the Mumbai what all the best route available for that"
)


@asynccontextmanager
async def live_client():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                log_level="warning",
                ws="none",
                timeout_graceful_shutdown=3,
            )
        )
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError(
                            "Uvicorn stopped before accepting connections."
                        )
                    await asyncio.sleep(0.01)
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as client:
                yield client
        finally:
            server.should_exit = True
            await task


@pytest.fixture
def log_output(monkeypatch):
    stream = StringIO()
    monkeypatch.setattr(
        "src.app.application_logging", lambda: application_logging(stream)
    )
    return stream


class TravelTestModel(BaseLlm):
    """Replace only the model so ADK still executes tools and manages history."""

    model: str = "travel-test-model"

    async def generate_content_async(self, llm_request, stream=False):
        usage = types.GenerateContentResponseUsageMetadata(
            prompt_token_count=100,
            candidates_token_count=10,
            thoughts_token_count=5,
            total_token_count=115,
        )
        instruction = llm_request.config.system_instruction
        assert "## Shared guardrails" in instruction
        assert "transfer_to_agent" not in llm_request.tools_dict
        latest = llm_request.contents[-1].parts[0]
        response = latest.function_response
        is_orchestrator = "run_sub_agent" in llm_request.tools_dict
        assert stream == is_orchestrator

        targets = {
            RAILWAY_DATE_REQUEST: "railway_assistant",
            "Continue the trip": "railway_assistant",
            "Find a bus for this trip instead": "bus_agent",
            "Find a flight to Mumbai": "flight_agent",
            "Help me drive to Mumbai": "roadway_agent",
        }
        if is_orchestrator:
            assert all(f'agent_id="{name}"' in instruction for name in set(targets.values()))
        if is_orchestrator and latest.text in targets:
            request = latest.text
            if request == "Continue the trip":
                prior_text = [
                    part.text
                    for entry in llm_request.contents
                    for part in entry.parts
                    if part.text
                ]
                assert RAILWAY_DATE_REQUEST in prior_text
                assert "यात्रा\nDate checked." in prior_text
                request = f"{request}. Earlier request: {RAILWAY_DATE_REQUEST}"
            part = types.Part.from_function_call(
                name="run_sub_agent", args={"agent_id": targets[latest.text], "input": request}
            )
        elif is_orchestrator and response:
            result = response.response["result"]
            assert result.startswith("Specialist: ")
            reply = result.removeprefix("Specialist: ")
            if reply == "Date checked.":
                thought = types.Part(text="Checked the India date tool.", thought=True)
                for chunk, extra in [("यात्रा", [thought]), ("\nDate checked.", [])]:
                    yield LlmResponse(
                        partial=True,
                        content=types.Content(
                            role="model", parts=[*extra, types.Part(text=chunk)]
                        ),
                        usage_metadata=usage,
                    )
                yield LlmResponse(
                    content=types.Content(
                        role="model",
                        parts=[thought, types.Part(text="यात्रा\nDate checked.")],
                    ),
                    usage_metadata=usage,
                )
                return
            part = types.Part(text=reply)
        elif response:
            assert response.name == "get_india_datetime"
            assert response.response["timezone"] == "Asia/Kolkata"
            part = types.Part(text="Specialist: Date checked.")
        elif "# Railway assistant" in instruction:
            assert RAILWAY_DATE_REQUEST in latest.text
            assert "`get_india_datetime`" in instruction
            if latest.text.startswith("Continue the trip"):
                part = types.Part(text="Specialist: Continuing the trip.")
            else:
                part = types.Part.from_function_call(
                    name="get_india_datetime", args={"days_from_today": 1}
                )
        elif not is_orchestrator:
            mode = next(
                mode
                for mode in ("Bus", "Flight", "Roadway")
                if f"# {mode} agent" in instruction
            )
            part = types.Part(text=f"Specialist: {mode} planning.")
        elif latest.text == "Simulate a provider failure":
            yield LlmResponse(error_code="test_provider_error")
            return
        else:
            direct_replies = {
                AMBIGUOUS_MUMBAI_REQUEST: "Where are you starting from?",
                "What is 2 + 2?": "4",
            }
            part = types.Part(text=direct_replies.get(latest.text, "How can I help?"))

        yield LlmResponse(
            content=types.Content(role="model", parts=[part]), usage_metadata=usage
        )


def make_test_agent(**options):
    model = TravelTestModel()
    agent = Orchestrator(model=model, **options)
    for specialist in agent.specialists.values():
        specialist.agent.model = model
    return agent


@pytest.fixture
def orchestrator_factory(monkeypatch):
    monkeypatch.delenv("CASSANDRA_HOST", raising=False)
    monkeypatch.delenv("TRAVEL_WORKFLOW_DATA", raising=False)
    agents = []

    def make_agent(**options):
        agent = make_test_agent(**options)
        agents.append(agent)
        return agent

    monkeypatch.setattr("src.app.Orchestrator", make_agent)
    return agents


@pytest.fixture
def parse_sse():
    def parse(response):
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/event-stream")
        events = []
        for block in response.text.strip().split("\n\n"):
            lines = block.splitlines()
            event = next(
                (line[7:] for line in lines if line.startswith("event: ")), None
            )
            if event is not None:
                data = "\n".join(
                    line[6:] for line in lines if line.startswith("data: ")
                )
                events.append((event, json.loads(data)))
        return events

    return parse


@pytest.fixture
def cassandra_address():
    host = getenv("TEST_CASSANDRA_HOST")
    if not host:
        pytest.skip("Set TEST_CASSANDRA_HOST to run Cassandra tests.")
    return host, int(getenv("TEST_CASSANDRA_PORT", "9042"))
