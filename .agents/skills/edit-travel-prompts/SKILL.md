---
name: edit-travel-prompts
description: Change runtime travel agent prompts, specialist routing, or tools exposed to agents. Use when a change must work in Markdown and ObjectGraph or needs matching routing eval coverage.
---

# Edit travel agent prompts

1. Find the affected agent in [src/agents](../../../src/agents/) and its paired `.md` and `.og` files in [src/agents/prompts](../../../src/agents/prompts/). Change both files when changing behavior. Shared requirements belong in both `guardrails` files and are appended by `BaseAgent`.
2. In ObjectGraph, put instructions needed on every request in an `always` node. Use indexed keywords for request-specific nodes and `->[:requires] node_id` for prerequisites. The selector uses the current request or, when it finds no match, the most recent matching user message. Check that a follow-up can still select the needed instructions after a topic or mode switch.
3. Register a new orchestrator specialist in [registry.yaml](../../../src/agents/registry.yaml) and register its class and tool names in [registry.py](../../../src/agents/registry.py). The Orchestrator renders registry IDs and descriptions into both prompt formats and dispatches the registry agents through ADK. When road tools change, check which tools are exposed by the API specialist and which are available to terminal chat through `RoadwayAgent.for_terminal()`.
4. Verify prompt loading, graph selection, and routing with the simulated model before using live evals. Update existing cases under [tests/evals](../../../tests/evals/) when expected behavior intentionally changes. A live smoke or regression run can check model behavior when requested.

```sh
uv run --locked python -m pytest tests/test_agents.py tests/test_chat_integration.py tests/test_eval_suite.py
uv run --locked python -m tests.evals.run --profile regression --list
```
