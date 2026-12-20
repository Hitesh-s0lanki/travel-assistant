"""Load the specialist definitions used by both orchestrator execution paths."""

from functools import cache
from os import getenv
from pathlib import Path
from typing import Annotated

import yaml
from google.adk.tools import AgentTool
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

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
from .base import PROMPTS_DIR, PromptFormat
from .bus import BusAgent
from .flight import FlightAgent
from .railway import RailwayAgent
from .roadway import RoadwayAgent

AGENTS = {
    "railway_assistant": RailwayAgent,
    "bus_agent": BusAgent,
    "flight_agent": FlightAgent,
    "roadway_agent": RoadwayAgent,
}
TOOLS = {
    tool.__name__: tool
    for tool in (
        find_nearby_stations,
        get_india_datetime,
        get_official_railway_link,
        search_stations,
        get_seat_availability_forecast,
        get_train_fare,
        search_direct_trains,
    )
}


class SpecialistEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    system_prompt_file: str
    tools: tuple[str, ...]
    railradar_tools: tuple[str, ...] = ()

    def build(self, prompt_format: PromptFormat) -> AgentTool:
        names = self.tools
        if getenv("RAILRADAR_API_KEY", "").strip():
            names += self.railradar_tools
        return AgentTool(
            agent=AGENTS[self.id](
                prompt_format=prompt_format,
                description=self.description,
                prompt_file=Path(self.system_prompt_file).name,
                tools=[TOOLS[name] for name in names],
            )
        )


class SpecialistRegistry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    agents: tuple[SpecialistEntry, ...] = Field(min_length=1)


def _load_registry(path: Path) -> tuple[SpecialistEntry, ...]:
    entries = SpecialistRegistry.model_validate(
        yaml.safe_load(path.read_text(encoding="utf-8"))
    ).agents
    ids = [entry.id for entry in entries]
    if len(ids) != len(set(ids)):
        raise ValueError("The specialist registry contains duplicate agent IDs.")
    for entry in entries:
        if entry.id not in AGENTS:
            raise ValueError(f"Unknown specialist in registry: {entry.id}")
        prompt = Path(entry.system_prompt_file)
        if (
            prompt.parent != Path("prompts")
            or prompt.suffix != ".md"
            or not (PROMPTS_DIR / prompt.name).is_file()
            or not (PROMPTS_DIR / prompt.with_suffix(".og").name).is_file()
        ):
            raise ValueError(
                f"Specialist {entry.id} requires Markdown and ObjectGraph prompts."
            )
        tools = entry.tools + entry.railradar_tools
        if set(tools) - TOOLS.keys() or len(tools) != len(set(tools)):
            raise ValueError(
                f"Unknown or duplicate tool in the registry for {entry.id}."
            )
    return entries


@cache
def specialist_registry() -> tuple[SpecialistEntry, ...]:
    return _load_registry(Path(__file__).with_name("registry.yaml"))
