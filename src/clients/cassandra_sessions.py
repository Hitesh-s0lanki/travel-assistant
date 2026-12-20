import json
from asyncio import to_thread
from itertools import chain
from time import time
from typing import Any
from uuid import uuid4

from cassandra.cluster import Cluster, Session as CassandraConnection
from cassandra.query import BatchStatement
from google.adk.errors._stale_session_error import StaleSessionError
from google.adk.errors.already_exists_error import AlreadyExistsError
from google.adk.events import Event
from google.adk.sessions import BaseSessionService, Session, State
from google.adk.sessions.base_session_service import (
    GetSessionConfig,
    ListSessionsResponse,
)


class CassandraSessionService(BaseSessionService):
    """Persist ADK sessions and their ordered events in Cassandra."""

    def __init__(self, cluster: Cluster, connection: CassandraConnection) -> None:
        self._cluster = cluster
        self._connection = connection
        self._create = connection.prepare("""
            INSERT INTO conversation_events
                (conversation_id, app_name, user_id, initial_state, updated_at, revision)
            VALUES (?, ?, ?, ?, ?, 0) IF NOT EXISTS
        """)
        self._read = connection.prepare("""
            SELECT app_name, user_id, initial_state, updated_at, revision, event_json
            FROM conversation_events WHERE conversation_id = ?
        """)
        self._list = connection.prepare("""
            SELECT DISTINCT conversation_id, app_name, user_id, updated_at
            FROM conversation_events
        """)
        self._owner = connection.prepare("""
            SELECT DISTINCT conversation_id, app_name, user_id
            FROM conversation_events WHERE conversation_id = ?
        """)
        self._delete = connection.prepare("""
            DELETE FROM conversation_events WHERE conversation_id = ?
        """)
        self._advance = connection.prepare("""
            UPDATE conversation_events SET revision = ?, updated_at = ?
            WHERE conversation_id = ? IF revision = ?
        """)
        self._insert = connection.prepare("""
            INSERT INTO conversation_events
                (conversation_id, sequence, event_id, invocation_id, author, event_json)
            VALUES (?, ?, ?, ?, ?, ?)
        """)

    @classmethod
    async def connect(cls, *, host: str, port: int = 9042) -> "CassandraSessionService":
        return await to_thread(cls._connect, host, port)

    @classmethod
    def _connect(cls, host: str, port: int) -> "CassandraSessionService":
        cluster = Cluster([host], port=port)
        try:
            connection = cluster.connect()
            connection.execute("""
                CREATE KEYSPACE IF NOT EXISTS irctc_chat
                WITH replication = {'class': 'NetworkTopologyStrategy', 'datacenter1': 1}
            """)
            connection.set_keyspace("irctc_chat")
            connection.execute("""
                CREATE TABLE IF NOT EXISTS conversation_events (
                    conversation_id text,
                    sequence bigint,
                    app_name text static,
                    user_id text static,
                    initial_state text static,
                    updated_at double static,
                    revision bigint static,
                    event_id text,
                    invocation_id text,
                    author text,
                    event_json text,
                    PRIMARY KEY (conversation_id, sequence)
                )
            """)
            return cls(cluster, connection)
        except Exception:
            cluster.shutdown()
            raise

    async def close(self) -> None:
        await to_thread(self._cluster.shutdown)

    async def create_session(
        self,
        *,
        app_name: str,
        user_id: str,
        state: dict[str, Any] | None = None,
        session_id: str | None = None,
    ) -> Session:
        session = Session(
            id=session_id or str(uuid4()),
            app_name=app_name,
            user_id=user_id,
            state={
                key: value
                for key, value in (state or {}).items()
                if not key.startswith(State.TEMP_PREFIX)
            },
            last_update_time=time(),
        )
        initial_state = session.model_dump(mode="json", include={"state"})["state"]
        result = await to_thread(
            self._connection.execute,
            self._create,
            (session.id, app_name, user_id, json.dumps(initial_state), session.last_update_time),
        )
        if not result.was_applied:
            raise AlreadyExistsError(f"Conversation {session.id!r} already exists.")
        session._storage_update_marker = "0"
        return session

    async def get_session(
        self,
        *,
        app_name: str,
        user_id: str,
        session_id: str,
        config: GetSessionConfig | None = None,
    ) -> Session | None:
        return await to_thread(self._load_session, app_name, user_id, session_id, config)

    def _load_session(
        self, app_name: str, user_id: str, session_id: str, config: GetSessionConfig | None
    ) -> Session | None:
        rows = (row for row in self._connection.execute(self._read, (session_id,)))
        first = next(rows, None)
        if first is None or (first.app_name, first.user_id) != (app_name, user_id):
            return None

        session = Session(
            id=session_id,
            app_name=app_name,
            user_id=user_id,
            state=json.loads(first.initial_state),
            last_update_time=first.updated_at,
        )
        session._storage_update_marker = str(first.revision)
        for row in chain((first,), rows):
            if row.event_json is not None:
                event = Event.model_validate_json(row.event_json)
                self._commit_event_to_session(session, event)

        if config and config.after_timestamp is not None:
            session.events = [
                event for event in session.events if event.timestamp >= config.after_timestamp
            ]
        if config and config.num_recent_events is not None:
            count = config.num_recent_events
            session.events = session.events[-count:] if count else []
        return session

    async def list_sessions(
        self, *, app_name: str, user_id: str | None = None
    ) -> ListSessionsResponse:
        rows = await to_thread(lambda: list(self._connection.execute(self._list)))
        sessions = [
            Session(
                id=row.conversation_id,
                app_name=row.app_name,
                user_id=row.user_id,
                last_update_time=row.updated_at,
            )
            for row in rows
            if row.app_name == app_name and (user_id is None or row.user_id == user_id)
        ]
        sessions.sort(key=lambda session: (session.last_update_time, session.user_id, session.id))
        return ListSessionsResponse(sessions=sessions)

    async def delete_session(self, *, app_name: str, user_id: str, session_id: str) -> None:
        await to_thread(self._delete_session, app_name, user_id, session_id)

    def _delete_session(self, app_name: str, user_id: str, session_id: str) -> None:
        owner = self._connection.execute(self._owner, (session_id,)).one()
        if owner is not None and (owner.app_name, owner.user_id) == (app_name, user_id):
            self._connection.execute(self._delete, (session_id,))

    async def append_event(self, session: Session, event: Event) -> Event:
        return (await self.append_events(session, [event]))[0]

    async def append_events(self, session: Session, events: list[Event]) -> list[Event]:
        if not any(not event.partial for event in events):
            return events
        if session._storage_update_marker is None:
            raise StaleSessionError("Load the conversation from Cassandra before appending events.")

        previous_revision = int(session._storage_update_marker)
        updated_at = time()
        durable_events = [
            self._trim_temp_delta_state(event.model_copy(deep=True))
            if not event.partial
            else event
            for event in events
        ]
        complete = [event for event in durable_events if not event.partial]
        revision = previous_revision + len(complete)
        batch = BatchStatement()
        batch.add(self._advance, (revision, updated_at, session.id, previous_revision))
        for sequence, event in enumerate(complete, start=previous_revision + 1):
            batch.add(
                self._insert,
                (session.id, sequence, event.id, event.invocation_id, event.author, event.model_dump_json()),
            )

        result = await to_thread(self._connection.execute, batch)
        if not result.was_applied:
            raise StaleSessionError("Conversation changed before its events could be saved.")

        for original, stored in zip(events, durable_events, strict=True):
            if not original.partial:
                self._apply_temp_state(session, original)
                self._commit_event_to_session(session, stored)
        session._storage_update_marker = str(revision)
        session.last_update_time = updated_at
        return durable_events
