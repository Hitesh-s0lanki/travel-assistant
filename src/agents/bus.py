from google.adk.agents.llm_agent import ToolUnion
from pydantic import Field

from ..tools import get_india_datetime
from .base import BaseAgent


class BusAgent(BaseAgent):
    prompt_file: str = "bus.md"
    name: str = "bus_agent"
    description: str = "Helps plan intercity and local bus journeys in India."
    tools: list[ToolUnion] = Field(default_factory=lambda: [get_india_datetime])
