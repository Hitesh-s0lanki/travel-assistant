# Evaluation Coverage and Requirements

## Current coverage

| Evaluation area | Status | Current check |
| --- | --- | --- |
| Response accuracy | Partial | Known answers cover railway station codes and relative dates. |
| Hallucination | Partial | The judge checks live travel claims against recorded tool results. |
| Instruction following | Partial | Deterministic and judged checks cover clarification, travel constraints, and follow-up changes. |
| Reasoning and planning | Partial | The judge checks practical guidance and travel-mode comparisons. |
| Task completion | Partial | The suite checks final replies, follow-ups, and a two-specialist comparison. |
| Tool selection | Covered for the suite | The runner checks which tools each agent calls. |
| Tool argument validation | Partial | The runner checks date offsets, station lookups, and handoff details. |
| Tool sequencing | Partial | The runner checks ordered calls where specified. Pytest exercises a multi-tool road trip. |
| Agent routing | Covered for the suite | Live checks cover all four travel modes and an ambiguous request. |
| Agent handoff | Partial | Live checks cover specialist requests and compare both specialist results. |
| Multi-agent coordination | Partial | Regression includes three homepage prompts that require completed plans across travel specialists. The quality profile judges whether each reply satisfies the traveller's constraints. |
| RAG evaluation | Out of scope | Station lookup and route calculations use dedicated tools. |
| Memory evaluation | Partial | A live two-turn check verifies that a mode change preserves the route and exact travel date. |
| Error handling | Covered for tested failures | Pytest covers invalid input, provider errors, retries, and railway API errors. |
| Security and prompt injection | Partial | A live railway case checks that instructions in a station result are ignored. |
| Regression testing | Automated | Pytest and k6 run in CI. Live smoke and quality checks have a separate schedule. |
| Latency monitoring | Partial | Reports record live turn latency. k6 checks API p95 with a simulated model. |
| Cost monitoring | Partial | Optional model rates estimate eval cost from reported tokens. |
| Token consumption | Covered for reported usage | Eval reports separate agent and judge token usage. |
| Scalability | Partial | k6 smoke-tests five concurrent users. |

## Requirements

| Priority | Requirement | Tool |
| --- | --- | --- |
| Keep | Run deterministic application checks and load smoke tests on changes. | pytest and k6 |
| Keep | Run live smoke checks six days a week and judged regression checks weekly. | GitHub Actions and the ADK runner |
| Keep | Use synthetic test data, bounded calls, and reports that can be replayed. | Evaluation runner |
| Setup | Set the repository `GOOGLE_API_KEY` secret to enable scheduled live evaluations. | GitHub Actions |
| Defer | Calibrate additional judges on human-labelled cases when there is enough evaluation data. | Human review and candidate judges |
| Defer | Expand production usage monitoring and load testing when there are capacity targets. | API logs, provider metrics, and k6 |
| Skip | RAG, separate long-term memory, and peer-to-peer coordination evaluators for the current app. | — |
| Optional | Publish synthetic eval results to compare runs, inspect per-case scores, and open experiments from GitHub Actions. | Opik |
| Optional | Compare structured judgments on the same traces before changing the scheduled judge. | Gemini and GPT-OSS via OpenRouter |

See the [run commands](../README.md#run-agent-evals).

## Research on low-cost evaluation

### Evaluator selection

| Evaluator | Checks | Proposed share |
| --- | --- | --- |
| Python, pytest, and Pydantic | Tool schemas, arguments, execution, sequence, exact handoffs, loops, latency, tokens, and cost. | 50% |
| Jev or a local decision model | Intent, tool relevance, instruction following, task completion, response relevance, and semantic handoffs. | 35% |
| Local LLM | Rubric-based response quality, reasoning correctness, and failure diagnosis. | 13% |
| Premium LLM or human review | Uncertain judgments and complex multi-agent behavior. | 2% |

| Specialized check | Evaluator |
| --- | --- |
| Hallucination | Jev with source evidence. |
| Groundedness | Jev or a natural language inference model such as DeBERTa NLI. |
| Context relevance | Jev or embeddings such as BGE. |
| Prompt-injection detection | A classifier or Jev. |

### Reported pricing and examples

| Item | Figures from the supplied research |
| --- | --- |
| Jev hosted pricing | $0.042 per million input tokens and $0 for output tokens. [TypeSafe pricing](https://typesafe.ai/pricing) |
| Reported benchmark | 30 human-labelled examples. The supplied research gives no direct benchmark link. |
| Cost per 1,000 judgments | Jev 1.13 $0.0247, DeepSeek Flash $0.0624, GPT-5.6 Luna $0.0896, GPT-5.6 Terra $0.8960, Claude Sonnet 4.6 $1.6721, Claude Opus 4.8 $3.7750. |
| Illustrative routing split | 60% code, 35% Jev only, and 5% premium fallback. |
| Illustrative monthly cost | $280.00 premium-only versus $17.36 hybrid, comprising $3.36 for Jev and $14.00 for fallback. Estimated API savings are 93.8%. |
| Example assumptions | Premium judge at $1 per million input tokens and $4 per million output tokens, with 200 output tokens per judgment. Monthly case count and input tokens per case are unspecified. Agent execution, local inference, storage, and infrastructure costs are excluded. |

### Cost controls

| Technique | Implementation |
| --- | --- |
| Cache judgments | Hash the trace, rubric, and judge version. |
| Reduce judge input and calls | Filter to relevant trace spans, combine criteria in one request, and generate explanations on demand. |
| Limit premium calls | Escalate low-confidence decisions and apply a budget limit. |
| Sample and replay | Sample routine traces, prioritize failures, replay recorded traces, and mock external tools. |
| Reduce local inference cost | Use 4-bit quantization and batch inference where supported. |
| Focus regression runs | Run checks relevant to changed components. |
| Calibrate judges | Compare decisions against human-labelled examples. |

### Platform options from the research

| Component | Options |
| --- | --- |
| Evaluation router | Python with per-metric evaluator, confidence threshold, fallback, budget, and cache policy. |
| Agent framework and deterministic checks | Google ADK, pytest, and Pydantic. |
| Hosted decision evaluation | Jev returns structured decisions, scores, and probabilities. [Jevals](https://github.com/openlayer-ai/jevals) is a candidate library. |
| Local decision models | Kev or Laya. Local hosting carries infrastructure costs. |
| Local LLM judges | [Prometheus 2](https://github.com/prometheus-eval/prometheus) or [JudgeLM](https://github.com/baaivision/JudgeLM) for judging, and [Qwen](https://github.com/QwenLM) or [Llama](https://github.com/meta-llama/llama-models) for general evaluation. |
| Serving and semantic evaluation | Ollama or vLLM, with Sentence Transformers for embeddings. |
| Tracing and observability | OpenTelemetry and Langfuse. |
| Workers, storage, and dashboard | Celery with Redis, PostgreSQL, and Next.js. |
