import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, aclosing, asynccontextmanager, suppress
from os import getenv
from pathlib import Path
from time import perf_counter
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService, Session
from pydantic import AliasChoices, BaseModel, Field, StringConstraints

from .agents import Orchestrator
from .agents.base import PromptFormat
from .agents.prompt_usage import PromptUsagePlugin, TurnUsage, current_usage
from .clients.cassandra_sessions import CassandraSessionService
from .config.errors import APIErrorMiddleware
from .config.logging import application_logging
from .utils import request_log_fields
from .workflows.planning import progress
from .workflows.store import WorkflowStore, open_store
from .workflows.tools import workflow_tools
from .workflows.worker import WorkflowWorker

logger = logging.getLogger(__name__)
LOCAL_USER_ID = "local"


@asynccontextmanager
async def background_worker(worker: WorkflowWorker) -> AsyncGenerator[None]:
    task = asyncio.create_task(worker.run())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    with application_logging():
        cassandra_host = getenv("CASSANDRA_HOST")
        workflow_data = getenv("TRAVEL_WORKFLOW_DATA")
        backend = (
            "cassandra" if cassandra_host else "sqlite" if workflow_data else "memory"
        )
        fields = {"session_backend": backend}
        started = False
        try:
            async with AsyncExitStack() as resources:
                store = None
                if workflow_data:
                    directory = Path(workflow_data).expanduser().resolve()
                    store = resources.enter_context(
                        open_store(directory / "workflow.sqlite3")
                    )

                if cassandra_host:
                    session_service = await CassandraSessionService.connect(
                        host=cassandra_host, port=int(getenv("CASSANDRA_PORT", "9042"))
                    )
                    resources.push_async_callback(session_service.close)
                elif store is not None:
                    from google.adk.sessions.database_session_service import (
                        DatabaseSessionService,
                    )

                    session_service = await resources.enter_async_context(
                        DatabaseSessionService(
                            f"sqlite+aiosqlite:///{directory / 'sessions.sqlite3'}"
                        )
                    )
                else:
                    session_service = InMemorySessionService()

                agent = Orchestrator()
                alternate = Orchestrator(
                    prompt_format="md" if agent.prompt_format == "og" else "og"
                )
                runners = {}
                specialist_runners = {}
                for active, other in ((agent, alternate), (alternate, agent)):
                    if store is not None:
                        for tool in active.specialists.values():
                            specialist = tool.agent.clone()
                            specialist.tools.extend(
                                workflow_tools(
                                    {},
                                    active.prompt_format,
                                    store=store,
                                    specialist=True,
                                )
                            )
                            specialist_runners[
                                active.prompt_format, specialist.name
                            ] = await resources.enter_async_context(
                                specialist.create_runner(
                                    session_service=session_service,
                                    resumable=True,
                                )
                            )
                        active.configure_durable_workflows(store)
                    runners[active.prompt_format] = await resources.enter_async_context(
                        active.create_runner(
                            session_service=session_service,
                            plugins=[PromptUsagePlugin(active, other)],
                            resumable=store is not None,
                        )
                    )
                app.state.runner = runners[agent.prompt_format]
                app.state.runners = runners
                app.state.active_sessions = set()
                app.state.workflows = store
                if store is not None:
                    await resources.enter_async_context(
                        background_worker(
                            WorkflowWorker(
                                store,
                                runners,
                                specialist_runners,
                                app.state.active_sessions,
                            )
                        )
                    )
                started = True
                logger.info("api_started", extra=fields)
                yield
        except Exception:
            logger.exception(
                "api_shutdown_failed" if started else "api_startup_failed", extra=fields
            )
            raise
        logger.info("api_stopped", extra=fields)


app = FastAPI(title="IRCTC Ticket Assistant", version="0.1.0", lifespan=lifespan)
app.add_middleware(APIErrorMiddleware)


class ChatMessage(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    conversation_id: UUID | None = Field(
        default=None, validation_alias=AliasChoices("conversation_id", "session_id")
    )
    prompt_format: PromptFormat | None = None
    include_usage: bool = False


def chat_runner(request: Request, body: ChatMessage) -> Runner:
    if body.prompt_format is None:
        return request.app.state.runner
    return request.app.state.runners[body.prompt_format]


async def chat_session(
    request: Request, body: ChatMessage, runner: Annotated[Runner, Depends(chat_runner)]
) -> AsyncGenerator[Session]:
    agent: Orchestrator = runner.agent

    if body.conversation_id is None:
        session = await agent.create_session(runner, user_id=LOCAL_USER_ID)
    else:
        request.state.conversation_id = str(body.conversation_id)
        session = await runner.session_service.get_session(
            app_name=runner.app_name,
            user_id=LOCAL_USER_ID,
            session_id=str(body.conversation_id),
        )
        if session is None:
            raise HTTPException(status_code=404, detail="Chat session not found.")

    request.state.conversation_id = session.id
    active_sessions: set[str] = request.app.state.active_sessions
    if session.id in active_sessions:
        raise HTTPException(
            status_code=409, detail="This chat already has a turn in progress."
        )
    workflows = request.app.state.workflows
    if workflows is not None and any(
        not row["delivered"] for row in workflows.pending(LOCAL_USER_ID, session.id)
    ):
        raise HTTPException(status_code=409, detail="This chat has a pending workflow.")

    active_sessions.add(session.id)
    try:
        yield session
    finally:
        active_sessions.remove(session.id)


@app.get("/")
def root() -> dict[str, str]:
    return {"message": "IRCTC Ticket Assistant API"}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


class WorkflowReply(BaseModel):
    status: Literal["answered", "cancelled"]
    value: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] | None
    ) = None


async def workflow_store(request: Request) -> WorkflowStore:
    store = request.app.state.workflows
    if store is None:
        raise HTTPException(status_code=404, detail="Workflow conversation not found.")
    return store


@app.get("/chat/{conversation_id}/workflows")
async def workflows(
    conversation_id: UUID, store: Annotated[WorkflowStore, Depends(workflow_store)]
):
    return store.status(LOCAL_USER_ID, str(conversation_id))


@app.get("/chat/{conversation_id}/workflows/events", response_class=EventSourceResponse)
async def workflow_events(
    conversation_id: UUID, store: Annotated[WorkflowStore, Depends(workflow_store)]
) -> AsyncGenerator[ServerSentEvent]:
    previous = None
    while True:
        status = store.status(LOCAL_USER_ID, str(conversation_id))
        if status != previous:
            yield ServerSentEvent(event="workflow", data=status)
            previous = status
        if not status["active"]:
            yield ServerSentEvent(event="done", data={})
            return
        await asyncio.sleep(0.25)


@app.post("/chat/{conversation_id}/workflows/{request_id}")
async def resolve_workflow(
    conversation_id: UUID,
    request_id: UUID,
    body: WorkflowReply,
    store: Annotated[WorkflowStore, Depends(workflow_store)],
):
    try:
        return store.respond(
            LOCAL_USER_ID,
            str(conversation_id),
            str(request_id),
            body.status,
            body.value,
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


async def stream_chat_events(agent, runner, session, message):
    pending: asyncio.Queue[ServerSentEvent | None] = asyncio.Queue(maxsize=16)

    async def emit_progress(payload):
        await pending.put(ServerSentEvent(event="plan_progress", data=payload))

    async def produce():
        token = progress.set(emit_progress)
        try:
            async with aclosing(
                agent.stream_text(runner, session=session, message=message)
            ) as text:
                async for chunk in text:
                    await pending.put(
                        ServerSentEvent(event="text", data={"text": chunk})
                    )
        except Exception:
            await pending.put(None)
            raise
        finally:
            progress.reset(token)
        await pending.put(None)

    producer = asyncio.create_task(produce())
    try:
        while True:
            try:
                event = await asyncio.wait_for(pending.get(), timeout=10)
            except TimeoutError:
                yield ServerSentEvent(comment="ping")
                continue
            if event is None:
                await producer
                return
            yield event
    finally:
        producer.cancel()
        await asyncio.gather(producer, return_exceptions=True)


@app.post("/chat", response_class=EventSourceResponse)
async def chat(
    request: Request,
    body: ChatMessage,
    session: Annotated[Session, Depends(chat_session)],
    runner: Annotated[Runner, Depends(chat_runner)],
) -> AsyncGenerator[ServerSentEvent]:
    agent: Orchestrator = runner.agent
    fields = request_log_fields(request.scope)
    started_at = perf_counter()
    outcome = "chat_turn_cancelled"
    usage = TurnUsage(agent.prompt_format) if body.include_usage else None
    context_token = current_usage.set(usage)

    try:
        session_data: dict[str, str | bool] = {
            "conversation_id": session.id,
            "session_id": session.id,
        }
        if request.app.state.workflows is not None:
            session_data["workflows"] = True
        yield ServerSentEvent(
            event="session",
            data=session_data,
        )
        async with aclosing(
            stream_chat_events(agent, runner, session, body.message)
        ) as events:
            async for event in events:
                yield event
    except Exception:
        outcome = "chat_turn_failed"
        logger.exception(
            outcome,
            extra={
                **fields,
                "duration_ms": round((perf_counter() - started_at) * 1000, 2),
            },
        )
        yield ServerSentEvent(
            event="error",
            data={"message": "The assistant could not complete this turn."},
        )
    else:
        outcome = "chat_turn_completed"
        store = request.app.state.workflows
        if store is not None:
            status = store.status(LOCAL_USER_ID, session.id)
            if status["active"]:
                yield ServerSentEvent(event="workflow", data=status)
        if usage is not None:
            yield ServerSentEvent(
                event="usage",
                data={
                    "prompt_format": usage.prompt_format,
                    "agents": [item.model_dump() for item in usage.agents.values()],
                },
            )
        yield ServerSentEvent(event="done", data={})
    finally:
        current_usage.reset(context_token)
        if outcome != "chat_turn_failed":
            logger.info(
                outcome,
                extra={
                    **fields,
                    "duration_ms": round((perf_counter() - started_at) * 1000, 2),
                },
            )
