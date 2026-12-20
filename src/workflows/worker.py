"""Run specialist tasks and deliver durable tool responses through ADK."""

import asyncio
import json
import logging
from contextlib import aclosing
from time import time

from google.adk.agents.run_config import RunConfig
from google.genai import types

from ..agents.base import AgentRunError
from .planning import CONCURRENCY, TERMINAL_TASKS, plan_result, task_request, task_waves
from .tools import PLAN_TOOLS

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3


def _text_event(event):
    if (
        event.content
        and event.content.role == "model"
        and not event.get_function_calls()
    ):
        return "".join(
            part.text
            for part in event.content.parts or []
            if part.text and not part.thought
        )
    return ""


class WorkflowWorker:
    def __init__(self, store, chat_runners, specialist_runners, active_sessions):
        self.store = store
        self.chat_runners = chat_runners
        self.specialist_runners = specialist_runners
        self.active_sessions = active_sessions
        self.running = {}

    async def run(self):
        try:
            while True:
                self.tick()
                await asyncio.sleep(0.25)
        finally:
            for task in self.running.values():
                task.cancel()
            await asyncio.gather(*self.running.values(), return_exceptions=True)

    def tick(self):
        for session_id, execution in self.running.items():
            task = self.store.task(session_id)
            if task and task["status"] == "cancelled":
                execution.cancel()
        for row in self.store.pending():
            if row["session_id"] in self.active_sessions:
                continue
            if row["result"] is not None:
                self._launch(row["session_id"], self._continue, row)
            elif row["tool"] in PLAN_TOOLS:
                self._plan(row)
            elif row["expires_at"] is not None and row["expires_at"] <= time():
                self.store.resolve(row["id"], {"status": "expired"})

    def _launch(self, session_id, operation, *args):
        if session_id in self.running or len(self.running) >= CONCURRENCY:
            return
        self.running[session_id] = asyncio.create_task(
            self._execute(session_id, operation, args)
        )

    async def _execute(self, session_id, operation, args):
        self.active_sessions.add(session_id)
        try:
            await operation(*args)
        finally:
            self.active_sessions.remove(session_id)
            self.running.pop(session_id, None)

    def _plan(self, row):
        tasks = [
            (task, json.loads(task["spec"])) for task in self.store.tasks(row["id"])
        ]
        by_key = {spec["key"]: task for task, spec in tasks}
        specs = {spec["key"]: spec for _, spec in tasks}
        results = {key: self.store.task_result(task) for key, task in by_key.items()}
        if all(task["status"] in TERMINAL_TASKS for task, _ in tasks):
            self.store.resolve(
                row["id"],
                plan_result(json.loads(row["spec"])["plan_id"] or row["id"], results),
            )
            return

        for wave in task_waves(specs):
            unfinished = [
                key for key in wave if by_key[key]["status"] not in TERMINAL_TASKS
            ]
            if unfinished:
                for key in unfinished:
                    task = by_key[key]
                    if task["status"] != "waiting":
                        self._launch(
                            task["id"], self._task, row, task, specs[key], results
                        )
                break

    async def _session(self, runner, user_id, session_id):
        return await runner.session_service.get_session(
            app_name=runner.app_name,
            user_id=user_id,
            session_id=session_id,
        )

    async def _drain(self, runner, session, *, message=None, invocation=None):
        async with aclosing(
            runner.run_async(
                user_id=session.user_id,
                session_id=session.id,
                new_message=message,
                invocation_id=invocation,
                run_config=RunConfig(max_llm_calls=12),
            )
        ) as events:
            async for event in events:
                if event.error_code or event.interrupted:
                    raise AgentRunError("Workflow invocation failed.")

    async def _task(self, plan, task, spec, results):
        runner = self.specialist_runners[plan["format"], spec["specialist"]]
        if not self.store.start_task(task["id"]):
            return
        try:
            session = await self._session(runner, plan["user_id"], task["id"])
            if session is None:
                session = await runner.session_service.create_session(
                    app_name=runner.app_name,
                    user_id=plan["user_id"],
                    session_id=task["id"],
                    state={"workflow_conversation": plan["conversation"]},
                )

            if self.store.task(task["id"])[
                "status"
            ] == "cancelled" or self._finish_specialist(session):
                return
            if session.events:
                await self._drain(
                    runner, session, invocation=session.events[-1].invocation_id
                )
            else:
                await self._drain(
                    runner,
                    session,
                    message=types.Content(
                        role="user",
                        parts=[types.Part.from_text(text=task_request(spec, results))],
                    ),
                )
            session = await self._session(runner, session.user_id, session.id)
            if not self._finish_specialist(session):
                raise AgentRunError("Specialist returned no result.")
        except Exception as error:
            logger.warning(
                "workflow_task_failed", extra={"error_type": type(error).__name__}
            )
            attempt = task["attempts"] + 1
            if attempt >= MAX_ATTEMPTS:
                self.store.finish_task(task["id"], "failed", "Specialist unavailable.")

    def _finish_specialist(self, session):
        if any(row["session_id"] == session.id for row in self.store.pending()):
            self.store.finish_task(session.id, "waiting")
            return True
        reply = next(
            (_text_event(event) for event in reversed(session.events) if event.content),
            "",
        )
        if reply:
            self.store.finish_task(session.id, "done", reply[:8000])
            return True
        return False

    async def _continue(self, row):
        receipt = {}
        task = self.store.task(row["session_id"])
        try:
            if task and task["status"] in TERMINAL_TASKS:
                self.store.finish_call(row["id"], receipt)
                return

            if task:
                name = json.loads(task["spec"])["specialist"]
                runner = self.specialist_runners[row["format"], name]
            else:
                runner = self.chat_runners[row["format"]]
            session = await self._session(runner, row["user_id"], row["session_id"])

            response = types.Part(
                function_response=types.FunctionResponse(
                    name=row["tool"],
                    id=row["call_id"],
                    response=json.loads(row["result"]),
                )
            )
            invocation = row["invocation"]

            def response_index(events):
                return next(
                    (
                        i
                        for i, event in enumerate(events)
                        if event.invocation_id == invocation
                        and event.author == "user"
                        and any(
                            part.id == row["call_id"]
                            for part in event.get_function_responses()
                        )
                    ),
                    None,
                )

            index = response_index(session.events)
            subsequent = session.events[index + 1 :] if index is not None else []
            completed = any(
                e.actions.end_of_agent and e.author == runner.agent.name
                for e in subsequent
            )
            paused_again = any(
                call["session_id"] == session.id
                and call["id"] != row["id"]
                and call["invocation"] == invocation
                and any(
                    call["call_id"] in (ev.long_running_tool_ids or ())
                    for ev in subsequent
                )
                for call in self.store.pending()
            )
            if not completed and not paused_again:
                message = (
                    types.Content(role="user", parts=[response])
                    if index is None
                    else None
                )
                await self._drain(
                    runner, session, message=message, invocation=invocation
                )
                session = await self._session(runner, session.user_id, session.id)
                index = response_index(session.events)
                subsequent = session.events[index + 1 :] if index is not None else []
            reply = "".join(
                _text_event(e)
                for e in subsequent
                if e.invocation_id == invocation and e.author == runner.agent.name
            )
            waiting = any(
                call["session_id"] == session.id and call["id"] != row["id"]
                for call in self.store.pending()
            )
            if reply:
                receipt["answer"] = reply
            if not reply and not waiting:
                raise AgentRunError("Workflow continuation returned no result.")
            if task and not waiting:
                self.store.finish_task(session.id, "done", reply[:8000])
        except Exception as error:
            logger.warning(
                "workflow_continuation_failed",
                extra={"error_type": type(error).__name__},
            )
            if self.store.record_failure(row["id"]) < MAX_ATTEMPTS:
                return
            receipt = {"error": "The assistant could not resume this workflow."}
            if task:
                self.store.finish_task(row["session_id"], "failed", receipt["error"])
        self.store.finish_call(row["id"], receipt if not task else {})
