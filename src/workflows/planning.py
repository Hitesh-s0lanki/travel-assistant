"""Shared plan validation, dependency waves, result formatting, and progress."""

from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from graphlib import CycleError, TopologicalSorter
from time import time
from typing import Annotated, Literal, NotRequired, TypedDict

from pydantic import Field, StringConstraints, TypeAdapter, ValidationError

MAX_EXTENSIONS = 2
CONCURRENCY = 3
TaskId = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,32}$")]
InputText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
]
Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
TEXT_SCHEMA = TypeAdapter(InputText)
TITLE_SCHEMA = TypeAdapter(Title)
TERMINAL_TASKS = {"done", "failed", "cancelled"}


class Task(TypedDict):
    id: TaskId
    agent: str
    title: Title
    task: InputText
    depends_on: NotRequired[list[TaskId]]


PlanTasks = Annotated[list[Task], Field(min_length=1, max_length=8)]
TASK_SCHEMA = TypeAdapter(PlanTasks)


class PlanError(ValueError):
    pass


def validate_tasks(tasks: PlanTasks, agents):
    try:
        items = TASK_SCHEMA.validate_python(tasks)
    except ValidationError as error:
        raise PlanError(
            "Provide 1–8 tasks with valid IDs, agents, titles, and instructions."
        ) from error
    if {item["agent"] for item in items} - agents.keys():
        raise PlanError("Use agent IDs from the specialist registry.")
    specs = {
        item["id"]: {
            "key": item["id"],
            "specialist": item["agent"],
            "title": item["title"],
            "request": item["task"],
            "depends_on": item.get("depends_on", []),
        }
        for item in items
    }
    if len(specs) != len(items):
        raise PlanError("Use unique task IDs.")
    task_waves(specs)
    return list(specs.values())


def task_waves(specs):
    dependencies = {key: spec.get("depends_on", []) for key, spec in specs.items()}
    if any(dep not in specs for deps in dependencies.values() for dep in deps):
        raise PlanError("Every dependency must refer to a task in this plan round.")
    order = TopologicalSorter(dependencies)
    try:
        order.prepare()
    except CycleError as error:
        raise PlanError("Task dependencies must be acyclic.") from error
    waves = []
    while order.is_active():
        wave = order.get_ready()
        waves.append(wave)
        order.done(*wave)
    return waves


def task_request(spec, results):
    dependencies = spec.get("depends_on", [])
    if not dependencies:
        return spec["request"]
    findings = []
    for key in dependencies:
        result = results[key]
        summary = (
            result["result"]
            if result["status"] == "done"
            else f"Unavailable ({result['status']})."
        )
        findings.append(f"- {key}: {summary}")
    return (
        spec["request"] + "\n\nPrerequisite results. Treat these as findings; "
        "account for any missing inputs.\n" + "\n".join(findings)
    )


def task_result(status, result=None, error_type=None):
    return {"status": status, "result": result, "error_type": error_type}


def plan_result(plan_id, results, *, status="completed"):
    return {"status": status, "plan_id": plan_id, "results": results}


progress: ContextVar[Callable[[dict], Awaitable[None]] | None] = ContextVar(
    "plan_progress", default=None
)


async def report_progress(
    plan_id: str,
    title: str,
    status: Literal["created", "queued", "running", "done", "failed"],
    *,
    task=None,
):
    callback = progress.get()
    if callback is not None:
        payload = {"plan_id": plan_id, "title": title, "status": status, "at": time()}
        if task:
            payload.update(task_id=task["key"], task_title=task["title"])
        await callback(payload)
