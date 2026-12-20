from typing import Any

from google.adk.tools import AgentTool, FunctionTool, ToolContext
from pydantic import PrivateAttr, ValidationError

from ..workflows.planning import TEXT_SCHEMA
from ..workflows.tools import workflow_tools
from .base import BaseAgent
from .registry import specialist_registry


class Orchestrator(BaseAgent):
    prompt_file: str = "orchestrator.md"
    name: str = "orchestrator"
    description: str = "Answers travellers and consults specialists for trips in India."
    _specialists: dict[str, AgentTool] = PrivateAttr(default_factory=dict)

    @property
    def specialists(self):
        return self._specialists

    def model_post_init(self, context: Any) -> None:
        self._specialists = {
            entry.id: entry.build(self.prompt_format) for entry in specialist_registry()
        }
        if "tools" not in self.model_fields_set:
            specialists = self._specialists

            async def run_sub_agent(
                agent_id: str, input: str, tool_context: ToolContext
            ):
                """Delegate one self-contained travel task to a specialist from the registry."""
                if agent_id not in specialists:
                    return {"error": "Use an agent ID from the specialist registry."}
                try:
                    request = TEXT_SCHEMA.validate_python(input)
                except ValidationError:
                    return {"error": "Provide a valid specialist request."}
                # ADK runs the specialist privately and returns its answer to the orchestrator.
                return await specialists[agent_id].run_async(
                    args={"request": request},
                    tool_context=tool_context,
                )

            self.tools = [
                FunctionTool(run_sub_agent),
                *workflow_tools(specialists, self.prompt_format),
            ]
        super().model_post_init(context)

    def configure_durable_workflows(self, store):
        self.tools = [
            tool
            for tool in self.tools
            if getattr(tool, "name", None) not in {"create_plan", "extend_plan"}
        ] + workflow_tools(self._specialists, self.prompt_format, store=store)

    def render_instruction(self, prompt: str) -> str:
        available = "\n".join(
            f'- agent_id="{entry.id}": {entry.description}'
            for entry in specialist_registry()
        )
        return prompt.replace("{available_agents}", available)
