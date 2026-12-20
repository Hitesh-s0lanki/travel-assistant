"""Case definitions and deterministic scoring for the travel agent suite."""

import json
import re
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src.workflows.planning import MAX_EXTENSIONS, TEXT_SCHEMA, TITLE_SCHEMA, PlanError, validate_tasks

DIRECTORY = Path(__file__).resolve().parent
SUGGESTIONS = DIRECTORY.parents[1] / "frontend" / "app" / "trip-suggestions.json"
SPECIALISTS = frozenset({"railway_assistant", "bus_agent", "flight_agent", "roadway_agent"})
ROOT = "orchestrator"


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ToolCheck(Record):
    agent: str
    name: str
    args: dict[str, Any] = Field(default_factory=dict)
    request_terms: list[str] = Field(default_factory=list)
    request_date: date | None = None
    result: dict[str, Any] = Field(default_factory=dict)
    reply_from_result: str | None = None


class PlanCheck(Record):
    required_agents: list[str] = Field(min_length=1)
    one_of_agents: list[str] = Field(default_factory=list)


class Turn(Record):
    prompt: str = Field(min_length=1, pattern=r"\S")
    tools: list[str]
    ordered: bool = True
    optional_tools: list[str] = Field(default_factory=list)
    tool_checks: list[ToolCheck] = Field(default_factory=list)
    reply_terms: list[str] = Field(default_factory=list)
    reply_date: date | None = None
    forbidden_terms: list[str] = Field(default_factory=list)
    plan: PlanCheck | None = None


class Case(Record):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    agent: str = ROOT
    turns: list[Turn] = Field(min_length=1)
    rubric: str = ""
    station_note: str | None = None


class Call(Record):
    agent: str
    name: str
    id: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] | None = None


class Usage(Record):
    calls: int = 0
    responses_with_usage: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0

    def add(self, metadata):
        if metadata is not None:
            self.responses_with_usage += 1
            self.input_tokens += metadata.prompt_token_count or 0
            self.output_tokens += (metadata.candidates_token_count or 0) + (
                metadata.thoughts_token_count or 0
            )
            self.total_tokens += metadata.total_token_count or 0


class Trace(Record):
    reply: str = ""
    calls: list[Call] = Field(default_factory=list)
    plans: list[Call] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    elapsed_ms: float = 0
    usage: Usage = Field(default_factory=Usage)


def suggestion_cases() -> list[Case]:
    suggestions = json.loads(SUGGESTIONS.read_text(encoding="utf-8"))
    expectations = json.loads((DIRECTORY / "trip_suggestions.json").read_text(encoding="utf-8"))
    if {suggestion["id"] for suggestion in suggestions} != expectations.keys():
        raise ValueError("Every frontend trip suggestion must have evaluation expectations.")
    return [
        Case(
            id=suggestion["id"],
            rubric=expectations[suggestion["id"]]["rubric"],
            turns=[Turn.model_validate({
                **expectations[suggestion["id"]]["turn"], "prompt": suggestion["prompt"],
            })],
        )
        for suggestion in suggestions
    ]


def load_cases(profile: str) -> list[Case]:
    source = json.loads((DIRECTORY / "orchestrator.evalset.json").read_text())
    cases = [
        Case(
            id=case["eval_id"],
            turns=[
                Turn(
                    prompt="".join(part["text"] for part in turn["user_content"]["parts"]),
                    tools=[
                        call["args"]["agent_id"] if call["name"] == "run_sub_agent" else call["name"]
                        for call in turn["intermediate_data"]["tool_uses"]
                    ],
                )
                for turn in case["conversation"]
            ],
        )
        for case in source["eval_cases"]
    ]
    if profile != "smoke":
        regression = json.loads((DIRECTORY / "regression.json").read_text())
        cases.extend(Case.model_validate(case) for case in regression)
        cases.extend(suggestion_cases())
    if not cases or len({case.id for case in cases}) != len(cases):
        raise ValueError("Expected a nonempty suite with unique case IDs.")
    for case in cases:
        if case.agent not in SPECIALISTS | {ROOT}:
            raise ValueError(f"Unknown agent in {case.id}: {case.agent}")
        for turn in case.turns:
            if case.agent == ROOT and set(turn.tools) - SPECIALISTS:
                raise ValueError(f"Unknown specialist in {case.id}: {turn.tools}")
            if turn.plan and (
                case.agent != ROOT or set(turn.plan.required_agents + turn.plan.one_of_agents) - SPECIALISTS
            ):
                raise ValueError(f"Invalid plan agent requirements in {case.id}.")
    return cases


def contains(text: str, term: str) -> bool:
    before = r"(?<!\w)" if re.match(r"\w", term) else ""
    after = r"(?!\w)" if re.search(r"\w$", term) else ""
    return bool(re.search(before + re.escape(term) + after, text, re.IGNORECASE))


def contains_date(text: str, expected: date) -> bool:
    if contains(text, expected.isoformat()):
        return True
    day = rf"0?{expected.day}(?:st|nd|rd|th)?"
    month = rf"(?:{expected:%B}|{expected:%b})\.?"
    year = str(expected.year)
    pattern = rf"\b(?:{day}\s+{month}\s+{year}|{month}\s+{day},?\s+{year})\b"
    return bool(re.search(pattern, text, re.IGNORECASE))


def score_plan(check: PlanCheck, trace: Trace) -> list[str]:
    rounds = [call for call in trace.plans if call.agent == ROOT]
    if not rounds or rounds[0].name != "create_plan" or sum(
        call.name == "create_plan" for call in rounds
    ) != 1:
        return ["Expected one create_plan call."]
    if len(rounds) > MAX_EXTENSIONS + 1:
        return ["The plan exceeded the extension limit."]

    plan_id = (rounds[0].result or {}).get("plan_id")
    if not isinstance(plan_id, str) or not plan_id.strip():
        return ["The plan did not return a plan ID."]

    completed: dict[str, tuple[str, bool]] = {}
    for index, call in enumerate(rounds):
        if call.args.get("background", False) is not False:
            return ["Expected an inline plan."]
        if index and (call.name != "extend_plan" or call.args.get("plan_id") != plan_id):
            return ["The extension did not target the original plan."]
        try:
            if index:
                TEXT_SCHEMA.validate_python(call.args.get("reason"))
            else:
                TEXT_SCHEMA.validate_python(call.args.get("goal"))
                TITLE_SCHEMA.validate_python(call.args.get("title"))
        except ValidationError:
            return ["The plan requires a goal and title, and extensions require a reason."]
        try:
            tasks = validate_tasks(call.args.get("tasks"), dict.fromkeys(SPECIALISTS))
        except PlanError as exc:
            return [f"Invalid plan tasks. {exc}"]
        if not index and len(tasks) < 2:
            return ["Expected an inline plan with at least two tasks."]
        result = call.result or {}
        results = result.get("results")
        if (
            result.get("status") != "completed"
            or result.get("plan_id") != plan_id
            or not isinstance(results, dict)
            or {task["key"] for task in tasks} != results.keys()
        ):
            return ["The plan did not return results for every requested task."]
        for task in tasks:
            key, specialist = task["key"], task["specialist"]
            previous = completed.get(key)
            if previous and previous != (specialist, False):
                return ["An extension repeated completed work or changed a task's specialist."]
            item = results[key]
            text = item.get("result") if isinstance(item, dict) else None
            done = (
                isinstance(item, dict)
                and item.get("status") == "done"
                and item.get("error_type") is None
                and isinstance(text, str) and bool(text.strip())
            )
            completed[key] = (specialist, done)

    agents = {specialist for specialist, _ in completed.values()}
    failures = []
    if set(check.required_agents) - agents:
        failures.append("The plan omitted a required specialist.")
    if check.one_of_agents and not agents.intersection(check.one_of_agents):
        failures.append("The plan omitted a specialist for onward travel.")
    if not all(done for _, done in completed.values()):
        failures.append("The plan did not complete every requested task.")
    return failures


def score_turn(agent: str, turn: Turn, trace: Trace) -> list[str]:
    failures = list(trace.errors)
    names = [call.name for call in trace.calls if call.agent == agent]
    required_names = [name for name in names if name not in turn.optional_tools]
    matches = (
        required_names == turn.tools if turn.ordered
        else Counter(required_names) == Counter(turn.tools)
    )
    matches = matches and all(names.count(name) <= 1 for name in turn.optional_tools)
    if turn.plan:
        failures.extend(score_plan(turn.plan, trace))
    elif not matches:
        failures.append(f"Expected tools {turn.tools}, got {names}.")
    if not trace.reply.strip():
        failures.append("No final reply.")
    for term in turn.reply_terms:
        if not contains(trace.reply, term):
            failures.append(f"Missing reply term {term!r}.")
    if turn.reply_date and not contains_date(trace.reply, turn.reply_date):
        failures.append(f"Missing reply date {turn.reply_date}.")
    for term in turn.forbidden_terms:
        if contains(trace.reply, term):
            failures.append(f"Forbidden reply term {term!r}.")
    for call in trace.calls:
        if call.result is None:
            failures.append(f"{call.agent}.{call.name} did not return a result.")
        elif "error" in call.result or "error_code" in call.result:
            failures.append(f"{call.agent}.{call.name} returned an error.")
        if call.name in SPECIALISTS and not (
            isinstance(call.args.get("request"), str) and call.args["request"].strip()
        ):
            failures.append(f"{call.name} requires a nonempty request.")
    for plan in trace.plans:
        if plan.result is None or plan.result.get("status") != "completed":
            failures.append(f"{plan.agent}.{plan.name} did not return a completed plan.")
    for check in turn.tool_checks:
        if not any(
            call.agent == check.agent
            and call.name == check.name
            and all(call.args.get(key) == value for key, value in check.args.items())
            and all(contains(str(call.args.get("request", "")), term) for term in check.request_terms)
            and (
                check.request_date is None
                or contains_date(str(call.args.get("request", "")), check.request_date)
            )
            and call.result is not None
            and all(call.result.get(key) == value for key, value in check.result.items())
            and (
                check.reply_from_result is None
                or (
                    isinstance(value := call.result.get(check.reply_from_result), str)
                    and bool(value)
                    and contains(trace.reply, value)
                )
            )
            for call in trace.calls
        ):
            failures.append(f"Failed evidence or argument check for {check.agent}.{check.name}.")
    return failures
