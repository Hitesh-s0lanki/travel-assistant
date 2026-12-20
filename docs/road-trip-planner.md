# Road trip planner using local agent tools

Extend the existing `RoadwayAgent` with Google ADK Python function tools. Run it directly through the existing ADK runner in a terminal session. Register the tools in `src/agents/roadway.py` and keep route calculations in `src/tools/`. Use local files and libraries for road-trip data. The demo requires no web UI, new HTTP endpoint, external map API or separate tool server.

## First implementation

The [terminal runner](../src/road_trip.py) supports direct routing and conversation with the Roadway agent. The [setup command](../src/road_trip_setup.py) builds the local graph and SQLite index from an OSM extract and compiles the macOS helper. See the [README](../README.md#offline-road-trips-in-the-terminal) for commands.

The Western Zone extract was built locally and verified on Pune–Lonavala and Pune–Panaji. A live Mac location fix also produced an offline route to Lonavala. Local checks covered motorcycle round trips, route-based destination ranking, fuel-stop detours and a budget with sample fuel inputs. The agent's multi-tool flow is covered by a test model. The first itinerary implementation groups verified legs by a daily driving cap and asks for an overnight waypoint if an individual leg is too long. Destination suggestions currently rank nearby named towns and cities by drive time. Attraction preferences, visit-duration scheduling and automatic waypoint optimisation remain follow-ups.

## What the agent does

1. For “plan a road trip from here,” call `get_current_location()` to request a single location fix from the Mac running the agent. For a named origin, use `search_location()`. If the device fix is denied, times out or is too coarse, ask for a city, landmark or coordinates.
2. If the destination is known, resolve it and confirm ambiguous matches. If the user wants ideas, ask for one useful constraint such as a weekend, maximum drive time or preferred activity. Rank nearby destinations by travel time on the road network.
3. Calculate the route with the requested vehicle profile. Ask which type of bike if ambiguous. Add stops using a real driving detour estimate and keep user-specified waypoints in their original order unless the user asks to optimise them.
4. Create the day plan and budget from route legs, stop durations, daily driving limits and known prices. Return a readable summary and structured route results through the existing runner. Use `get_india_datetime` for relative dates.

## Tools and their dependencies

| Agent tool | Local dependency | Returns |
| --- | --- | --- |
| `get_current_location()` | Small native macOS helper using Core Location from the interactive user session. Request one fix with a timeout. [Apple Core Location](https://developer.apple.com/documentation/corelocation/cllocationmanager/requestlocation()) | Source, freshness, accuracy and an internal origin reference. Keep exact coordinates in local, short-lived state. |
| `search_location(query)` | SQLite search index built from named settlements and selected point-of-interest nodes in the pilot OpenStreetMap extract. | Matching names, place types and stable place references. Routing tools also accept coordinates directly. |
| `suggest_destinations(origin, preferences)` | Local candidate index and Valhalla travel-time matrix. | Candidate destinations rated by driving time and the user's preferences. [Valhalla Python Actor](https://valhalla.github.io/valhalla/bindings/python/api/actor/) |
| `get_routes(origin, destination, vehicle, stops)` | In-process `pyvalhalla` Python binding and local graph tiles built from a Geofabrik extract. Use `auto` or `motorcycle`. | Distance, drive time, legs, geometry and any available alternatives. Test motorcycle access rules on representative roads. [Valhalla Python bindings](https://valhalla.github.io/valhalla/bindings/python/), [Geofabrik India](https://download.geofabrik.de/asia/india/index.html) |
| `find_route_stops(route_id, categories)` | SQLite spatial index populated from the same extract, with Valhalla for road access and detour checks. | Fuel, food, toilets and attractions ranked by extra driving time. Mark missing opening hours as unknown. |
| `build_itinerary(route_id, dates, preferences)` | Python scheduling with route legs, breaks, visit durations and a daily driving cap. Valhalla's local matrix can support optional waypoint reordering. | Daily route legs, stop timings and scheduling conflicts. |
| `estimate_trip_cost(route_id, mileage, fuel_price, expenses)` | Python calculations with user-entered or explicitly dated local price inputs. | Fuel cost, estimated total and unknown items. Use full return distance for round trips. |

Tools can share Python functions under the hood. The model uses typed outcomes such as `needs_location`, `needs_place_choice`, `outside_coverage` and `no_route` to determine what to ask next. Exact device coordinates, the route shape and precise navigation links stay in local state unless explicitly needed by the caller. The model can work with place references and route summaries.

Use the current Gemini configuration only when running the agent with the existing cloud model. For a no-key local run, use a tool-capable model with ADK's Ollama integration and test its function calling. The road-trip tools themselves use local data in either case. Live traffic, closures, exact toll fees, verified business hours and live fuel rates are outside the offline dataset. [ADK model integrations](https://adk.dev/agents/models/litellm/)

## Build and verify

1. **Terminal run and live origin.** Reuse `BaseAgent.create_runner()` with an in-memory session. Build the Core Location helper, register the tool and test allowed, denied, unavailable, timed-out and approximate results on the Mac. The permission applies to the machine running the agent. A live test requires the user to allow the operating system's location request if prompted. Use a typed location or a public test point for automated checks.
2. **Prepare local data.** Download an extract that covers Maharashtra, Goa and the roads between them. Build the Valhalla tiles and SQLite place and POI indexes, and record the extract date. The current workspace host reports Apple silicon, which is supported by the published `pyvalhalla` wheel. [pyvalhalla package files](https://pypi.org/project/pyvalhalla/)
3. **Complete the first trip.** Resolve a destination, produce verified route distance and drive time, and return a text summary. Test Pune–Lonavala for car and motorcycle, then a Maharashtra–Goa route to verify graph coverage.
4. **Add discovery, stops and itinerary.** Test “suggest a weekend trip from here,” fixed stops, denials, uncertain place names, overnight splits, unavailable prices and return-trip budgets. Run the repository tests for existing agent behaviour after connecting the tools.
