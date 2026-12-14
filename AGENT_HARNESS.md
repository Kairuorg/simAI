# Agent Harness Design

Status: **Accepted; partially implemented (Phase 2).** See ADR-0012 for what Phase 2
implements and what it defers.

## Implemented in Phase 2

| Area | Implementation |
|---|---|
| States | `queued → executing ⇄ awaiting_approval → completed / failed / cancelled` (`simai.harness.state.RunStatus`). `preparing`, `planning`, `verifying`, `awaiting_event` and `paused` are not used yet. |
| Execution | Phase 4: `run.execute` jobs on the worker process (`Harness.enqueue` / `handle_job`), one PostgreSQL advisory lock per run, leased jobs (ADR-0014). |
| Checkpoint | JSONB on `runs.checkpoint`: messages, pending tool results, iteration, sequence, repeat counters. |
| Budgets | `SIMAI_RUN_MAX_ITERATIONS` (8), `SIMAI_RUN_MAX_COST_USD` (0.50), `SIMAI_DAILY_COST_LIMIT_USD` (2.00, UTC day), wall clock 600 s per segment. Checked before every model call; `max_tokens` capped to what the budget can pay; tools never run once the budget is spent. |
| Tool calls | Persisted `proposed` first, validated (`extra=forbid`), policy-checked, `executing` committed before the handler runs, handler in a savepoint with a timeout. A non-idempotent timeout → `uncertain`. |
| Approvals | `action_hash`-bound, single-use, 30 min TTL; reject/expire send an error result to the model; the run resumes. |
| Loop safety | Repeat detector (3×), cancellation checked between steps and right after each model call, emergency stop (`SIMAI_EMERGENCY_STOP`). |
| Recovery | Phase 4: a run left `executing` by a dead worker is **resumed** from its checkpoint by the next worker; its `executing` tool calls become `uncertain` (never re-run), an unanswered tool turn is completed with the same idempotency keys, `run.recovered` is emitted. |
| Not yet | Context Engine and snapshots (Phase 3), plan step, verifier, `verify_outcome()` probes, `run_steps`/`policy_decisions` tables, token budgets. |

The original design follows.

The harness is SimAI's own execution engine. It does not use LangChain, LangGraph or
CrewAI. The agent loop, state, and tool-execution control all live in `simai.harness`
and `simai.tools`.

## Run model

Every run has a unique `run_id` and `trace_id`, plus a `kind` (`chat`, `proactive`,
`workflow_step`, `verify`), an optional `task_id`/`goal_id`, a trigger reference, and
budgets frozen at start:

| Budget | Example default | On exceed |
|---|---|---|
| max_iterations | 8 (Phase 2 default) | stop → `failed(budget_exceeded)` |
| max_tokens | per routing rule | stop |
| max_cost (estimated) | per run / task / daily / monthly | stop, or ask the user to extend |
| wall_clock | 10 min interactive, 60 min background | stop |

## State machine

```
queued → preparing → (planning) → executing ⇄ awaiting_approval
                                         ⇄ awaiting_event
                                  → verifying → completed
any active state → paused | cancelled | failed
```

The state, a checkpoint (messages so far, plan, step pointer, usage), and a lease
(`lease_owner`, `lease_expires_at`) are persisted in `runs`. A worker renews its lease
with a heartbeat. If the lease expires, another worker may claim the run.

## Loop

1. **Intake** — trigger (user message, event, schedule). Verify the actor and load
   the assistant profile and autonomy level.
2. **Context** — `context.build()` assembles layered context and writes a
   `context_snapshot` (IDs only).
3. **Tool selection** — a dynamic subset of tools, pre-filtered by policy so the
   model never sees tools it could not use in this run.
4. **Plan (optional)** — for multi-step tasks the model returns a structured plan,
   validated with Pydantic. Simple requests go straight to the tool loop.
5. **Act** — model call → zero or more tool calls. Each tool call is handled as:
   1. Persist it as `proposed` with `params_hash` and a deterministic
      `idempotency_key = H(run_id, step_seq, tool, params_hash)`.
   2. `ToolExecutor` validates the arguments against the JSON schema, then calls
      `policy.evaluate()` → `allow | require_approval | deny`.
   3. `require_approval` creates an approval bound to `action_hash`, moves the run to
      `awaiting_approval`, checkpoints it, and releases the worker.
   4. `allow` marks the call `executing`, runs it with a timeout, validates the
      output schema, truncates it, labels it `untrusted`, and records `succeeded`
      or `failed`.
6. **Checkpoint** after every step.
7. **Re-plan** when a step fails or returns unexpected data, within budget.
8. **Verify** — deterministic validators first: schema, citations exist in tool
   outputs, no unapproved side effects. Optionally, an *independent* verifier call
   with isolated context. Self-assessment and independent verification are stored
   separately.
9. **Finish** — propose memory candidates, notify, close the audit record.

## Idempotency and recovery

- A tool that reports `idempotent: true`, or that accepts an idempotency key the
  external system honours, may be retried automatically.
- A tool call found in `executing` after a crash, where the tool is **not**
  idempotent, becomes `uncertain`. The harness then:
  1. runs the tool's `verify_outcome()` read probe, if it has one (e.g. "does a
     draft with this client-generated ID exist?");
  2. otherwise asks the user. It never blindly re-executes.
- Jobs and events carry `dedupe_key`s, so duplicate triggers never create
  duplicate runs.

## Loop safety

- Iteration, token, cost and time budgets.
- Repeat detector: the same `(tool, params_hash)` three times → stop with an error.
- Cancellation flag checked between steps, and an emergency stop switch.
- The model cannot create persistent goals or change policies. No such tools exist.

## Error taxonomy (drives retries)

`provider_unavailable` (retry with backoff, then fallback model) · `timeout`
(retry if idempotent) · `invalid_tool_output` (no retry; the model is told) ·
`policy_denied` (no retry) · `auth_expired` (pause and notify "reconnect") ·
`budget_exceeded` (stop) · `uncertain_side_effect` (verify, or ask the user).
