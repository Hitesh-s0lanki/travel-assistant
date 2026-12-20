# Travel Assistant

A multi-agent travel assistant for India built with **Google Agent Development Kit (ADK)**, **Gemini**, **ObjectGraph (OG) prompts**, and **Opik** for agent evaluations and prompt versioning. It plans railway, bus, flight, and road journeys through a streaming web chat and provides an offline road-trip planner.

## Features

- **Google ADK multi-agent orchestration** with four travel specialists, tool calling, concurrent task plans, and durable background workflows.
- **ObjectGraph prompts** with request-specific instruction selection, dependency resolution, a Markdown alternative, and side-by-side token estimates in the chat UI.
- **Agent evals** with live smoke, regression, and LLM-judged quality profiles covering routing, tool calls, travel constraints, follow-ups, and multi-agent coordination.
- **Opik integration** for publishing evaluation experiments, comparing case-level results, and versioning Markdown and OG prompts in the prompt library.
- **Travel tools** for Indian railway station lookup, official railway links, optional RailRadar data, and offline road routing using OpenStreetMap.
- **Streaming web chat** built with FastAPI, Next.js, and assistant-ui, with optional Cassandra session persistence.

## Project guide

- [Get started](#run-locally) and [launch the web frontend](#web-frontend).
- [Google ADK agent architecture](#agent-architecture) and [ObjectGraph prompt format](#choose-a-prompt-format).
- [Run agent evals](#run-agent-evals) and [publish results to Opik](#gpt-oss-judge-and-opik-dashboard).
- [Evaluation coverage and requirements](docs/evals-platform.md).

## Run locally

Requires Python 3.13+ and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
cp .env.example .env
uv run python -m uvicorn src.app:app --reload --env-file .env
```

The API runs at http://127.0.0.1:8000.

- `GET /` — API welcome message.
- `GET /health` — server health status.
- `/docs` — interactive API documentation.

## Web frontend

With FastAPI running and `GOOGLE_API_KEY` configured for the API process, start
the assistant-ui frontend in a second terminal. It requires Node.js 22+ and npm.

```sh
npm --prefix frontend ci
npm --prefix frontend run dev
```

Open [Travel Assistant](http://127.0.0.1:3000). Replies stream through the Next.js
proxy to FastAPI. Use the sidebar to start a new chat or return to a previous
conversation in the same tab. Reloading clears the sidebar. Set `RAILWAY_API_URL`
in the Next.js environment (or in `frontend/.env.local`) if FastAPI uses a
different base URL. The default is `http://127.0.0.1:8000`.

The frontend uses [Liquid Glass UI](https://liquidglass.onemorethink.dev/docs/installation)
on the welcome-screen composer, with the MIT-licensed registry source in
`frontend/app/liquid-glass/`. Starting a new chat from an existing conversation
uses [Sweep](https://liquidglass.onemorethink.dev/docs/sweep). Reduced motion and
browsers without the required graphics or transition support switch chats immediately.

Open **Prompt format** in the chat sidebar to choose between **ObjectGraph (OG)**
and **Markdown (MD)** for the next message. ObjectGraph is selected by default.
**Prompt efficiency** under each reply shows side-by-side instruction estimates, the difference, and an
expandable breakdown by agent. The estimate compares the same model calls at
four characters per token and includes shared guardrails. It runs locally
without a second request to the model.

## Offline road trips in the terminal

The terminal runner uses local route data and can calculate a trip without a model, web server, or API key. Start by building a graph and place index from a regional [Geofabrik extract](https://download.geofabrik.de/asia/india/western-zone/). Map data is © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).

```sh
mkdir -p .road-trip-data
curl -fL https://download.geofabrik.de/asia/india/western-zone-latest.osm.pbf \
  -o .road-trip-data/western-zone.osm.pbf
uv run --group roadtrip python -m src.road_trip_setup data .road-trip-data/western-zone.osm.pbf
uv run --group roadtrip python -m src.road_trip route \
  --origin osm:16174445 --destination Lonavala --vehicle car
```

The example uses the OSM ID for Pune city because the extract contains multiple places named Pune. For ambiguous names, the terminal prints matching references that can be passed to `--origin`, `--destination`, or `--stop`. Use `--vehicle motorcycle` or `--round-trip` as needed. The graph build takes several minutes and uses temporary disk space. Use `--output` to prepare a new dataset and set `ROAD_TRIP_DATA_DIR` to select it. The initial place index covers named settlement nodes and selected amenity and tourism nodes from the extract.

On macOS, compile the location helper and use it as the route origin. Allow location access if prompted. A denied or unavailable location can be replaced with `--origin`.

```sh
uv run --group roadtrip python -m src.road_trip_setup location
uv run --group roadtrip python -m src.road_trip route \
  --live-location --destination Lonavala --vehicle car
```

To chat with the agent, start local Ollama with a tool-capable model and replace `MODEL_NAME` with its installed name. Add `--live-location` to let the agent request a fix when you ask to start from here. Type `/quit` to exit.

```sh
uv run --group roadtrip --group roadtrip-local-model python -m src.road_trip chat \
  --ollama-model MODEL_NAME --live-location
```

The existing Gemini configuration is available through `uv run --group roadtrip --env-file .env python -m src.road_trip chat --gemini`. See the [road-trip implementation plan](docs/road-trip-planner.md) for tool behaviour and coverage.

## Stream a chat turn

Set `GOOGLE_API_KEY` in `.env` or in your shell before starting the server to use the Gemini API.
The agent defaults to `gemini-3.5-flash-lite`. Set `GEMINI_MODEL` to use a different model.

```sh
curl -N http://127.0.0.1:8000/chat \
  -H 'Content-Type: application/json' \
  -d '{"message":"I want to travel from Mumbai to Jodhpur tomorrow."}'
```

`POST /chat` sends server-sent events with JSON payloads. Read `conversation_id`
from the `session` event and include it in the next request body to continue
the chat. `session_id` is also accepted for existing clients.
Append each `text` event's `text` field as it arrives. The turn ends with `done`
on success or `error` on failure.

Send `prompt_format: "og"` or `prompt_format: "md"` to choose the format per
turn. If it is omitted, the server uses `AGENT_PROMPT_FORMAT`. Send
`include_usage: true` to receive a `usage` event immediately before `done`, with
provider counts and instruction comparisons by agent.

## API logs

The app writes JSON logs to standard error. Set `APP_LOG_LEVEL` to change the
default `INFO` level. Every HTTP response includes `X-Request-ID`. Use that ID
to find an HTTP failure or a chat turn outcome in the logs. Chat turn logs also
include the `conversation_id` and elapsed time. An SSE `error` after streaming
starts is logged as `chat_turn_failed` even though the response started with
HTTP `200`. Application logs omit chat bodies and exception messages.

## Persist chat history with Cassandra

```sh
docker compose up -d --wait cassandra
CASSANDRA_HOST=127.0.0.1 uv run uvicorn src.app:app --reload
```

FastAPI creates the schema at startup. Cassandra stores each conversation in
`irctc_chat.conversation_events`, ordered by `sequence`. The `event_json` column
contains complete ADK events, including user messages, model responses, tool
calls and results, execution metadata, and any thought summaries the provider
returns. The chat stream sends visible reply text. Live partial chunks are
combined into complete events by ADK. The setup uses one local user and a Docker
volume that survives container and API restarts. Without Cassandra, the API
uses SQLite sessions when background workflows are enabled and in-memory
sessions otherwise.

To look up a conversation, open `docker compose exec cassandra cqlsh` and run
this query with the ID from the `session` event.

```sql
SELECT sequence, author, event_json
FROM irctc_chat.conversation_events
WHERE conversation_id = '<conversation_id>';
```

## Agent architecture

`POST /chat` starts each turn with the Orchestrator, which writes the reply.
The specialist registry in [src/agents/registry.yaml](src/agents/registry.yaml)
defines the specialist IDs, descriptions, prompts, and tools. Startup validates
the registry, and the Orchestrator gets the available IDs and their descriptions
in either prompt format. It answers simple questions directly, delegates a
single task through `run_sub_agent(agent_id, input)`, and uses `create_plan` for
work that needs several tasks. Follow-ups share the chat history and can change
travel modes in the same conversation.

| Agent | Responsibilities |
| --- | --- |
| Railway Agent | Train planning, station lookup, official railway handoffs, and optional RailRadar data. |
| Bus Agent | Bus journey guidance, including boarding points and seat or sleeper preferences. |
| Flight Agent | Air travel guidance, including airport choices, connections, and baggage needs. |
| Roadway Agent | Planning guidance for driving, taxis, and car journeys. |

The Bus, Flight, and Roadway agents can resolve relative travel dates and
provide general guidance. Live search and booking integrations for these modes
are unavailable.

### Inline and background plans

`create_plan(goal, title, tasks)` runs inline by default. Each task specifies
`id`, `agent`, `title`, `task`, and optional `depends_on` IDs. The backend
validates the whole plan before dispatch, runs up to three specialists at a time
in each dependency wave, and passes earlier findings and missing-input statuses
to dependent tasks. Results are keyed by task ID and include status and error
type. The Orchestrator combines them and can use `extend_plan(plan_id, reason, tasks)`
up to twice for essential missing or failed work.

Inline plans publish `plan_progress` SSE events when the plan is created and
when tasks queue, start, or finish. Events include a plan ID, title, status,
Unix timestamp in seconds, and the task ID and title when applicable. The stream
sends a keep-alive comment after ten seconds without an event. Stop cancels
the current inline run.

Enable durable workflows by setting `TRAVEL_WORKFLOW_DATA=.travel-workflows` in
`.env` or starting FastAPI with:

```sh
TRAVEL_WORKFLOW_DATA=.travel-workflows uv run --locked uvicorn src.app:app --env-file .env
```

Use one API process per workflow directory on macOS or Linux. The directory holds the SQLite work
queue and, unless Cassandra is configured, the ADK session database. Keep the
directory and the same session backend across restarts. The API uses a single
local user and is intended for local use. Pending turns resume with the saved
prompt format and the agent configuration loaded by the restarted process.

Try asking for a background trip plan that compares rail and flight, then
plans a transfer based on the findings. The Orchestrator passes
`background: true` when the plan needs to run after disconnect, survive a
restart, or wait for an answer. The same task schema, wave scheduling, and
result format apply. Each round allows up to eight tasks. The worker saves
each result before the next wave and reuses completed tasks on restart.
ADK resumes the original invocation using the saved function-call ID.

An agent can use `request_human_input` for a free-text answer or a choice.
Requests stay open by default and can have an optional deadline. A saved
answer, cancellation, or expiry queues a continuation. If a specialist asked,
its continuation finishes before the plan can return to the Orchestrator.
These decisions guide travel planning. Booking handoffs stay on official
services.

The web chat streams progress, shows pending forms, and puts the resumed reply
in the chat. Reload the conversation URL to recover saved workflow progress,
forms, and replies. Earlier chat messages remain available to the agent.
The API also exposes:

- `GET /chat/{conversation_id}/workflows` for task statuses, timestamped
  progress events, pending forms, and saved replies. Form deadlines are Unix
  timestamps in seconds or `null`.
- `GET /chat/{conversation_id}/workflows/events` for an initial `workflow`
  snapshot followed by changes. It sends `done` once the conversation has
  no active workflow. Reopening the stream returns the latest saved snapshot.
- `POST /chat/{conversation_id}/workflows/{request_id}` with
  `{"status":"answered","value":"Morning"}` or `{"status":"cancelled"}`.
  Use the plan ID from the status response to cancel that round. Repeated
  submissions return the first saved decision.

With workflows enabled, the `session` SSE event includes `workflows: true`.
A turn that pauses sends a `workflow` snapshot before optional `usage` and
`done`. Fetch the saved state or use the browser to receive the continuation.
While the workflow is active, new chat messages for that conversation return
HTTP 409. Submit the pending form or let the workflow finish first.

### Choose a prompt format

ObjectGraph (`.og`) is the default for the API and terminal chat.
Set `AGENT_PROMPT_FORMAT=md` before starting the process to load the full Markdown
instructions. In Python, pass `prompt_format="md"` or `prompt_format="og"` when
creating an agent. An explicit format on `Orchestrator` also applies to its default
specialists.

ObjectGraph files are parsed at agent startup. Before each model call, the agent
selects nodes using the current request and the index's case-insensitive node
names and keyword phrases. If the request has no match, it looks for the most
recent matching user message in the session. Every call includes the `always` nodes, any transitive
`requires` dependencies, and the shared guardrails. A specialist uses the
delegated request as its input. The index stays in the application.

### Add an agent

Subclass `BaseAgent` from `src.agents` and set its `name`, `description`, and
`tools`. Put matching Markdown and ObjectGraph files in `src/agents/prompts/`
and set `prompt_file` to their shared name, such as `railway.md`. In the graph's
index, use `always` for instructions that apply to every request and `all` with
keywords for instructions selected on demand. Use `->[:requires] node_id` in a
node's `::edges` section to include prerequisites. `BaseAgent` appends the
guardrails for the selected format. ADK accepts typed Python functions, tool
objects, and toolsets. Add orchestrator specialists to `src/agents/registry.yaml`
and register their implementations and tool names in `src/agents/registry.py`.
Use `create_runner()` and `create_session()` for standalone runs. Use `stream_text()`
for text chunks and `stream_events()` to inspect tool calls and results. Pass a
session service to `create_runner()` to use a different session backend.

Define tools in `src/tools/` and register them in the agent's `tools` field.

| Tool | What it does |
| --- | --- |
| `get_india_datetime` | Resolves relative travel dates in India. |
| `search_stations` | Finds station codes by city, station name, or code. |
| `find_nearby_stations` | Lists stations within an approximate straight-line radius of a known station. |
| `get_official_railway_link` | Opens the official page for booking, schedules and running status, or PNR enquiry. |

The station tools use a bundled offline snapshot from [Indian Railway Data](https://github.com/prasenjit-27/Indian-Railway-Data/tree/1dc0ddbc6a06b09ef69d4825ff3127c1f29640fa)
under the [MIT license](src/tools/data/LICENSE). The snapshot keeps station codes,
names, addresses, and usable coordinates. The former codes `BCT` and `CSTM`
resolve to `MMCT` and `CSMT`, respectively, using references from [Western Railway](https://wr.indianrailways.gov.in/cris/uploads/files/1747654690625-ZDMP_Part-II%202025.pdf)
and [Central Railway](https://rb.indianrailways.gov.in/uploads/directorate/civil_engg/pdf/2022/CR%20CSTM%20Mumbai%20Divn%20Map%202022.pdf).
The locality for [Lokmanya Tilak Terminus](https://cr.indianrailways.gov.in/ministry/our-department/preview/217)
comes from Central Railway's Mumbai Division listing.
Other directory entries may be outdated or incomplete. Nearby results include
stations based on distance alone. Check the official service for trains that
stop there and for a practical transfer route.

### Enable train data

For independent railway data, get a [RailRadar developer key](https://railradar.in/docs/quickstart),
set `RAILRADAR_API_KEY` in the server's `.env`, and restart the API with
`--env-file .env`. This enables three optional tools.

| Tool | RailRadar endpoint |
| --- | --- |
| `search_direct_trains` | [Trains between stations](https://railradar.in/docs/trains-between-stations) |
| `get_train_fare` | [Ticket fare estimate](https://railradar.in/docs/train-fare) |
| `get_seat_availability_forecast` | [Seat availability forecast](https://railradar.in/docs/seat-availability) |

RailRadar is an independent provider. Fare and seat forecast requests require
access to their respective endpoints. If RailRadar denies access, the assistant
can direct the traveller to IRCTC to check fares and availability and complete
any booking. The tools for the offline station directory
and official enquiry links are available without a RailRadar key. Direct
official API access requires a separate IRCTC integration through its
[Train Information Enquiry Scheme](https://contents.irctc.co.in/en/TIES_Policy.pdf).

## Run tests

Run the core tests with `uv run --locked python -m pytest`. The chat tests use
a simulated Gemini model and exercise the real ADK runner. The full suite adds
Cassandra persistence and restart checks and an offline routing graph built from
a small synthetic map. Start Cassandra and run the full suite with coverage.

```sh
docker compose up -d --wait cassandra
TEST_CASSANDRA_HOST=127.0.0.1 uv run --locked --group roadtrip \
  python -m pytest --cov=src \
  --cov-branch --cov-report=term-missing
```

Use `-m cassandra` to run just the Cassandra cases. `TEST_CASSANDRA_PORT`
defaults to `9042`.

GitHub Actions runs the full suite and the k6 chat smoke test on Linux when code
is pushed or a pull request is opened or updated. A separate macOS job runs the
offline road-trip and location-helper tests.

## Run the chat load test

With Cassandra running, start the test API in one terminal and run k6 in another.

```sh
CASSANDRA_HOST=127.0.0.1 APP_LOG_LEVEL=WARNING uv run --locked python -m uvicorn \
  --app-dir tests load.server:app --port 8000
```

```sh
k6 run tests/load/chat.js
```

The default is five concurrent virtual users, each making ten two-turn
conversations. The test requires every iteration to complete, all SSE checks
to pass, and the p95 time for a complete HTTP response to stay below one second.
Set `VUS`, `ITERATIONS`, or `BASE_URL` to override the defaults. This measures
the API and Cassandra with a simulated model.

## Run agent evals

Run these from the repository root with `GOOGLE_API_KEY` configured in `.env`.
Omit `--env-file .env` if the key is already exported.

```sh
uv run --locked python -m tests.evals.run --profile regression --list
uv run --locked --env-file .env python -m tests.evals.run --profile smoke
uv run --locked --env-file .env python -m tests.evals.run --profile regression
uv run --locked --env-file .env python -m tests.evals.run --profile quality
```

| Profile | Checks |
| --- | --- |
| `smoke` | Five live routing cases for the orchestrator. |
| `regression` | Smoke cases plus specialist, date, follow-up, comparison, tool-result guardrail, and homepage trip suggestion checks. |
| `quality` | Regression checks plus one structured Gemini judgment per case that passes the deterministic checks. |

The command returns a failing exit status when a case fails or a judge request
errors. The JSON report includes tool calls, their results, final replies, turn
latency, and reported token usage for synthetic test cases. To focus a run,
repeat `--case CASE_ID`. To rescore a recorded run without calling the agents,
use `--replay` and write the results to a different file.

```sh
uv run --locked python -m tests.evals.run --profile regression \
  --replay .eval-results/report.json --output .eval-results/replay.json
```

Add `--env-file .env` and use `--profile quality` when you want fresh judgments
on a replay. Set `--max-model-calls`, `--max-judge-calls`, and `--timeout` to
limit logical model requests and time spent per turn or judgment.
`EVAL_JUDGE_MODEL` or `--judge-model` selects the Gemini judge. Optional
`--rates PATH` accepts a JSON map keyed by model name with
`input_usd_per_million` and `output_usd_per_million` fields. Estimates use
reported tokens and simple rates. They exclude provider adjustments, tool
costs, and infrastructure.

### GPT-OSS judge and Opik dashboard

The four homepage suggestions use the same prompt text in the web app and in
the eval suite. Regression checks routing, completed plans, and key trip
details. Quality also judges the final answer against each trip's constraints.
Run only those cases and publish their report to Opik with:

```sh
uv run --locked --env-file .env python -m tests.evals.run --profile quality \
  --case suggestion_compare_train_flight --case suggestion_goa_weekend \
  --case suggestion_mysuru_coorg --case suggestion_family_road_trip \
  --output .eval-results/trip-suggestions-quality.json
uv run --locked --env-file .env python -m tests.evals.publish_opik \
  .eval-results/trip-suggestions-quality.json
```

To compare judges without rerunning the agents, first save a regression report,
then use it as input to the `quality` profile with `--judge-provider openrouter`.
Set `OPENROUTER_API_KEY` in `.env`. The default judge is `openai/gpt-oss-20b`,
with `openai/gpt-oss-120b` handling the mode switch, rail-versus-bus comparison,
and station tool-result guardrail cases. Override them with `EVAL_PRIMARY_MODEL`
and `EVAL_ADVANCED_MODEL`. Judge replay through OpenRouter only needs the
OpenRouter key. A live agent run still needs the Gemini key.

```sh
uv run --locked --env-file .env python -m tests.evals.run --profile quality \
  --judge-provider openrouter --replay .eval-results/report.json \
  --output .eval-results/gpt-oss.json
uv run --locked --env-file .env python -m tests.evals.publish_opik .eval-results/gpt-oss.json
```

For [Opik Cloud](https://www.comet.com/opik), set `OPIK_API_KEY` and
`OPIK_WORKSPACE`. For a [local Opik deployment](https://www.comet.com/docs/opik/self-host/local_deployment/),
set `OPIK_URL_OVERRIDE=http://localhost:5173/api`. The default project is
`travel-assistant-evals`. Use `OPIK_PROJECT_NAME` to change it. Publish only
synthetic eval reports. The publisher adds the experiment ID and direct URL to
the JSON report. Retrying an interrupted upload reuses the experiment and
publishes only the missing case results. Open the link or find the run under
**Evaluation → Experiments**.

To publish the Markdown and ObjectGraph agent prompts to the project’s
**Development → Prompt library**, run:

```sh
uv run --locked --env-file .env python -m tests.evals.publish_prompts
```

Each file in `src/agents/prompts/` has its own prompt entry. Re-run the command
after editing the files to record new versions. Opik reuses the latest version
when its content is unchanged. The running agents load the repository files.
To use a version edited or restored in Opik, copy its text into the corresponding
file and verify the paired prompt formats before restarting the API.

The **Live agent evals** GitHub Actions workflow runs smoke checks Monday
through Saturday and quality checks Sunday. Add the `GOOGLE_API_KEY`
repository secret to enable the schedule or use **Run workflow** to select a
profile. Choose `openrouter` for a manual `quality` run and add the
`OPENROUTER_API_KEY` repository secret. Set the repository variable
`EVAL_JUDGE_PROVIDER=openrouter` to use GPT-OSS on the weekly schedule after
comparing judges. To publish from CI, set the `OPIK_WORKSPACE` repository
variable and the `OPIK_API_KEY` repository secret for cloud, or set the
`OPIK_URL_OVERRIDE` variable to a self-hosted endpoint reachable from GitHub
Actions. `OPIK_PROJECT_NAME` is an optional repository variable. A successful
upload adds **Open this experiment in Opik** to the run summary, including when
eval cases fail. Each run lists case outcomes and saves the full report for 14
days. Existing push and PR tests run without paid model calls. See the
[evaluation coverage and requirements](docs/evals-platform.md).
