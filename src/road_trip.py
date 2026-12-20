"""Run offline road-trip tools directly or chat with the terminal Roadway agent."""

import argparse
import asyncio
import json
import sys
from os import environ

from .agents.base import AgentRunError
from .agents.roadway import RoadwayAgent
from .tools.road_trip import get_current_location, get_routes, road_trip_session


async def run_route(args: argparse.Namespace) -> int:
    with road_trip_session(live_location=args.live_location):
        origin = args.origin
        if args.live_location:
            location = await get_current_location()
            if location["status"] != "ok":
                print(
                    json.dumps(location | {"next_step": "Try again or pass --origin."})
                )
                return 1
            origin = location["reference"]
        result = get_routes(
            origin, args.destination, args.vehicle, args.stop, args.round_trip
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return int(result["status"] != "ok")


async def run_chat(args: argparse.Namespace) -> int:
    model_options = {}
    if args.ollama_model:
        environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
        try:
            from google.adk.models.lite_llm import LiteLlm
        except ImportError:
            print(
                "Use --group roadtrip-local-model to install the Ollama connector.",
                file=sys.stderr,
            )
            return 1
        model_options["model"] = LiteLlm(
            model=f"ollama_chat/{args.ollama_model}", api_base="http://127.0.0.1:11434"
        )
    agent = RoadwayAgent.for_terminal(**model_options)
    with road_trip_session(live_location=args.live_location):
        async with agent.create_runner() as runner:
            session = await agent.create_session(runner, user_id="terminal")
            while True:
                try:
                    message = (await asyncio.to_thread(input, "You: ")).strip()
                except EOFError:
                    print()
                    return 0
                if message == "/quit":
                    return 0
                if not message:
                    continue
                try:
                    print("Roadway: ", end="", flush=True)
                    async for text in agent.stream_text(
                        runner, session=session, message=message
                    ):
                        print(text, end="", flush=True)
                    print()
                except AgentRunError:
                    print(
                        "The model could not complete the turn. Check the model connection and try again."
                    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    route = commands.add_parser(
        "route", help="Run routing tools without a language model"
    )
    origin = route.add_mutually_exclusive_group(required=True)
    origin.add_argument("--origin", help="Name, OSM reference, or latitude,longitude")
    origin.add_argument(
        "--live-location",
        action="store_true",
        help="Request one location fix on this Mac",
    )
    route.add_argument("--destination", required=True)
    route.add_argument("--vehicle", choices=("car", "motorcycle"), required=True)
    route.add_argument("--stop", action="append", help="Add a waypoint in order")
    route.add_argument("--round-trip", action="store_true")

    chat = commands.add_parser(
        "chat", help="Chat with the Roadway agent in the terminal"
    )
    model = chat.add_mutually_exclusive_group(required=True)
    model.add_argument(
        "--gemini",
        action="store_true",
        help="Use the existing cloud model configuration",
    )
    model.add_argument(
        "--ollama-model", help="Use a tool-capable model running on local Ollama"
    )
    chat.add_argument(
        "--live-location",
        action="store_true",
        help="Enable the native location tool for requests from here",
    )
    args = parser.parse_args()
    try:
        return asyncio.run(
            run_route(args) if args.command == "route" else run_chat(args)
        )
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
