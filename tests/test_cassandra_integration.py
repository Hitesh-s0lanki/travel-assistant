from uuid import uuid4

import pytest
from google.adk.errors._stale_session_error import StaleSessionError
from google.adk.errors.already_exists_error import AlreadyExistsError
from google.adk.events import Event
from google.adk.events.event_actions import EventActions
from google.adk.sessions.base_session_service import GetSessionConfig
from google.genai import types

from src.clients.cassandra_sessions import CassandraSessionService


@pytest.mark.cassandra
@pytest.mark.asyncio
async def test_cassandra_persists_ordered_events_and_rejects_stale_writes(
    cassandra_address,
):
    host, port = cassandra_address
    owner = {"app_name": "session-service-test", "user_id": str(uuid4())}
    lookup = {**owner, "session_id": str(uuid4())}
    store = await CassandraSessionService.connect(host=host, port=port)
    try:
        chat = await store.create_session(**lookup, state={"initial": 1})
        with pytest.raises(AlreadyExistsError):
            await store.create_session(**lookup)

        stale = await store.get_session(**lookup)
        assert stale is not None and stale.events == []
        partial = Event(author="agent", partial=True)
        assert await store.append_event(chat, partial) == partial
        user = Event(
            author="user",
            timestamp=1.0,
            actions=EventActions(state_delta={"saved": 2, "temp:turn": 3}),
        )
        signature = b"\xff\x00\x80"
        model = Event(
            author="agent",
            content=types.Content(
                role="model",
                parts=[
                    types.Part(text="Reply", thought_signature=signature),
                ],
            ),
        )
        await store.append_events(chat, [user, partial, model])
        assert chat.state["temp:turn"] == 3
        with pytest.raises(StaleSessionError):
            await store.append_event(stale, Event(author="user"))

        loaded = await store.get_session(**lookup)
        assert loaded is not None
        assert [event.id for event in loaded.events] == [user.id, model.id]
        assert loaded.events[-1].content.parts[0].thought_signature == signature
        assert loaded.state == {"initial": 1, "saved": 2}
        recent = await store.get_session(
            **lookup, config=GetSessionConfig(num_recent_events=1)
        )
        assert recent is not None and [event.id for event in recent.events] == [
            model.id
        ]
        later = await store.get_session(
            **lookup, config=GetSessionConfig(after_timestamp=2.0)
        )
        assert later is not None and [event.id for event in later.events] == [model.id]
        listed = await store.list_sessions(**owner)
        assert [session.id for session in listed.sessions] == [chat.id]

        stranger = {**lookup, "user_id": "other-user"}
        assert await store.get_session(**stranger) is None
        await store.delete_session(**stranger)
        assert await store.get_session(**lookup) is not None
        await store.delete_session(**lookup)
        assert await store.get_session(**lookup) is None
    finally:
        try:
            await store.delete_session(**lookup)
        finally:
            await store.close()
