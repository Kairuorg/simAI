# Phase 2 Report — Agent runtime

Date: 2026-12-14 · Status: complete locally; **CI has not run yet** (no remote exists).
Awaiting owner approval for Phase 3.

## Delivered and verified

| Item | Evidence |
|---|---|
| Model gateway: Anthropic (official SDK 2.14) + OpenAI-compatible adapters, TOML capability/price catalog, retries, model fallback, data-class ceiling per provider, usage ledger | `tests/unit/test_llm.py` (adapters against fake HTTP transports), `test_chat_runtime.py` (retry, fallback, mid-stream failure, auth error, data-class gate) |
| Harness: checkpointed runs, budgets as hard stops (iterations, per-run cost, daily cost, wall clock), repeat detector, cancellation, startup recovery | `test_chat_runtime.py` budget/cancel/recovery tests |
| Tool registry + ToolExecutor + deterministic policy (deny by default, taint escalation, emergency stop, hidden denied tools) | `tests/unit/test_policy.py`, tool tests in `test_chat_runtime.py` |
| Approvals: hash-bound, single-use, expiring; reject / expire / changed parameters / cancel while waiting | `tests/integration/test_approvals.py` (10 tests) |
| Audit: every model call, tool decision, tool call, approval and run transition; append-only trigger; hash chain + verify endpoint | `test_audit_log_is_append_only_and_verifiable`, audit assertions in runtime tests |
| SSE chat with resume (`Last-Event-ID` / `?after=`) | `test_sse_replays_the_run`, `web/src/features/chat/run-stream.test.ts`, browser E2E |
| Onboarding (assistant name + model), chat, activity pages (tr/en) | Playwright `e2e/chat.spec.ts` (4 tests) against the real container stack with a local LLM stub |
| Real providers (manual, throwaway stack, through Caddy + SSE) | Ollama `qwen3.5:4b`: chat + `time_now` tool. Claude Opus 5.5: chat, `notes_create`, `notes_delete` with approval → approved → executed; total estimated cost $0.0216 |
| Migration 0002 | applied in Compose and tests; model/migration drift test passes |

## Test results (this machine, 2026-12-14)

- Backend: `ruff` clean, `pyright` strict 0 errors, import-linter 2/2 contracts kept,
  **pytest 150 passed** (5 repeated runs of the runtime tests: no flakes).
- Web: eslint, tsc, prettier clean; **vitest 13 passed**; production build OK.
- E2E: **8 passed** (`./scripts/e2e.sh`).
- Security: gitleaks — the only finding is the gitignored local `.env`; pip-audit: no
  known vulnerabilities; npm audit: 0; zizmor: no findings; licenses: 42 Python
  distributions and 20 npm production packages, none denied.

## Not done / deferred

- CI has never executed (no remote).
- Context Engine, memory and context snapshots → Phase 3. The prompt is a fixed system
  prompt plus the last 30 messages (60k characters).
- Worker process, leases, `LISTEN/NOTIFY` → Phase 4. Runs execute in the API process;
  a restart marks running runs as `interrupted`.
- `run_steps` and `policy_decisions` tables, token budgets, plan/verify steps, and
  `verify_outcome()` probes for `uncertain` calls.
- Policy overrides by the owner (DB/UI); policy is the shipped TOML file.
- Markdown rendering of model output (plain text only).
- Run-level token counters exclude cache-read/write tokens (cost includes them; the
  ledger stores them separately).

## Decisions (ADR-0012)

In-process runs until Phase 4; in-memory SSE bus; TOML catalog and policy; `provider:name`
model ids; gateway-owned retries/fallback; budgets as hard stops with `max_tokens`
capped by the remaining budget; data-class gate per provider; decision stored on
`tool_calls`; plain-text rendering; a notes module to exercise approvals.

## Known limitations

- Cost figures are estimates from `catalog.toml`; the provider invoice is authoritative.
- Prices for the Claude 5.5 models were taken from the Claude API skill reference
  shipped with Claude Code, not re-checked against the live pricing page.
- The audit trigger blocks `UPDATE`/`DELETE`, not `TRUNCATE` or a superuser disabling
  the trigger; the hash chain detects such changes.
- A 4B local model follows tool instructions only loosely.
- One API replica only.

## Resource use (measured, idle after tests)

api ≈ 117 MiB, postgres ≈ 137 MiB, web (Caddy) ≈ 18 MiB. Images: backend 414 MB, web 63 MB.

## Verification commands

See TESTING.md. Short form:

```bash
cd backend && uv run ruff check src tests tools && uv run pyright && PYTHONPATH=src uv run lint-imports
SIMAI_TEST_DATABASE_URL=postgresql+asyncpg://simai:<pw>@127.0.0.1:55432/simai_test uv run pytest -q
cd ../web && npm run lint && npm run typecheck && npm test && npm run build
cd .. && ./scripts/e2e.sh
```
