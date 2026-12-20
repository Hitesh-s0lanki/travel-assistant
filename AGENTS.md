# Travel Assistant repository guide

This guide applies to the whole repository. It is for coding agents working on the project. The travel assistant's runtime instructions live in `src/agents/prompts/`.

## User-facing replies

- Keep progress updates and final replies brief. Lead with the answer or result. Include only details the user needs to understand the outcome, verify it, or act. Expand when the user asks for more detail.
- Use plain language and short paragraphs. Use a few bullets for distinct points and link directly to changed files when helpful. Summarize verification and meaningful blockers in one line when possible.
- End every final reply with a separate **Next step** line. Give one concrete action or decision if any remains. Use **Next step** — No action needed. when the work is complete. Finish any authorized follow-up yourself before replying.

## Where to work

| Area | Entry points |
| --- | --- |
| API and observability | `src/app.py` for FastAPI and chat streaming, `src/config/` for error handling and structured logs |
| Chat sessions | `src/clients/cassandra_sessions.py` for persistent ADK events. The API uses in-memory sessions when `CASSANDRA_HOST` is unset. |
| Agents and prompts | `src/agents/orchestrator.py` for specialist routing, `src/agents/base.py` for shared behavior, `src/agents/prompts/` for Markdown and ObjectGraph prompts |
| Travel tools | `src/tools/` for India-local dates, station lookup, official railway links, optional RailRadar data, and offline routing |
| Web frontend | `frontend/app/` for the Next.js and assistant-ui app. The browser streams through `/api/chat` to FastAPI. |
| Offline road trips | `src/road_trip.py` for the CLI, `src/road_trip_setup.py` for data and location-helper setup, `src/tools/road_trip.py` for routing and session-scoped location |

Read the relevant skill before editing that area.

- [Edit travel agent prompts](.agents/skills/edit-travel-prompts/SKILL.md) for routing, tool registration, prompt behavior, and eval coverage.
- [Maintain chat streaming](.agents/skills/maintain-chat-streaming/SKILL.md) for the SSE contract, session handling, usage events, and the Next.js proxy.
- For offline routing changes, use the [road-trip planner documentation](docs/road-trip-planner.md).

## Working rules

- Keep changes focused and preserve existing user edits. Use the public API, web adapter, or CLI entry point to verify behavior that users rely on.
- Preserve Markdown and ObjectGraph behavior when changing runtime instructions. The Orchestrator owns the visible chat reply and consults specialists through ADK tools.
- Use India-local dates for relative travel requests. Use verified tool results for current fares, schedules, seat availability, and booking status. Present RailRadar fares and forecasts with their provider caveats, and keep booking handoffs on official services.
- Keep deterministic tests independent of live providers. Use the simulated ADK model and synthetic routing data already in `tests/`. Use live Gemini or RailRadar only when the task calls for live verification.
- Use `.env.example` as the configuration reference. Keep credentials, chat bodies, raw exception messages, and precise location out of logs and shared artifacts. Keep local datasets and eval reports in the existing ignored directories.
- If a change affects setup, configuration, or a public contract, update the matching documentation in [README.md](README.md). Keep `uv.lock` or `frontend/package-lock.json` in sync when changing dependencies.

## Local setup and checks

Use Python 3.13 with `uv` and Node.js 22+ with npm. Run commands from the repository root. See [README.md](README.md) for server startup, environment variables, and live eval commands.

| Scope | Command |
| --- | --- |
| Python tests | `uv run --locked python -m pytest` |
| Offline routing, including the synthetic graph build | `uv run --locked --group roadtrip python -m pytest tests/test_road_trip.py tests/test_road_trip_cli.py` |
| Frontend setup | `npm --prefix frontend ci` |
| Frontend verification | `npm --prefix frontend run typecheck` and `npm --prefix frontend run build` |

For Cassandra integration, run `docker compose up -d --wait cassandra`, then run `TEST_CASSANDRA_HOST=127.0.0.1 uv run --locked python -m pytest -m cassandra`. The [test workflow](.github/workflows/tests.yml) also covers k6 and macOS road-trip checks.

Run the checks relevant to the change. Report what ran and any skips or blockers that affect verification.
