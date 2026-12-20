---
name: maintain-chat-streaming
description: Update or verify the FastAPI chat stream, Next.js proxy, browser chat adapter, conversation persistence, or per-turn prompt usage.
---

# Maintain chat streaming

Follow a turn through [src/app.py](../../../src/app.py), the [Next.js proxy](../../../frontend/app/api/chat/route.ts), and the [browser adapter](../../../frontend/app/chat-adapter.ts). Use [token-details.tsx](../../../frontend/app/token-details.tsx) when changing usage display.

- Preserve the event sequence. The stream starts with `session` and sends visible reply deltas in `text`. A successful turn ends with `done`, preceded by `usage` when requested. A failed streaming turn ends with `error`. Pre-stream failures retain their HTTP status and JSON response. Keep `X-Request-ID` available through the proxy.
- Keep `conversation_id` stable across turns and prompt format switches. Preserve the legacy `session_id` alias. The API rejects overlapping turns for one conversation and releases its active-turn guard on completion, failure, and cancellation.
- Pass streaming bytes through the proxy and propagate abort signals. The adapter accumulates deltas and treats a stream that closes before its terminal event as a failure.
- Preserve ordered, complete ADK events when updating [Cassandra persistence](../../../src/clients/cassandra_sessions.py). Partial streaming events stay out of durable history. Check stale-write handling and history after restart.
- Usage data distinguishes provider-reported token counts from local instruction estimates for the two prompt formats. Keep the comparison local so it adds no model request.

```sh
uv run --locked python -m pytest tests/test_chat_integration.py tests/test_chat_e2e.py tests/test_api_logging.py
npm --prefix frontend run typecheck
```

Run the Cassandra checks in [AGENTS.md](../../../AGENTS.md) when changing persistence. See [README.md](../../../README.md) for the simulated-model k6 smoke test when changing streaming or concurrency.
