from os import getenv

from google.adk.agents.llm_agent import ToolUnion
from pydantic import Field

from ..tools import (
    find_nearby_stations,
    get_india_datetime,
    get_official_railway_link,
    search_stations,
)
from ..tools.railradar import (
    get_seat_availability_forecast,
    get_train_fare,
    search_direct_trains,
)
from .base import BaseAgent


def _railway_tools() -> list[ToolUnion]:
    tools: list[ToolUnion] = [
        get_india_datetime,
        search_stations,
        find_nearby_stations,
        get_official_railway_link,
    ]
    if getenv("RAILRADAR_API_KEY", "").strip():
        tools.extend(
            [search_direct_trains, get_train_fare, get_seat_availability_forecast]
        )
    return tools


class RailwayAgent(BaseAgent):
    prompt_file: str = "railway.md"
    name: str = "railway_assistant"
    description: str = "Helps travellers plan railway journeys in India."
    tools: list[ToolUnion] = Field(default_factory=_railway_tools)
