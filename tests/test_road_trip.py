import json
import sys
from time import time

import pytest
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from src.agents.roadway import RoadwayAgent
from src.tools import road_trip


@pytest.mark.skipif(sys.platform != "darwin", reason="The location tool is macOS-only")
@pytest.mark.asyncio
async def test_location_is_available_only_through_its_session_reference(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(road_trip, "DEFAULT_DATA_DIR", tmp_path / "dataset")
    helper = tmp_path / "Road Trip Location.app/Contents/MacOS/road-trip-location"
    helper.parent.mkdir(parents=True)
    payload = {
        "status": "ok",
        "lat": 18.5204,
        "lon": 73.8567,
        "accuracy_m": 25,
        "timestamp": time(),
    }
    helper.write_text(
        f"#!/bin/sh\nprintf '%s\\n' '{json.dumps(payload)}'\n", encoding="utf-8"
    )
    helper.chmod(0o700)

    with road_trip.road_trip_session(live_location=True):
        captured = await road_trip.get_current_location()
        assert captured == {
            "status": "ok",
            "reference": "current_location",
            "accuracy_m": 25,
        }
        origin = road_trip._resolve(captured["reference"])
        assert (origin.lat, origin.lon) == (18.5204, 73.8567)

    with road_trip.road_trip_session():
        assert await road_trip.get_current_location() == {
            "status": "location_not_enabled"
        }
        assert road_trip.get_routes("current_location", "Lonavala", "car") == {
            "status": "needs_location"
        }


class RoutingTestModel(BaseLlm):
    model: str = "terminal-routing-test"

    async def generate_content_async(self, llm_request, stream=False):
        latest = llm_request.contents[-1].parts[0]
        if latest.function_response:
            result = latest.function_response.response
            if latest.function_response.name == "estimate_trip_cost":
                assert result["fuel_inr"] == 720.0
                part = types.Part(text="Estimated fuel cost is ₹720.")
            else:
                part = types.Part.from_function_call(
                    name="estimate_trip_cost",
                    args={
                        "route_id": result["routes"][0]["route_id"],
                        "mileage_km_per_litre": 25,
                        "fuel_price_inr": 100,
                    },
                )
        else:
            part = types.Part.from_function_call(
                name="get_routes",
                args={
                    "origin": "18.5204,73.8567",
                    "destination": "18.7546,73.4062",
                    "vehicle": "motorcycle",
                    "round_trip": True,
                },
            )
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


@pytest.mark.asyncio
async def test_terminal_agent_can_route_and_price_the_same_trip(monkeypatch):
    class LocalActor:
        def route(self, request):
            assert request["costing"] == "motorcycle"
            assert request["locations"][0] == request["locations"][-1]
            return {
                "routes": [
                    {
                        "distance": 180_000,
                        "duration": 10_800,
                        "legs": [{"distance": 90_000, "duration": 5_400}] * 2,
                    }
                ]
            }

    monkeypatch.setattr(road_trip, "_actor", LocalActor)
    agent = RoadwayAgent.for_terminal(model=RoutingTestModel())
    with road_trip.road_trip_session():
        async with agent.create_runner() as runner:
            session = await agent.create_session(runner, user_id="terminal")
            reply = [
                chunk
                async for chunk in agent.stream_text(
                    runner,
                    session=session,
                    message="Plan a round trip and estimate fuel.",
                )
            ]
    assert "".join(reply) == "Estimated fuel cost is ₹720."
