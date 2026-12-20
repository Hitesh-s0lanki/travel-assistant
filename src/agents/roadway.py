from google.adk.agents.llm_agent import ToolUnion
from pydantic import Field

from ..tools import get_india_datetime
from ..tools.road_trip import (
    build_itinerary,
    estimate_trip_cost,
    find_route_stops,
    get_current_location,
    get_routes,
    search_location,
    suggest_destinations,
)
from .base import BaseAgent


class RoadwayAgent(BaseAgent):
    prompt_file: str = "roadway.md"
    name: str = "roadway_agent"
    description: str = "Helps plan driving, taxi, and car journeys in India."
    tools: list[ToolUnion] = Field(default_factory=lambda: [get_india_datetime])

    @classmethod
    def for_terminal(cls, **kwargs):
        return cls(
            prompt_file="roadway_terminal.md",
            tools=[
                get_india_datetime,
                get_current_location,
                search_location,
                get_routes,
                suggest_destinations,
                find_route_stops,
                build_itinerary,
                estimate_trip_cost,
            ],
            **kwargs,
        )
