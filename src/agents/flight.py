from google.adk.agents.llm_agent import ToolUnion
from pydantic import Field

from ..tools import get_india_datetime
from .base import BaseAgent


class FlightAgent(BaseAgent):
    prompt_file: str = "flight.md"
    name: str = "flight_agent"
    description: str = "Helps plan air travel to, from, and within India."
    tools: list[ToolUnion] = Field(default_factory=lambda: [get_india_datetime])
