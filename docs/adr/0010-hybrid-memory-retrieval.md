# ADR-0010: Hybrid memory retrieval in Postgres; local default embeddings

Status: Proposed (2026-12-13)

## Decision
- Store memory in Postgres: Postgres FTS (Turkish or English config) plus pgvector
  HNSW, combined with Reciprocal Rank Fusion, recency and confidence weights in
  one SQL query.
- No separate vector DB and no graph DB. Relations live in `entities` and `memory_entities`.
- Default embedder: local Ollama `bge-m3` (multilingual), so memory text is not
  sent to a cloud provider just to be embedded. API embedders are optional.
  `model_id` is stored per embedding, and changing the model triggers a re-embed.

## Consequences
+ One datastore; deletion is a single transaction; consistent backups.
− On a CPU-only VPS, local embedding throughput is limited. This is acceptable at
  personal scale, and the real throughput will be measured in Phase 3.
