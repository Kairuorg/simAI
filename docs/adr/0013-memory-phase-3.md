# ADR-0013: Memory, retrieval and context for Phase 3

Status: Accepted (2026-12-14, implemented in Phase 3)

## Context
Phase 3 adds long-term memory: storage, embeddings, hybrid retrieval, a Context Engine
that injects relevant memories into chat, a candidate approval flow and a memory UI.
ADR-0010 and MEMORY_DESIGN.md set the direction. Measurements during implementation
led to the deviations below.

## Decision

### Storage and write rules
- Tables: `memory_items`, `memory_versions`, `memory_embeddings`
  (PK `memory_id, model_id`), `memory_suppressions`, `memory_settings`, and
  `context_snapshots` (owned by the context module).
- **Write rules live in code** (`memory.service`):
  - Entries added in the UI are `approved`, `origin=user_stated`, confidence 1.0.
  - The model can only *propose* (`memory_propose`): `pending`, `origin=inferred`,
    confidence 0.6, or 0.3 when the run is tainted.
  - The model has no tool to approve, edit or delete memory.
  - The model cannot propose `restricted` memories.
  - Proposals are refused when memory is off, the type is disabled, or the text
    contains a suppression pattern.
- Limits: 1,000 characters per item, 10,000 items per owner. Control and format
  characters (e.g. bidi overrides) are rejected.
- **Reject and delete are hard deletes.** The item, its versions and its embeddings
  for every model are removed in one transaction.
- The append-only audit log records ids and metadata only, never memory content, so
  no copy survives a deletion.

### Duplicates and contradictions
Detection is deterministic: pg_trgm `similarity` over the folded text, plus cosine
similarity when embeddings exist.
- **Duplicate:** equal folded text, or trigram ≥ 0.9, or cosine ≥ 0.97. The write is
  refused (409 `duplicate`; the tool returns `already_remembered`).
- **Possible conflict:** same type and (trigram ≥ 0.35 or cosine ≥ 0.8). The match is
  stored in `conflicts` for the owner to review.
  - When approving, the owner can supersede the old item (`status=superseded`,
    `superseded_by`); superseded items are not retrieved.
- Measured trigram values:

  | Pair | Trigram |
  |---|---|
  | "sütlü" / "sütsüz" | 0.72 |
  | "Ankara'da" / "İzmir'de yaşıyorum" | 0.39 |
  | Unrelated | ~0.22 |

- An LLM consolidation pass is deferred to Phase 4 (it needs the job queue).

### Full-text search (deviation from ADR-0010)
- Postgres' Turkish stemmer misses many inflections ("içerim" and "içiyor" do not
  match). Language detection is also unreliable for short texts.
- So `tsv` combines Turkish stems, English stems and `simple` tokens of a *folded* copy
  of the text (`search_text`: lower case, Turkish letters mapped to ASCII). There is no
  per-record language.
- Queries drop a short stopword list, then OR together the Turkish stems, the English
  stems and 5-character prefix matches (`:*`) of the folded words.

### Vectors (deviation from ADR-0010)
- An untyped pgvector `vector` column, exact cosine scan, **no HNSW index**.
- Measured on 5,000 synthetic 1024-dimensional memories in a worst-case query, where
  almost every row matches the full-text query:

  | Search | p50 | p95 |
  |---|---|---|
  | Hybrid | 98 ms | 102 ms |
  | FTS only | 87 ms | 90 ms |

- At personal scale this is acceptable. An HNSW index needs a fixed dimension per
  column; add it when a deployment exceeds about 20k memories.
- No numpy or pgvector-python dependency: vectors are passed in pgvector's text form.

### Ranking
- Reciprocal Rank Fusion (k=60) of the FTS and vector ranks, multiplied by a
  confidence weight `0.7 + 0.3c` and a recency weight
  `0.8 + 0.2·exp(-age_days/180)`. Everything runs in one SQL query.
- Only `approved`, unexpired items within the allowed sensitivities are candidates.
- **Vector-only matches below cosine 0.5 are dropped.** Measured with bge-m3 on the
  golden set:
  - relevant pairs: all ≥ 0.505;
  - unrelated pairs: 95% < 0.507.

### Embeddings
- `EmbeddingService` wraps any backend with an OpenAI-compatible `/v1/embeddings`
  endpoint. The default is the local Ollama `bge-m3` (1024 dimensions),
  `SIMAI_EMBEDDING_MODEL=openai_compat:bge-m3`.
- The embedder's data-class ceiling is the ceiling of its provider. It is checked in
  code before any call.
- Each call writes a `usage_ledger` row.
- Embedding is best effort:
  - On write: a failure leaves the item unembedded.
  - On query: 5 s timeout, then FTS only.
  - The maintenance loop (every 30 s) backfills up to 16 items per tick, including
    after a model change.

### Context Engine
- For each chat turn, the engine retrieves at most 6 approved memories
  (4,000 characters in total). It searches with the user's message and only accepts
  memories whose sensitivity every available model in the route may receive.
- The memories go into a `<memory_context>` block prepended to the **current** user
  turn, not into the system prompt. The system prompt and earlier turns stay
  byte-identical, which keeps provider prompt caching effective.
- `<` and `>` inside memory text are neutralised. The block is presented as data, not
  instructions.
- The block is held in the run checkpoint separately from the messages and is
  **cleared when the run ends**, so finished runs keep no copy.
- `context_snapshots` stores ids, types, scores and character counts, never content.
  `GET /api/runs/{id}` returns them, and SSE emits `context.used` with short previews
  for the UI.
- The run's data class is raised to the highest sensitivity injected.

### Tool output data class (closes a Phase 2 gap)
- The harness raises the run's data class to a tool's `data_class_out` after the tool
  succeeds. The gateway then refuses providers below it.
- `memory_search` returns at most the lowest ceiling among the configured providers.

## Consequences
- Memory works without embeddings (FTS only, recall@5 0.964 on the golden set). With
  local bge-m3, recall@3 and recall@5 are 1.0.
- Finished runs still hold `memory_search` results and the assistant's replies.
  Deleting a memory does not rewrite past conversations. Deleting a conversation
  clears its content from the runs, tool calls and approvals that outlive it.
- Entities (`entities`, `memory_entities`), retention policies and the consolidation
  worker are deferred.
