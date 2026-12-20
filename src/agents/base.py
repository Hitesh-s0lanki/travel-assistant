from collections.abc import AsyncGenerator, Iterator
from contextlib import aclosing
from inspect import isawaitable
from os import getenv
from pathlib import Path
from typing import Any, Literal

from google.adk.agents import LlmAgent
from google.adk.agents.readonly_context import ReadonlyContext
from google.adk.agents.run_config import RunConfig, StreamingMode
from google.adk.apps import App, ResumabilityConfig
from google.adk.events import Event
from google.adk.models.base_llm import BaseLlm
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService, InMemorySessionService, Session
from google.genai import types
from pydantic import Field

from .object_graph import ObjectGraph

PROMPTS_DIR = Path(__file__).resolve().with_name("prompts")
PromptFormat = Literal["md", "og"]


def _read_prompt(filename: str) -> str:
    prompt = (PROMPTS_DIR / filename).read_text(encoding="utf-8").strip()
    if not prompt:
        raise ValueError(f"Prompt file {filename!r} is empty.")
    return prompt


def _prompt_queries(ctx: ReadonlyContext) -> Iterator[str]:
    if ctx.user_content:
        yield " ".join(part.text for part in ctx.user_content.parts or [] if part.text)
    # A short follow-up may carry details without naming the workflow again.
    for event in reversed(ctx.session.events):
        if event.author == "user" and event.content:
            yield " ".join(part.text for part in event.content.parts or [] if part.text)


class AgentRunError(RuntimeError):
    """ADK reported a failed or interrupted invocation."""


class BaseAgent(LlmAgent):
    """Shared Google ADK agent with helpers for sessions and text streaming."""

    prompt_file: str | None = None
    prompt_format: PromptFormat = Field(
        default_factory=lambda: getenv("AGENT_PROMPT_FORMAT", "og"),
        validate_default=True,
        frozen=True,
    )
    model: str | BaseLlm = Field(
        default_factory=lambda: getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    )

    def model_post_init(self, context: Any) -> None:
        super().model_post_init(context)
        instruction = self.instruction
        graph = None
        if not instruction and self.prompt_file:
            prompt_path = Path(self.prompt_file).with_suffix(f".{self.prompt_format}")
            if self.prompt_format == "og":
                graph = ObjectGraph.read(PROMPTS_DIR / prompt_path)
            else:
                instruction = _read_prompt(str(prompt_path))

        if self.prompt_format == "og":
            guardrails = ObjectGraph.read(PROMPTS_DIR / "guardrails.og").render()
        else:
            guardrails = _read_prompt("guardrails.md")

        if graph is not None:

            def graph_instruction(ctx: ReadonlyContext) -> str:
                prompt = self.render_instruction(graph.render(_prompt_queries(ctx)))
                return f"{prompt}\n\n{guardrails}"

            self.instruction = graph_instruction
            return

        if isinstance(instruction, str):
            instruction = self.render_instruction(instruction)
            self.instruction = (
                f"{instruction}\n\n{guardrails}" if instruction else guardrails
            )
            return

        async def instruction_with_guardrails(ctx: ReadonlyContext) -> str:
            resolved = instruction(ctx)
            if isawaitable(resolved):
                resolved = await resolved
            return f"{resolved}\n\n{guardrails}" if resolved else guardrails

        self.instruction = instruction_with_guardrails

    def render_instruction(self, prompt: str) -> str:
        return prompt

    def create_runner(
        self,
        *,
        session_service: BaseSessionService | None = None,
        plugins: list[BasePlugin] | None = None,
        resumable: bool = False,
    ) -> Runner:
        """Create one runner per application and reuse it across turns."""
        return Runner(
            app=App(
                name="agents",
                root_agent=self,
                plugins=plugins or [],
                resumability_config=ResumabilityConfig(is_resumable=True)
                if resumable
                else None,
            ),
            session_service=(
                session_service
                if session_service is not None
                else InMemorySessionService()
            ),
        )

    async def create_session(self, runner: Runner, *, user_id: str) -> Session:
        """Start a conversation for a user with a server-generated session ID."""
        return await runner.session_service.create_session(
            app_name=runner.app_name, user_id=user_id
        )

    async def stream_events(
        self,
        runner: Runner,
        *,
        session: Session,
        message: str,
        run_config: RunConfig | None = None,
    ) -> AsyncGenerator[Event, None]:
        """Yield ADK events, including tool calls and results, for one turn."""
        if not message.strip():
            raise ValueError("Message must contain text.")

        config = run_config
        if config is None:
            config = RunConfig(streaming_mode=StreamingMode.SSE, max_llm_calls=12)
        async with aclosing(
            runner.run_async(
                user_id=session.user_id,
                session_id=session.id,
                new_message=types.Content(
                    role="user", parts=[types.Part.from_text(text=message)]
                ),
                run_config=config,
            )
        ) as events:
            async for event in events:
                yield event

    async def stream_text(
        self, runner: Runner, *, session: Session, message: str
    ) -> AsyncGenerator[str, None]:
        """Yield visible text as it arrives, including complete-only responses."""
        streamed_events: set[tuple[str, str | None, str]] = set()
        async with aclosing(
            self.stream_events(runner, session=session, message=message)
        ) as events:
            async for event in events:
                if event.error_code or event.interrupted:
                    raise AgentRunError(event.error_code or "Agent run interrupted.")

                event_key = (event.author, event.branch, event.id)
                if not event.partial and event_key in streamed_events:
                    # ADK reuses the response ID for its final aggregate.
                    streamed_events.remove(event_key)
                    continue

                if not event.content or event.content.role != "model":
                    continue

                text = "".join(
                    part.text
                    for part in event.content.parts or []
                    if part.text and not part.thought
                )
                if text:
                    if event.partial:
                        streamed_events.add(event_key)
                    yield text
