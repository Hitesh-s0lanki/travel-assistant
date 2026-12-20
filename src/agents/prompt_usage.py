from contextvars import ContextVar
from dataclasses import dataclass, field

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from pydantic import BaseModel, Field

from .base import PromptFormat
from .orchestrator import Orchestrator


class AgentUsage(BaseModel):
    agent: str
    model_calls: int = 0
    reported_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    compared_calls: int = 0
    instruction_characters: dict[PromptFormat, int] = Field(
        default_factory=lambda: {"md": 0, "og": 0}
    )
    estimated_instruction_tokens: dict[PromptFormat, int] = Field(
        default_factory=lambda: {"md": 0, "og": 0}
    )


@dataclass
class TurnUsage:
    prompt_format: PromptFormat
    agents: dict[str, AgentUsage] = field(default_factory=dict)


current_usage: ContextVar[TurnUsage | None] = ContextVar("current_usage", default=None)


class PromptUsagePlugin(BasePlugin):
    """Collect provider usage and compare the same model calls in both formats."""

    def __init__(self, active: Orchestrator, alternate: Orchestrator):
        super().__init__(name="prompt_usage")
        self.agents = {}
        for root in (active, alternate):
            self.agents[root.prompt_format] = {root.name: root}
            self.agents[root.prompt_format].update(
                (tool.agent.name, tool.agent)
                for tool in root.specialists.values()
            )

    async def before_model_callback(
        self, *, callback_context: CallbackContext, llm_request: LlmRequest
    ) -> None:
        turn = current_usage.get()
        if turn is None:
            return
        name = callback_context.agent_name
        if name not in turn.agents:
            turn.agents[name] = AgentUsage(agent=name)
        usage = turn.agents[name]
        usage.model_calls += 1
        if any(name not in agents for agents in self.agents.values()):
            return

        # Resolve both formats against the live call context. ADK adds its own
        # instructions to the prepared request, outside the agent prompt files.
        usage.compared_calls += 1
        for prompt_format, agents in self.agents.items():
            text, _ = await agents[name].canonical_instruction(callback_context)
            characters = len(text)
            usage.instruction_characters[prompt_format] += characters
            usage.estimated_instruction_tokens[prompt_format] += (characters + 3) // 4

    async def after_model_callback(
        self, *, callback_context: CallbackContext, llm_response: LlmResponse
    ) -> None:
        turn = current_usage.get()
        metadata = llm_response.usage_metadata
        if (
            turn is None
            or llm_response.partial
            or metadata is None
            or metadata.prompt_token_count is None
            or metadata.total_token_count is None
        ):
            return
        usage = turn.agents[callback_context.agent_name]
        usage.reported_calls += 1
        usage.input_tokens += metadata.prompt_token_count
        usage.output_tokens += (metadata.candidates_token_count or 0) + (
            metadata.thoughts_token_count or 0
        )
        usage.total_tokens += metadata.total_token_count
