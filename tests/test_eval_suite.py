import json
from copy import deepcopy
from datetime import date
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx
import pytest
from conftest import RAILWAY_DATE_REQUEST, make_test_agent
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from src.agents import Orchestrator

from tests.evals.publish_opik import publish_report
from tests.evals.run import Verdict, collect_case, judge_openrouter_case, load_replay, run_suite
from tests.evals.suite import Call, Case, PlanCheck, ToolCheck, Trace, Turn, Usage, contains_date, load_cases, score_plan, score_turn


def test_eval_suite_covers_all_agents():
    smoke = load_cases("smoke")
    regression = load_cases("regression")
    assert len(smoke) == 5
    assert regression[:len(smoke)] == smoke
    assert {case.agent for case in regression} == {
        "orchestrator", "railway_assistant", "bus_agent", "flight_agent", "roadway_agent"
    }
    assert len([case for case in regression if case.id.startswith("suggestion_")]) == 4


class SuggestionTestModel(BaseLlm):
    model: str = "suggestion-test"

    async def generate_content_async(self, llm_request, stream=False):
        latest = llm_request.contents[-1].parts[0]
        if "create_plan" not in llm_request.tools_dict:
            part = types.Part(text="Compare station or airport access and allow time into the old city.")
        elif latest.function_response:
            part = types.Part(text="For Jaipur, compare train and flight and allow time for the transfer.")
        else:
            part = types.Part.from_function_call(name="create_plan", args={
                "goal": "Reach Jaipur before 6 pm.",
                "title": "Compare travel options",
                "tasks": [
                    {"id": "rail", "agent": "railway_assistant", "title": "Train",
                     "task": "Compare train travel from Delhi to Jaipur."},
                    {"id": "air", "agent": "flight_agent", "title": "Flight",
                     "task": "Compare flight travel from Delhi to Jaipur."},
                ],
            })
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


@pytest.mark.asyncio
@pytest.mark.parametrize("prompt_format", ["md", "og"])
async def test_suggestion_scores_actual_plan_and_completed_tasks(prompt_format):
    case = next(case for case in load_cases("regression") if case.id == "suggestion_compare_train_flight")
    model = SuggestionTestModel()
    agent = Orchestrator(model=model, prompt_format=prompt_format)
    for specialist in agent.specialists.values():
        specialist.agent.model = model
    trace, = await collect_case(case, agent, lambda: None, timeout=10)
    assert not score_turn(case.agent, case.turns[0], trace)
    plan, = trace.plans
    plan.result["results"]["air"]["status"] = "failed"
    assert "The plan did not complete every requested task." in score_turn(case.agent, case.turns[0], trace)
    trace.plans.clear()
    assert "Expected one create_plan call." in score_turn(case.agent, case.turns[0], trace)


def recorded_plan() -> Call:
    return Call(
        agent="orchestrator",
        name="create_plan",
        args={"title": "Compare travel", "goal": "Find a route.", "tasks": [
            {"id": "rail", "agent": "railway_assistant", "title": "Rail", "task": "Check rail."},
            {"id": "air", "agent": "flight_agent", "title": "Flight", "task": "Check flight."},
        ]},
        result={"status": "completed", "plan_id": "plan", "results": {
            "rail": {"status": "done", "result": "Train findings."},
            "air": {"status": "done", "result": "Flight findings."},
        }},
    )


@pytest.mark.parametrize(("change", "failure"), [
    ("duplicate", "Use unique task IDs"),
    ("unknown_agent", "Use agent IDs from the specialist registry"),
    ("missing_dependency", "Every dependency must refer to a task"),
    ("cycle", "Task dependencies must be acyclic"),
    ("missing_result", "did not return results for every requested task"),
    ("blank_result", "did not complete every requested task"),
    ("background", "Expected an inline plan"),
    ("missing_plan_id", "did not return a plan ID"),
    ("blank_goal", "requires a goal and title"),
])
def test_plan_scoring_rejects_invalid_recorded_work(change, failure):
    plan = recorded_plan()
    tasks = plan.args["tasks"]
    if change == "duplicate":
        tasks[1]["id"] = "rail"
    elif change == "unknown_agent":
        tasks[1]["agent"] = "invalid_agent"
    elif change == "missing_dependency":
        tasks[1]["depends_on"] = ["missing"]
    elif change == "cycle":
        tasks[0]["depends_on"] = ["air"]
        tasks[1]["depends_on"] = ["rail"]
    elif change == "missing_result":
        plan.result["results"].pop("air")
    elif change == "blank_result":
        plan.result["results"]["air"]["result"] = " "
    elif change == "background":
        plan.args["background"] = True
    elif change == "missing_plan_id":
        plan.result.pop("plan_id")
    elif change == "blank_goal":
        plan.args["goal"] = " "
    check = PlanCheck(required_agents=["railway_assistant", "flight_agent"])
    assert any(failure in reason for reason in score_plan(check, Trace(plans=[plan])))


def test_plan_scoring_accepts_only_recovery_for_the_original_task_and_plan():
    plan = recorded_plan()
    repair = Call(
        agent="orchestrator", name="extend_plan",
        args={"plan_id": "plan", "reason": "Retry missing flight findings.", "tasks": [plan.args["tasks"][1]]},
        result={"status": "completed", "plan_id": "plan", "results": {
            "air": {"status": "done", "result": "Flight findings after retry."},
        }},
    )
    check = PlanCheck(required_agents=["railway_assistant", "flight_agent"])
    trace = Trace(plans=[plan, repair])
    assert score_plan(check, trace) == ["An extension repeated completed work or changed a task's specialist."]
    plan.result["results"]["air"] = {"status": "failed", "result": None}
    assert score_plan(check, trace) == []
    repair.args["reason"] = " "
    assert score_plan(check, trace) == ["The plan requires a goal and title, and extensions require a reason."]
    repair.args["reason"] = "Retry missing flight findings."
    repair.args["plan_id"] = "different plan"
    assert score_plan(check, trace) == ["The extension did not target the original plan."]
    trace.plans.extend([repair, repair])
    assert score_plan(check, trace) == ["The plan exceeded the extension limit."]


@pytest.mark.parametrize(
    ("text", "matches"),
    [
        ("Trip on 18 July 2027", True),
        ("Trip on Jul 18, 2027", True),
        ("Trip on 2027-07-18", True),
        ("Trip on 19 July 2027", False),
        ("Trip on 18 June 2027", False),
    ],
)
def test_detects_original_travel_date(text, matches):
    assert contains_date(text, date(2027, 7, 18)) is matches


def test_follow_up_fails_when_handoff_changes_day():
    case = next(case for case in load_cases("regression") if case.id == "switch_mode_preserves_trip")
    trace = Trace(
        reply="Take a sleeper bus on 18 July 2027.",
        calls=[Call(
            agent="orchestrator", name="bus_agent", result={"result": "Sleeper guidance"},
            args={"request": "Pune to Mumbai sleeper bus on 19 July 2027"},
        )],
    )
    assert score_turn(case.agent, case.turns[1], trace) == [
        "Failed evidence or argument check for orchestrator.bus_agent."
    ]


@pytest.mark.asyncio
async def test_eval_captures_nested_tool_arguments_and_results():
    case = Case(
        id="date_probe",
        turns=[
            Turn(
                prompt=RAILWAY_DATE_REQUEST,
                tools=["railway_assistant"],
                tool_checks=[
                    ToolCheck(
                        agent="railway_assistant",
                        name="get_india_datetime",
                        args={"days_from_today": 1},
                        result={"timezone": "Asia/Kolkata"},
                    )
                ],
                reply_terms=["Date checked"],
            )
        ],
    )

    traces = await collect_case(case, make_test_agent(), lambda: None, timeout=10)
    trace = traces[0]
    assert trace.reply == "यात्रा\nDate checked."
    assert trace.usage.calls == 4
    assert not score_turn(case.agent, case.turns[0], trace)
    trace.calls[1].args["days_from_today"] = 2
    assert score_turn(case.agent, case.turns[0], trace)


@pytest.mark.asyncio
async def test_eval_judges_only_passed_cases_and_replays_traces(tmp_path):
    cases = load_cases("smoke")[:2]
    judged = []

    async def collect(case):
        return [Trace(reply="Where are you starting from?")]

    async def judge(case, traces, usage):
        judged.append(case.id)
        return [Verdict(rubric="task_completion", passed=False, reason="Test failure.")]

    results = await run_suite(cases, collect=collect, judge=judge)
    assert judged == [cases[0].id]
    assert [result["status"] for result in results] == ["failed", "failed"]
    assert results[0]["judge"][0]["passed"] is False
    assert results[1]["turns"][0]["failures"]
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"schema_version": 1, "agent_model": "test", "cases": results}))
    model, traces = load_replay(report, cases)
    assert model == "test"
    assert traces[cases[0].id][0].reply == "Where are you starting from?"


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_rubric", [False, True])
async def test_openrouter_judge_requires_structured_verdicts_and_records_usage(bad_rubric):
    case = next(case for case in load_cases("regression") if case.id == "switch_mode_preserves_trip")
    usage = Usage()

    def respond(request):
        body = json.loads(request.content)
        assert request.url.path == "/api/v1/chat/completions"
        assert body["model"] == "openai/gpt-oss-120b"
        assert body["provider"] == {"require_parameters": True}
        assert body["reasoning"]["effort"] == "medium"
        assert body["response_format"]["json_schema"]["strict"]
        evidence = json.loads(body["messages"][1]["content"])
        assert len(evidence["conversation"]) == 2
        assert "case_requirement" in evidence["rubrics"]
        verdicts = [{"rubric": name, "passed": True, "reason": "Evidence supports this."} for name in evidence["rubrics"]]
        if bad_rubric:
            verdicts[-1]["rubric"] = verdicts[0]["rubric"]
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps({"verdicts": verdicts})}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
        })

    async with httpx.AsyncClient(base_url="https://openrouter.ai/api/v1/", transport=httpx.MockTransport(respond)) as client:
        args = (client, "openai/gpt-oss-120b", case, [Trace(), Trace()], usage)
        if bad_rubric:
            with pytest.raises(ValueError, match="rubric IDs"):
                await judge_openrouter_case(*args)
        else:
            assert len(await judge_openrouter_case(*args)) == 4
    assert (usage.calls, usage.input_tokens, usage.output_tokens, usage.total_tokens) == (1, 100, 50, 150)


@pytest.mark.asyncio
async def test_opik_publishes_failed_cases_and_returns_direct_experiment_link():
    case = load_cases("smoke")[0]
    suggestion = next(case for case in load_cases("regression") if case.id == "suggestion_compare_train_flight")

    async def collect(case):
        return [Trace(reply="")]

    results = await run_suite([case, suggestion], collect=collect)
    # Reports made before adding plan checks omit this optional turn field.
    results[0]["case"]["turns"][0].pop("plan")
    report = {"schema_version": 1, "profile": "regression", "timestamp": "2026-12-15T00:00:00+00:00", "cases": results}
    dataset_id = "019b2234-5678-7000-8000-123456789abc"
    state = {"uploaded": set(), "uploads": 0}

    def respond(request):
        body = json.loads(request.content) if request.content else {}
        endpoint = request.url.path.removeprefix("/opik/api/v1/private/")
        assert request.headers["Comet-Workspace"] == "my-workspace"
        match endpoint:
            case "datasets/retrieve":
                assert body["project_name"] == "travel-assistant-evals"
                return httpx.Response(200, json={"id": dataset_id}) if state.get("dataset") else httpx.Response(404)
            case "datasets":
                assert request.method == "POST"
                state["dataset"] = body["name"]
                return httpx.Response(201)
            case "datasets/items":
                assert body["dataset_id"] == dataset_id
                assert len(body["items"]) == len(load_cases("regression"))
                suggestion_item = next(item for item in body["items"] if item["data"]["id"] == suggestion.id)
                assert suggestion_item["data"]["turns"][0]["prompt"] == suggestion.turns[0].prompt
                state["suggestion_item"] = suggestion_item["id"]
                state["dataset_item"] = body["items"][0]["id"]
                assert UUID(state["dataset_item"]).version == 7
                return httpx.Response(204)
            case "experiments":
                state["experiment"] = body["id"]
                return httpx.Response(201)
            case path if path.startswith("experiments/") and request.method == "GET":
                status = 200 if path == f"experiments/{state.get('experiment')}" else 404
                return httpx.Response(status)
            case path if path.endswith("/items/experiments/items"):
                assert json.loads(request.url.params["experiment_ids"]) == [state["experiment"]]
                return httpx.Response(200, json={"content": [
                    {"dataset_item_id": item_id, "experiment_items": [{"experiment_id": state["experiment"]}]}
                    for item_id in state["uploaded"]
                ]})
            case "experiments/items/bulk":
                assert body["experiment_id"] == state["experiment"]
                state["uploads"] += 1
                if state["uploads"] == 1:
                    item, suggestion_result = body["items"]
                    assert item["dataset_item_id"] == state["dataset_item"]
                    assert item["evaluate_task_result"]["turns"][0]["failures"] == ["No final reply."]
                    assert {score["name"]: score["value"] for score in item["feedback_scores"]} == {
                        "deterministic_pass": 0, "case_pass": 0,
                    }
                    state["uploaded"].add(item["dataset_item_id"])
                    return httpx.Response(503)
                suggestion_result, = body["items"]
                assert suggestion_result["dataset_item_id"] == state["suggestion_item"]
                assert "Expected one create_plan call." in suggestion_result["evaluate_task_result"]["turns"][0]["failures"]
                state["uploaded"].add(suggestion_result["dataset_item_id"])
                return httpx.Response(204)
            case _:
                pytest.fail(f"Unexpected request: {request.method} {endpoint}")

    with httpx.Client(
        base_url="https://www.comet.com/opik/api/",
        headers={"Comet-Workspace": "my-workspace"},
        transport=httpx.MockTransport(respond),
    ) as client:
        invalid_report = deepcopy(report)
        invalid_report["cases"][0]["turns"].clear()
        with pytest.raises(ValueError, match="result for every eval turn"):
            publish_report(client, invalid_report, "travel-assistant-evals", "my-workspace")
        inconsistent_report = deepcopy(report)
        inconsistent_report["cases"][0]["status"] = "passed"
        with pytest.raises(ValueError, match="passing case cannot contain eval failures"):
            publish_report(client, inconsistent_report, "travel-assistant-evals", "my-workspace")
        assert "dataset" not in state
        with pytest.raises(httpx.HTTPStatusError):
            publish_report(client, report, "travel-assistant-evals", "my-workspace")
        experiment = publish_report(client, report, "travel-assistant-evals", "my-workspace")
        item_id = state["dataset_item"]
        second = publish_report(client, report, "travel-assistant-evals", "my-workspace")

    url = urlsplit(experiment["url"])
    assert url.path == f"/opik/my-workspace/experiments/{dataset_id}/compare"
    assert json.loads(parse_qs(url.query)["experiments"][0]) == [experiment["experiment_id"]]
    assert experiment == second
    assert state["uploads"] == 2
    assert state["dataset_item"] == item_id
