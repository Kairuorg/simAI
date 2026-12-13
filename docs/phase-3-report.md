# Phase 3 Report — Memory

Date: 2026-12-14 · Status: complete locally; **CI has not run yet** (no remote exists).
Awaiting owner approval for Phase 4.

## Delivered and verified

| Item | Evidence |
|---|---|
| Memory schema: items, versions, embeddings, suppressions, settings; context snapshots (migration 0003, pg_trgm) | `test_models_match_migrations`; downgrade → upgrade on the test DB; applied to the dev DB |
| Embeddings via the OpenAI-compatible endpoint (default local Ollama `bge-m3`, 1024 dims), data-class gated, usage ledger, best effort + backfill | `test_embedding_failure_falls_back_and_backfills`, `test_confidential_memory_is_not_sent_to_the_embedder`, unit tests for the adapter and the gate |
| Hybrid retrieval: folded Turkish/English FTS + prefix matching, pgvector cosine (min 0.5), RRF, confidence and recency weights, owner/status/sensitivity/expiry/type filters | golden-set tests, `test_turkish_folding_and_inflection`, `test_search_respects_owner_status_sensitivity_and_expiry` |
| **Retrieval@k on a synthetic golden set** (30 memories, 28 queries, Turkish + English) | CI gate: recall@5 ≥ 0.90. Measured: FTS only 0.964; hybrid with real `bge-m3` recall@1 0.982, recall@3/5 1.000, MRR 1.000 |
| **Contradiction detection** and duplicate refusal; approve with supersede | `test_duplicates_are_refused_and_conflicts_flagged` |
| **Deletion removes versions and embeddings**; no memory content in the audit log | `test_delete_removes_row_versions_and_embeddings` |
| Candidate approval: `memory_propose` only creates pending items; tainted runs flagged (confidence 0.3); suppressions and switches refuse proposals; reject = hard delete | `test_assistant_proposes_owner_approves_then_context_is_used`, `test_candidates_from_tainted_runs_are_flagged`, `test_suppression_and_switches_refuse_candidates`, `test_reject_deletes_the_candidate` |
| Context Engine: approved memories prepended to the current turn within the route's data-class ceiling; earlier turns and system prompt unchanged; block dropped from the run when it ends; ID-only snapshot; `context.used` SSE event | `test_assistant_proposes_owner_approves_then_context_is_used`, `test_context_respects_the_provider_data_class_ceiling`, `test_confidential_memory_reaches_a_confidential_provider`, `test_unrelated_message_gets_no_context`, `test_memory_off_disables_context_and_tools` |
| `memory_search` limited to the lowest configured provider ceiling | `test_memory_search_tool_stays_within_the_tool_ceiling` |
| Tool `data_class_out` now raises the run's data class (Phase 2 gap) | `test_confidential_tool_output_blocks_lower_ceiling_models` |
| Conversation deletion removes its content from runs, tool calls and approvals (pre-existing Phase 2 gap found during this phase) | `test_deleting_a_conversation_removes_transcript_copies` |
| Memory API (list/search, create, edit with versions, approve/reject, delete, export JSON/MD, suppressions, settings), owner-scoped, CSRF | `test_memory_api_crud_export_and_settings` |
| Memory page (tr/en): suggestions with conflict review, search, add, edit, history, delete, export, "don't remember" rules, switches; chat shows memories used and pending suggestions | Playwright `e2e/memory.spec.ts` (4 tests), vitest |
| Real models (manual, throwaway stack, local only, $0) | Ollama `qwen3.5:4b` proposed "Kahveyi sütsüz ve şekersiz içerim." via `memory_propose`; after approval, "kafein tercihim" found it by semantic search only; the next chat received it as context (`context.used`); delete → empty; audit chain OK |

## Test results (this machine, 2026-12-14)

- **Backend:** ruff and format clean; pyright strict 0 errors; import-linter 2/2
  contracts kept; **pytest 183 passed, 2 deselected (eval)**. Memory, runtime and
  approval tests were repeated 3×: no flakes.
- **Evals:** `pytest -m eval` 2 passed (results above). Latency over 5,000 synthetic
  1024-dim memories, worst-case query:

  | Search | p50 | p95 |
  |---|---|---|
  | Hybrid | 98 ms | 102 ms |
  | FTS only | 87 ms | 90 ms |

- **Web:** eslint, tsc and prettier clean; **vitest 14 passed**; production build OK.
- **E2E:** **12 passed** (`./scripts/e2e.sh`). The stub now also serves `/v1/embeddings`.
- **Security:**
  - gitleaks: the only finding in the working tree is the gitignored `.env`; full
    history clean;
  - pip-audit: no known vulnerabilities;
  - npm audit: 0;
  - licenses: 42 Python distributions and 20 npm production packages, none denied;
  - zizmor: not re-run (no workflow changes); no new dependencies.

## Not done / deferred

- Entities (`entities`, `memory_entities`), retention policies, and the LLM
  consolidation worker. The worker needs the Phase 4 job queue. Expired memories are
  hidden from retrieval, but not deleted yet.
- No HNSW index (measured unnecessary at personal scale; see ADR-0013).
- Past assistant replies that used a memory are not rewritten when the memory is
  deleted. Deleting the conversation removes them.
- The memories-used chip is shown for the latest run only; older messages do not show it.
- CI has not run on GitHub (no remote).

## Architecture decisions

ADR-0013. In short:
- Folded Turkish+English FTS with prefix matching, instead of per-record language.
- Exact vector scan, instead of HNSW.
- Context goes in the current user turn, to keep provider prompt caching effective.
- Deterministic conflict detection (trigram + cosine).
- The model can only propose memories.
- The audit log stores ids only.

## Security

- **Memory poisoning:**
  - model proposals are always pending, and proposals from tainted runs are flagged;
  - there is no model tool to approve, edit or delete memory;
  - injected memory is wrapped, with `<`/`>` neutralised, and presented as data.
- **Data classes:**
  - memories above a provider's ceiling never reach it (context, embeddings,
    `memory_search`);
  - tool output classes now propagate to the run.
- **Deletion:** item, versions and embeddings are removed in one transaction; the
  audit log, context snapshots and finished runs keep no memory text.
- **Input limits:** content length, item count and control characters are validated
  server-side.
- **Embedding backend:** with the default configuration it is local Ollama, so memory
  text is not sent to a cloud provider for embedding.

## Resource use

- `bge-m3` runs in the host's Ollama. Embedding is about 40 ms per query on an M1 Pro.
- One manual check with the local model: 6 embedding calls and 4 chat calls, $0.
- No paid API calls in this phase.

## Verification commands

```bash
cd backend
uv run ruff check src tests && uv run pyright && PYTHONPATH=src uv run lint-imports
SIMAI_TEST_DATABASE_URL=postgresql+asyncpg://simai:<pw>@127.0.0.1:55432/simai_test uv run pytest -q
SIMAI_TEST_DATABASE_URL=... uv run pytest -m eval -s tests/integration/test_memory_eval.py   # needs ollama bge-m3
cd ../web && npm run lint && npm run typecheck && npm test && npm run build
cd .. && ./scripts/e2e.sh
```

## Next phase

Phase 4, Proactive (requires owner approval):
- jobs (SKIP LOCKED, leases) and a worker, so runs survive restarts;
- scheduler with a leader lock;
- events with dedupe, rules, goals and in-app notifications;
- the memory consolidation job.
