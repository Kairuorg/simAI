# ADR-0012: Agent runtime shape for Phase 2

Status: Accepted (2026-12-14, implemented in Phase 2)

## Context
Phase 2 adds the model gateway, the harness, tools, policy, approvals, audit and SSE
chat. The job queue and the worker process arrive in Phase 4. Several choices had to
be made before then, and some of them deviate from the Phase 0 plans.

## Decision
- **Runs execute in the API process** as asyncio tasks (`Harness.start`), one lock per
  run. Phase 4 moves execution to the worker via the Postgres queue. On startup, runs
  left `queued`/`executing` become `failed(interrupted)` and tool calls left `executing`
  become `uncertain`. They are never replayed blindly.
- **SSE events come from an in-memory bus** with per-run sequence numbers
  (`Last-Event-ID` / `?after=`). Channels are dropped 10 minutes after they close; the
  database stays the source of truth, so a client with no live channel gets a status
  snapshot. Phase 4 replaces the bus with `LISTEN/NOTIFY`.
- **Catalog and policy are TOML** (stdlib `tomllib`), not YAML: no extra dependency.
  `llm/catalog.toml` holds capabilities and prices with a `price_source`. Undeclared
  OpenAI-compatible models are treated as text-only and free.
- **Model ids are `provider:name`.** Providers in Phase 2: `anthropic` (official SDK,
  `max_retries=0`, server-side refusal fallback for Opus/Sonnet, prompt caching) and
  `openai_compat` (Ollama, vLLM, LM Studio, OpenRouter… via httpx2).
- **Gateway owns retries and fallback:** 2 retries with backoff for retryable errors,
  only while nothing has been streamed; then the next model in the route. Every attempt
  writes a `usage_ledger` row and an audit `model.call` entry.
- **Budgets are hard stops** checked before each model call: iterations, per-run cost,
  daily cost (UTC day) and wall clock per execution segment. `max_tokens` is capped to
  what the remaining budget can pay for; under 1024 tokens the call is skipped. After a
  model call, tools never run if the budget is already spent.
- **Data-class gate per provider** (`*_max_data_class` settings, default `personal`).
  Chat content is classified `personal`.
- **Policy decisions are stored on `tool_calls`** (decision + rule) and in the audit
  log; the separate `run_steps` and `policy_decisions` tables are deferred.
- **Approvals bind to `action_hash = sha256(tool, schema_hash, canonical params)`**, are
  single-use and expire (30 min default). `consume()` recomputes the hash from the stored
  call, so a changed action is refused.
- **Audit log is append-only in the database** (trigger rejects `UPDATE`/`DELETE`) and
  hash-chained; writers serialize on an advisory lock. `TRUNCATE` and trigger removal
  by a superuser are not prevented; the chain makes such tampering detectable.
- **Model output is rendered as plain text** in the UI (no markdown library yet).
- **Notes** are a small real module so the approval path (destructive `notes_delete`)
  can be used end to end before external integrations exist.

## Consequences
- A restart interrupts in-flight runs (reported, never replayed). Acceptable until Phase 4.
- A single API process is assumed. Scaling to several API replicas needs Phase 4.
- Costs are estimates from the catalog; provider invoices remain the source of truth.

## Alternatives considered
- Running a worker already in Phase 2: rejected, it would duplicate Phase 4's queue work.
- YAML via PyYAML: rejected, one dependency for no gain.
- Tool-loop libraries (LangChain/LangGraph/CrewAI): excluded by the spec.
