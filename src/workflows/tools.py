"""Plan and human-input tools for the Google ADK orchestrator."""

import asyncio
import json
import logging
from contextlib import aclosing
from time import time
from uuid import uuid4

from google.adk.agents.run_config import RunConfig
from google.adk.tools import FunctionTool, LongRunningFunctionTool, ToolContext
from pydantic import ValidationError

from .planning import (
    CONCURRENCY,
    MAX_EXTENSIONS,
    TEXT_SCHEMA,
    TITLE_SCHEMA,
    PlanError,
    PlanTasks,
    plan_result,
    report_progress,
    task_request,
    task_result,
    task_waves,
    validate_tasks,
)
from .store import WorkflowStore

logger = logging.getLogger(__name__)
PLAN_TOOLS = ("create_plan", "extend_plan")


async def run_inline_specialist(specialist, request, tool_context):
    plugins = tool_context.get_invocation_context().plugin_manager.plugins
    runner = specialist.create_runner(plugins=plugins)
    runner.plugin_manager.set_skip_closing_plugins(True)
    async with runner:
        session = await specialist.create_session(
            runner, user_id=tool_context.session.user_id
        )
        reply = []
        async with aclosing(
            specialist.stream_events(
                runner,
                session=session,
                message=request,
                run_config=RunConfig(max_llm_calls=12),
            )
        ) as events:
            async for event in events:
                if event.error_code or event.interrupted:
                    return task_result("failed", error_type="specialist_error")
                if (
                    event.is_final_response()
                    and event.content
                    and event.content.role == "model"
                ):
                    reply.extend(
                        part.text
                        for part in event.content.parts or []
                        if part.text and not part.thought
                    )
        if not reply:
            return task_result("failed", error_type="empty_result")
        return task_result("done", "".join(reply)[:8000])


async def run_inline_plan(plan_id, title, specs, agents, tool_context):
    by_id = {spec["key"]: spec for spec in specs}
    results = {}
    slots = asyncio.Semaphore(CONCURRENCY)

    async def execute(key):
        spec = by_id[key]
        async with slots:
            await report_progress(plan_id, title, "running", task=spec)
            try:
                result = await run_inline_specialist(
                    agents[spec["specialist"]].agent,
                    task_request(spec, results),
                    tool_context,
                )
            except Exception as error:
                logger.warning(
                    "inline_specialist_failed",
                    extra={"error_type": type(error).__name__},
                )
                result = task_result("failed", error_type="specialist_error")
            results[key] = result
            await report_progress(plan_id, title, result["status"], task=spec)

    await report_progress(plan_id, title, "created")
    for spec in specs:
        await report_progress(plan_id, title, "queued", task=spec)
    for wave in task_waves(by_id):
        async with asyncio.TaskGroup() as group:
            for key in wave:
                group.create_task(execute(key))
    return plan_result(plan_id, {key: results[key] for key in by_id})


def workflow_tools(
    agents, prompt_format, *, store: WorkflowStore | None = None, specialist=False
):
    inline_running = set()

    def enqueue(ctx, tool, spec, *, expires_at=None, tasks=()):
        queued = store.enqueue(
            conversation=ctx.session.state.get("workflow_conversation", ctx.session.id),
            user_id=ctx.session.user_id,
            session_id=ctx.session.id,
            invocation=ctx.invocation_id,
            call_id=ctx.function_call_id,
            tool=tool,
            prompt_format=prompt_format,
            spec=spec,
            expires_at=expires_at,
            tasks=tasks,
        )
        return None if queued else {"error": "Use one pending workflow tool at a time."}

    def durable_history(ctx):
        if store is None:
            return []
        return [
            row
            for row in store.pending(ctx.session.user_id, ctx.session.id)
            if row["invocation"] == ctx.invocation_id
        ]

    async def run_inline(plan, tasks, ctx):
        invocation = (ctx.session.id, ctx.invocation_id)
        if invocation in inline_running:
            return {"error": "Use one planning tool at a time."}
        inline_running.add(invocation)
        try:
            result = await run_inline_plan(
                plan["id"], plan["title"], tasks, agents, ctx
            )
            ctx.state["temp:travel_plan"] = plan
            return result
        finally:
            inline_running.remove(invocation)

    async def create_plan(
        goal: str,
        title: str,
        tasks: PlanTasks,
        tool_context: ToolContext,
        background: bool = False,
    ):
        """Plan multi-step or multi-specialist travel work. Give each task its own goal,
        relevant inputs and constraints. Dependencies refer to task IDs in this plan.
        Use background only for lengthy work, work that must survive restarts, or work
        that may need to pause for human input.
        """
        try:
            spec = {
                "goal": TEXT_SCHEMA.validate_python(goal),
                "title": TITLE_SCHEMA.validate_python(title),
                "plan_id": None,
            }
            tasks = validate_tasks(tasks, agents)
        except (PlanError, ValidationError) as error:
            return {
                "error": str(error)
                if isinstance(error, PlanError)
                else "Provide a valid plan goal and title."
            }

        history = durable_history(tool_context)
        if tool_context.state.get("temp:travel_plan") or any(
            row["tool"] == "create_plan"
            and row["call_id"] != tool_context.function_call_id
            for row in history
        ):
            return {"error": "Use extend_plan to add work to the current plan."}
        if background:
            if store is None:
                return {
                    "error": "Background execution is disabled. Use an inline plan."
                }
            return enqueue(tool_context, "create_plan", spec, tasks=tasks)

        return await run_inline(
            {"id": str(uuid4()), "title": spec["title"], "extensions": 0},
            tasks,
            tool_context,
        )

    async def extend_plan(
        plan_id: str, reason: str, tasks: PlanTasks, tool_context: ToolContext
    ):
        """Add only missing or failed work to a completed plan. Explain the reason,
        include any earlier findings needed by new tasks, and use the original plan ID.
        At most two extensions are available.
        """
        try:
            reason = TEXT_SCHEMA.validate_python(reason)
            tasks = validate_tasks(tasks, agents)
        except (PlanError, ValidationError) as error:
            return {
                "error": str(error)
                if isinstance(error, PlanError)
                else "Provide a valid extension reason."
            }
        inline = tool_context.state.get("temp:travel_plan")
        if inline and inline["id"] == plan_id and inline["extensions"] < MAX_EXTENSIONS:
            return await run_inline(
                {**inline, "extensions": inline["extensions"] + 1},
                tasks,
                tool_context,
            )

        history = durable_history(tool_context)
        original = next(
            (
                row
                for row in history
                if row["id"] == plan_id
                and row["tool"] == "create_plan"
                and row["result"]
                and json.loads(row["result"])["status"] == "completed"
            ),
            None,
        )
        extensions = sum(
            row["tool"] == "extend_plan"
            and row["call_id"] != tool_context.function_call_id
            for row in history
        )
        if original is None or extensions >= MAX_EXTENSIONS:
            return {"error": "Extend a resolved plan from this turn at most twice."}
        return enqueue(
            tool_context,
            "extend_plan",
            {
                "plan_id": plan_id,
                "reason": reason,
                "title": json.loads(original["spec"]).get("title", "Background plan"),
            },
            tasks=tasks,
        )

    async def request_human_input(
        question: str,
        tool_context: ToolContext,
        choices: list[str] | None = None,
        deadline_hours: int | None = None,
    ):
        """Pause for one travel-planning answer or decision. Supply distinct choices
        for a decision, or omit choices for a text answer. Omit deadline_hours
        to wait indefinitely. Cancellation or expiry resumes with that status.
        """
        try:
            question = TEXT_SCHEMA.validate_python(question)
            choices = [
                TEXT_SCHEMA.validate_python(choice) for choice in (choices or [])
            ]
        except ValidationError:
            return {"error": "Provide a question and valid answer choices."}
        if len(choices) > 8 or len(set(choices)) != len(choices):
            return {"error": "Provide up to eight distinct answer choices."}
        if deadline_hours is not None and not 1 <= deadline_hours <= 8760:
            return {"error": "Provide a deadline from 1 to 8760 hours."}
        return enqueue(
            tool_context,
            "request_human_input",
            {"question": question, "choices": choices},
            expires_at=time() + 3600 * deadline_hours if deadline_hours else None,
        )

    plan_tool = LongRunningFunctionTool if store is not None else FunctionTool
    tools = [] if specialist else [plan_tool(create_plan), plan_tool(extend_plan)]
    if store is not None:
        tools.append(LongRunningFunctionTool(request_human_input))
    return tools
