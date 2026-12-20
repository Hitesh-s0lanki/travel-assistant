import asyncio
import json
from typing import ClassVar
from uuid import uuid4

import pytest
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from src.agents import Orchestrator
from src.app import app
from tests.conftest import live_client


class WorkflowModel(BaseLlm):
    model: str = "workflow-test"
    requests: ClassVar[list[str]] = []
    resumed: ClassVar[list[str]] = []

    async def generate_content_async(self, llm_request, stream=False):
        latest = llm_request.contents[-1].parts[0]
        response = latest.function_response

        def call(name, args):
            return types.Part.from_function_call(name=name, args=args)

        if response:
            self.resumed.append(response.name)
            if (
                response.name == "create_plan"
                and response.response["status"] == "completed"
            ):
                assert {
                    key: task["result"]
                    for key, task in response.response["results"].items()
                } == {
                    "flight": "Morning flight.",
                    "bus": "Bus checked.",
                    "drive": "Drive checked.",
                }
                part = call(
                    "extend_plan",
                    {
                        "plan_id": response.response["plan_id"],
                        "reason": "Check the missing train connection.",
                        "tasks": [
                            {
                                "id": "train",
                                "title": "Check train",
                                "agent": "railway_assistant",
                                "task": "Check train",
                            }
                        ],
                    },
                )
            elif (
                response.name == "request_human_input"
                and response.response["status"] == "answered"
            ):
                part = types.Part(text=f"{response.response['value']} flight.")
            elif response.name == "extend_plan":
                part = types.Part(text="Trip plan ready.")
            else:
                part = types.Part(text=f"Status {response.response['status']}.")
        else:
            request = latest.text
            self.requests.append(request)
            if request == "Plan in background":
                part = call(
                    "create_plan",
                    {
                        "title": "Plan the trip",
                        "goal": "Compare options and plan a transfer.",
                        "background": True,
                        "tasks": [
                            {
                                "id": "flight",
                                "title": "Check flight",
                                "agent": "flight_agent",
                                "task": "Check flight",
                            },
                            {
                                "id": "bus",
                                "title": "Check bus",
                                "agent": "bus_agent",
                                "task": "Check bus",
                            },
                            {
                                "id": "drive",
                                "title": "Check drive",
                                "agent": "roadway_agent",
                                "task": "Check drive",
                                "depends_on": ["flight"],
                            },
                        ],
                    },
                )
            elif request == "Check flight":
                part = call(
                    "request_human_input",
                    {
                        "question": "When should we fly?",
                        "choices": ["Morning", "Evening"],
                    },
                )
            elif request in {"Wait for a decision", "Wait with deadline"}:
                args = {"question": "Continue?"}
                if request == "Wait with deadline":
                    args["deadline_hours"] = 1
                part = call("request_human_input", args)
            elif request.startswith("Check drive"):
                assert "Morning flight." in request
                part = types.Part(text="Drive checked.")
            elif request == "Check bus":
                part = types.Part(text="Bus checked.")
            elif request == "Check train":
                part = types.Part(text="Train checked.")
            else:
                part = types.Part(text="Quick answer.")

        yield LlmResponse(content=types.Content(role="model", parts=[part]))


@pytest.fixture
def workflow_model(monkeypatch, tmp_path, request):
    monkeypatch.setenv("TRAVEL_WORKFLOW_DATA", str(tmp_path))
    monkeypatch.delenv("CASSANDRA_HOST", raising=False)
    if getattr(request, "param", None) == "cassandra":
        host, port = request.getfixturevalue("cassandra_address")
        monkeypatch.setenv("CASSANDRA_HOST", host)
        monkeypatch.setenv("CASSANDRA_PORT", str(port))
    WorkflowModel.requests = []
    WorkflowModel.resumed = []

    def agent(**options):
        model = WorkflowModel()
        root = Orchestrator(model=model, **options)
        for tool in root.specialists.values():
            tool.agent.model = model
        return root

    monkeypatch.setattr("src.app.Orchestrator", agent)
    return WorkflowModel


async def wait_for(client, path, condition):
    async with asyncio.timeout(10):
        while True:
            response = await client.get(path)
            response.raise_for_status()
            status = response.json()
            if condition(status):
                return status
            await asyncio.sleep(0.1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "workflow_model",
    [
        "sqlite",
        pytest.param("cassandra", marks=pytest.mark.cassandra),
    ],
    indirect=True,
)
async def test_background_plan_resumes_specialist_then_parent_after_restart(
    workflow_model,
    parse_sse,
):
    async with live_client() as client:
        events = parse_sse(
            await client.post(
                "/chat",
                json={
                    "message": "Plan in background",
                    "prompt_format": "og",
                },
            )
        )
        assert [event for event, _ in events] == ["session", "workflow", "done"]
        conversation = events[0][1]["conversation_id"]
        path = f"/chat/{conversation}/workflows"
        waiting = await wait_for(
            client,
            path,
            lambda s: s["requests"] and s["plans"][0]["tasks"][1]["status"] == "done",
        )
        assert [task["status"] for task in waiting["plans"][0]["tasks"]] == [
            "waiting",
            "done",
            "queued",
        ]
        assert [
            (event["task_id"], event["status"])
            for event in waiting["plans"][0]["events"]
        ][:4] == [
            (None, "created"),
            ("flight", "queued"),
            ("bus", "queued"),
            ("drive", "queued"),
        ]
        request = waiting["requests"][0]
        assert request["expires_at"] is None

    async with live_client() as client:
        waiting = await wait_for(client, path, lambda s: bool(s["requests"]))
        assert waiting["requests"][0] == request
        url = f"{path}/{request['id']}"
        invalid = await client.post(
            url, json={"status": "answered", "value": "Midnight"}
        )
        assert invalid.status_code == 422
        for _ in range(2):
            response = await client.post(
                url, json={"status": "answered", "value": "Morning"}
            )
            assert response.json() == {"status": "answered", "value": "Morning"}
        done = await wait_for(client, path, lambda s: not s["active"])
        assert [update["answer"] for update in done["updates"]] == ["Trip plan ready."]
        assert len(done["plans"]) == 2
        assert done["plans"][0]["plan_id"] == done["plans"][1]["plan_id"]
        assert workflow_model.resumed == [
            "request_human_input",
            "create_plan",
            "extend_plan",
        ]
        call_ids = set()
        runner = app.state.runner
        for pending in app.state.workflows.pending("local", conversation):
            session = await runner.session_service.get_session(
                app_name=runner.app_name,
                user_id="local",
                session_id=pending["session_id"],
            )
            call_id = pending["call_id"]
            call_ids.add(call_id)
            assert (
                sum(
                    call.id == call_id
                    for event in session.events
                    for call in event.get_function_calls()
                )
                == 1
            )
            assert (
                sum(
                    result.id == call_id
                    for event in session.events
                    if event.author == "user"
                    for result in event.get_function_responses()
                )
                == 1
            )
        assert len(call_ids) == 3
        assert workflow_model.requests.count("Check bus") == 1
        followup = parse_sse(
            await client.post(
                "/chat",
                json={
                    "message": "Thanks",
                    "conversation_id": conversation,
                    "prompt_format": "md",
                },
            )
        )
        assert [event for event, _ in followup] == ["session", "text", "done"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ("Wait for a decision", "cancelled"),
        ("Wait with deadline", "expired"),
    ],
)
async def test_cancel_and_expire_root_request(
    workflow_model, parse_sse, monkeypatch, prompt, expected
):
    async with live_client() as client:
        events = parse_sse(await client.post("/chat", json={"message": prompt}))
        path = f"/chat/{events[0][1]['conversation_id']}/workflows"
        pending = await wait_for(client, path, lambda s: bool(s["requests"]))
        request = pending["requests"][0]
        if expected == "expired":
            monkeypatch.setattr(
                "src.workflows.worker.time", lambda: request["expires_at"] + 1
            )
        else:
            response = await client.post(
                f"{path}/{request['id']}", json={"status": "cancelled"}
            )
            assert response.json() == {"status": "cancelled"}
        done = await wait_for(client, path, lambda s: not s["active"])
        assert [update["answer"] for update in done["updates"]] == [
            f"Status {expected}."
        ]


@pytest.mark.asyncio
async def test_restart_after_adk_completed_continuation(
    workflow_model, parse_sse, monkeypatch
):
    from src.workflows.worker import WorkflowWorker

    finished = asyncio.Event()
    original = WorkflowWorker._drain

    async def stop_before_publishing(worker, *args, **kwargs):
        await original(worker, *args, **kwargs)
        finished.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(WorkflowWorker, "_drain", stop_before_publishing)
    async with live_client() as client:
        events = parse_sse(
            await client.post("/chat", json={"message": "Wait for a decision"})
        )
        path = f"/chat/{events[0][1]['conversation_id']}/workflows"
        pending = await wait_for(client, path, lambda s: bool(s["requests"]))
        url = f"{path}/{pending['requests'][0]['id']}"
        response = await client.post(
            url, json={"status": "answered", "value": "Morning"}
        )
        assert response.status_code == 200
        async with asyncio.timeout(5):
            await finished.wait()
        assert (await client.get(path)).json()["updates"] == []

    monkeypatch.setattr(WorkflowWorker, "_drain", original)
    async with live_client() as client:
        done = await wait_for(client, path, lambda s: not s["active"])
        assert [update["answer"] for update in done["updates"]] == ["Morning flight."]
        assert workflow_model.resumed == ["request_human_input"]


@pytest.mark.asyncio
async def test_cancel_plan_closes_specialist_form(workflow_model, parse_sse):
    async with live_client() as client:
        events = parse_sse(
            await client.post("/chat", json={"message": "Plan in background"})
        )
        path = f"/chat/{events[0][1]['conversation_id']}/workflows"
        pending = await wait_for(client, path, lambda s: bool(s["requests"]))
        plan, request = pending["plans"][0], pending["requests"][0]
        url = f"{path}/{plan['id']}"
        response = await client.post(url, json={"status": "cancelled"})
        assert response.json()["status"] == "cancelled"
        assert response.json()["results"]["drive"]["status"] == "cancelled"
        done = await wait_for(client, path, lambda s: not s["active"])
        assert done["requests"] == []
        assert done["plans"][0]["status"] == "cancelled"
        assert [update["answer"] for update in done["updates"]] == ["Status cancelled."]
        response = await client.post(
            f"{path}/{request['id']}",
            json={"status": "answered", "value": "Morning"},
        )
        assert response.json() == {"status": "cancelled"}
        assert workflow_model.resumed == ["create_plan"]


def task(task_id, agent, instruction, depends_on=()):
    return {
        "id": task_id,
        "agent": agent,
        "title": f"Check {task_id}",
        "task": instruction,
        "depends_on": list(depends_on),
    }


class InlinePlanModel(WorkflowModel):
    parallel: ClassVar[asyncio.Event]
    started: ClassVar[set[str]]
    flight_failed: ClassVar[bool]

    async def generate_content_async(self, llm_request, stream=False):
        latest = llm_request.contents[-1].parts[0]
        response = latest.function_response
        request = latest.text or ""

        def plan(name, **args):
            return types.Part.from_function_call(name=name, args=args)

        if request.startswith("Compare onward journeys"):
            part = plan(
                "create_plan",
                title="Compare onward journeys",
                goal="Use the same arrival time.",
                background=request.endswith("in background"),
                tasks=[
                    task("source", "railway_assistant", "Check arrival"),
                    task("bus", "bus_agent", "Compare bus", ["source"]),
                    task("flight", "flight_agent", "Compare flight", ["source"]),
                    task("road", "roadway_agent", "Compare road", ["bus", "flight"]),
                ],
            )
        elif request == "Try a cycle":
            part = plan(
                "create_plan",
                title="Cycle",
                goal="Reject a cycle.",
                tasks=[
                    task("a", "bus_agent", "Do not start", ["b"]),
                    task("b", "flight_agent", "Do not start", ["a"]),
                ],
            )
        elif request == "Check arrival":
            part = types.Part(text="Arrives at 08:00.")
        elif request.startswith(("Compare bus", "Compare flight")):
            assert "Arrives at 08:00." in request
            self.started.add(request.splitlines()[0])
            if len(self.started) == 2:
                self.parallel.set()
            async with asyncio.timeout(5):
                await self.parallel.wait()
            if request.startswith("Compare flight"):
                type(self).flight_failed = True
                yield LlmResponse(error_code="test_provider_error")
                return
            part = types.Part(text="Bus option checked.")
        elif request.startswith("Compare road"):
            assert self.flight_failed
            assert "Bus option checked." in request
            assert "Unavailable (failed)" in request
            part = types.Part(text="Road option checked.")
        elif request == "Retry flight only":
            part = types.Part(text="Flight checked after retry.")
        elif (
            response and response.name == "create_plan" and "error" in response.response
        ):
            assert "acyclic" in response.response["error"]
            part = types.Part(text="Invalid plan.")
        elif response and response.name == "create_plan":
            results = response.response["results"]
            assert results["flight"]["error_type"] == "specialist_error"
            assert results["bus"]["result"] == "Bus option checked."
            assert results["road"]["result"] == "Road option checked."
            part = plan(
                "extend_plan",
                plan_id=response.response["plan_id"],
                reason="Recover missing flight.",
                tasks=[task("flight", "flight_agent", "Retry flight only")],
            )
        elif response and response.name == "extend_plan":
            assert response.response["results"] == {
                "flight": {
                    "status": "done",
                    "result": "Flight checked after retry.",
                    "error_type": None,
                }
            }
            part = types.Part(text="Combined travel options.")
        else:
            raise AssertionError(f"Unexpected request: {request}")
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["inline", "inline_with_worker", "durable"])
async def test_plan_waves_progress_and_failed_task_recovery(
    monkeypatch,
    tmp_path,
    parse_sse,
    mode,
):
    monkeypatch.delenv("CASSANDRA_HOST", raising=False)
    monkeypatch.delenv("TRAVEL_WORKFLOW_DATA", raising=False)
    if mode != "inline":
        monkeypatch.setenv("TRAVEL_WORKFLOW_DATA", str(tmp_path))
    InlinePlanModel.parallel = asyncio.Event()
    InlinePlanModel.started = set()
    InlinePlanModel.flight_failed = False

    def agent(**options):
        model = InlinePlanModel()
        root = Orchestrator(model=model, **options)
        for tool in root.specialists.values():
            tool.agent.model = model
        return root

    monkeypatch.setattr("src.app.Orchestrator", agent)
    async with live_client() as client:
        cycle = parse_sse(await client.post("/chat", json={"message": "Try a cycle"}))
        assert cycle[1:] == [("text", {"text": "Invalid plan."}), ("done", {})]
        message = "Compare onward journeys"
        if mode == "durable":
            message += " in background"
        events = parse_sse(await client.post("/chat", json={"message": message}))
        if mode == "durable":
            path = f"/chat/{events[0][1]['conversation_id']}/workflows"
            done = await wait_for(client, path, lambda s: not s["active"])
            assert [update["answer"] for update in done["updates"]] == [
                "Combined travel options."
            ]
            original, extension = done["plans"]
            assert [task["status"] for task in original["tasks"]] == [
                "done",
                "done",
                "failed",
                "done",
            ]
            assert [task["key"] for task in extension["tasks"]] == ["flight"]
            return
        assert events[-2:] == [
            ("text", {"text": "Combined travel options."}),
            ("done", {}),
        ]
        progress = [payload for event, payload in events if event == "plan_progress"]
        assert [event["status"] for event in progress[:5]] == [
            "created",
            "queued",
            "queued",
            "queued",
            "queued",
        ]
        assert len({event["plan_id"] for event in progress}) == 1
        assert [
            event["task_id"] for event in progress if event["status"] == "running"
        ] == [
            "source",
            "bus",
            "flight",
            "road",
            "flight",
        ]
        assert [
            event["task_id"] for event in progress if event["status"] == "failed"
        ] == ["flight"]


@pytest.mark.asyncio
async def test_workflow_stream_reconnects_with_saved_reply(workflow_model, parse_sse):
    async with live_client() as client:
        events = parse_sse(
            await client.post("/chat", json={"message": "Wait for a decision"})
        )
        path = f"/chat/{events[0][1]['conversation_id']}/workflows"
        async with asyncio.timeout(8), client.stream("GET", f"{path}/events") as stream:
            stream.raise_for_status()
            assert stream.headers["content-type"].startswith("text/event-stream")
            lines = stream.aiter_lines()

            async def read_event():
                name, payload = None, None
                async for line in lines:
                    if line.startswith("event: "):
                        name = line[7:]
                    elif line.startswith("data: "):
                        payload = json.loads(line[6:])
                    elif line == "" and name:
                        return name, payload
                raise AssertionError(
                    "Workflow stream closed before its terminal event."
                )

            name, saved = await read_event()
            assert name == "workflow" and saved["active"]
            request_id = saved["requests"][0]["id"]
            stray = await client.post(
                f"/chat/{uuid4()}/workflows/{request_id}",
                json={"status": "answered", "value": "Evening"},
            )
            assert stray.status_code == 404
            invalid = await client.post(
                f"{path}/{request_id}",
                json={"status": "answered", "value": " "},
            )
            assert invalid.status_code == 422
            response = await client.post(
                f"{path}/{request_id}",
                json={"status": "answered", "value": "Morning"},
            )
            response.raise_for_status()
            while True:
                name, snapshot = await read_event()
                if name == "workflow" and not snapshot["active"]:
                    assert [update["answer"] for update in snapshot["updates"]] == [
                        "Morning flight."
                    ]
                    break
            assert await read_event() == ("done", {})

        reconnect = parse_sse(await client.get(f"{path}/events"))
        assert reconnect == [("workflow", snapshot), ("done", {})]
