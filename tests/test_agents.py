from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from google.adk.agents.readonly_context import ReadonlyContext
from google.adk.events import Event
from google.adk.sessions import InMemorySessionService
from google.genai import types

from src.agents import BaseAgent, Orchestrator, RailwayAgent
from src.agents.base import PROMPTS_DIR
from src.agents.object_graph import ObjectGraph
from src.tools import get_india_datetime


def test_railway_prompt_loads_from_any_working_directory(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    railway_prompt = (PROMPTS_DIR / "railway.md").read_text(encoding="utf-8").strip()
    guardrails = (PROMPTS_DIR / "guardrails.md").read_text(encoding="utf-8").strip()

    agent = RailwayAgent(prompt_format="md")

    assert agent.instruction == f"{railway_prompt}\n\n{guardrails}"
    assert agent.clone().instruction == agent.instruction
    assert get_india_datetime in agent.tools


def test_base_agent_appends_guardrails_to_inline_instruction(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "custom-model")
    guardrails = BaseAgent(name="base").instruction
    agent = BaseAgent(name="custom", instruction="Plan a journey.")

    assert agent.model == "custom-model"
    assert agent.instruction == f"Plan a journey.\n\n{guardrails}"


def test_empty_prompt_fails_at_agent_initialization(monkeypatch, tmp_path):
    (tmp_path / "railway.md").write_text("\n", encoding="utf-8")
    monkeypatch.setattr("src.agents.base.PROMPTS_DIR", tmp_path)

    with pytest.raises(ValueError, match="railway.md.*empty"):
        RailwayAgent(prompt_format="md")


@pytest.mark.parametrize(
    ("format_setting", "explicit", "expected"),
    [
        (None, None, "og"),
        ("md", None, "md"),
        ("md", "og", "og"),
    ],
)
def test_orchestrator_uses_same_format_for_specialists(
    monkeypatch, format_setting, explicit, expected
):
    if format_setting is None:
        monkeypatch.delenv("AGENT_PROMPT_FORMAT", raising=False)
    else:
        monkeypatch.setenv("AGENT_PROMPT_FORMAT", format_setting)

    agent = Orchestrator() if explicit is None else Orchestrator(prompt_format=explicit)

    assert agent.prompt_format == expected
    assert [tool.agent.prompt_format for tool in agent.specialists.values()] == [expected] * 4


@pytest.mark.asyncio
async def test_graph_selects_current_request_and_falls_back_for_a_follow_up():
    sessions = InMemorySessionService()
    session = await sessions.create_session(app_name="agents", user_id="user")
    fare = types.Content(role="user", parts=[types.Part(text="What is the FARE?")])
    session.events.append(Event(author="user", content=fare))
    context = Mock(spec=ReadonlyContext, session=session, user_content=fare)
    agent = RailwayAgent(prompt_format="og").clone()

    selected, bypass_state_injection = await agent.canonical_instruction(context)

    assert bypass_state_injection
    assert "`get_train_fare`" in selected
    assert "`search_stations`" in selected
    assert "`get_india_datetime`" in selected
    assert "find_nearby_stations" not in selected
    assert "::index" not in selected
    assert selected.count("## Shared guardrails") == 1

    context.user_content = types.Content(
        role="user", parts=[types.Part(text="Sleeper class please")]
    )
    assert (await agent.canonical_instruction(context))[0] == selected

    context.user_content = types.Content(
        role="user", parts=[types.Part(text="What about AC 2-tier?")]
    )
    assert (await agent.canonical_instruction(context))[0] == selected

    context.user_content = types.Content(
        role="user", parts=[types.Part(text="Nearest station?")]
    )
    current, _ = await agent.canonical_instruction(context)
    assert "find_nearby_stations" in current
    assert "get_train_fare" not in current


@pytest.mark.parametrize(
    ("edge", "error"), [("missing", "Invalid dependency"), ("station_lookup", "Cyclic")]
)
def test_graph_rejects_invalid_dependencies(edge, error):
    railway = (PROMPTS_DIR / "railway.og").read_text(encoding="utf-8")
    bad_edge = f"::edges\n->[:requires] {edge}\n"
    source = railway.replace(
        "::end\n\n::node[alternatives]", f"{bad_edge}::end\n\n::node[alternatives]"
    )
    with pytest.raises(ValueError, match=error):
        ObjectGraph.parse(source)


@pytest.mark.parametrize("is_async", [False, True])
@pytest.mark.asyncio
async def test_base_agent_supports_adk_instruction_providers(is_async):
    context = Mock(spec=ReadonlyContext)

    def instruction(received_context):
        assert received_context is context
        return "Dynamic prompt."

    async def async_instruction(received_context):
        return instruction(received_context)

    agent = BaseAgent(
        name="dynamic", instruction=async_instruction if is_async else instruction
    )
    resolved, bypass_state_injection = await agent.canonical_instruction(context)

    assert resolved.startswith("Dynamic prompt.\n\n## Shared guardrails")
    assert bypass_state_injection is True


def test_india_datetime_returns_local_date_and_offset():
    before = datetime.now(UTC)
    result = get_india_datetime(days_from_today=1)
    after = datetime.now(UTC)
    reported = datetime.fromisoformat(result["datetime"])

    assert result["timezone"] == "Asia/Kolkata"
    assert reported.utcoffset() == timedelta(hours=5, minutes=30)
    assert result["date"] == reported.date().isoformat()
    assert before.replace(microsecond=0) <= reported <= after
    tomorrow = reported.date() + timedelta(days=1)
    assert result["travel_date"] == tomorrow.isoformat()


@pytest.mark.asyncio
async def test_stream_events_rejects_blank_messages_before_model_call():
    sessions = InMemorySessionService()
    agent = BaseAgent(name="base")

    async with agent.create_runner(session_service=sessions) as runner:
        assert runner.session_service is sessions
        session = await agent.create_session(runner, user_id="test-user")
        with pytest.raises(ValueError, match="Message must contain text"):
            await anext(agent.stream_events(runner, session=session, message=" \n\t"))

        stored = await sessions.get_session(
            app_name=runner.app_name, user_id=session.user_id, session_id=session.id
        )
        assert stored is not None and stored.events == []
