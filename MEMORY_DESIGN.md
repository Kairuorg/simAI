# Memory Design

Status: **Implemented in Phase 3, with the deviations in ADR-0013.**

What differs from the plan below:

- **Not built yet:** entities, retention policies and the consolidation worker.
- **Approval states:** there is no `rejected` state; rejecting a suggestion deletes it.
- **Full-text search:** a single folded Turkish+English index; there is no per-record
  language.
- **Vector search:** an exact cosine scan; there is no HNSW index.
- **Sensitive data:**
  - the assistant cannot propose `restricted` memories;
  - the owner may add them in the UI;
  - each model only receives memories up to its data-class ceiling.

## Memory types

| Type | Stored in | Examples |
|---|---|---|
| Working | the run checkpoint (not the memory table) | current task scratch state |
| Episodic | `memory_items(type=episodic)` | completed tasks, decisions, notable events |
| Semantic | `memory_items(type=semantic)` + `entities` | people, companies, projects, long-term goals |
| Procedural | `memory_items(type=procedural)` | approved ways of working, reusable procedures |
| Preference | `memory_items(type=preference)` | communication style, notification preferences |

## Record metadata

`id`, `type`, `content`, `summary`, `origin` (`user_stated` / `inferred` /
`imported`), `source` + `provenance` (message / run / document / tool call IDs),
`confidence`, `sensitivity` (public / internal / personal / confidential /
restricted), `retention_policy`, `expires_at`, `verification_status`,
`approval_status` (pending / approved / rejected), `version`, `superseded_by`,
`created_at`, `updated_at`, related entities (via `memory_entities`), and `tsv`
(a generated FTS column).

## Write path

1. Facts the user states explicitly are stored as `approved`, with `origin = user_stated`.
2. Inferred facts become `pending` candidates that the user reviews in the Memory UI.
3. **Facts derived from untrusted content (email, web, MCP output) are never
   auto-approved.** This is the defence against memory poisoning.
4. Facts that are sensitive, or that match a `memory_suppressions` rule ("don't
   remember X"), are not stored automatically.
5. Each edit creates a `memory_versions` row. Corrections supersede; they do not
   overwrite history silently.

## Retrieval (hybrid)

One SQL query combines:

- full-text rank (Postgres FTS; Turkish or English config chosen by the record's language)
- vector rank (pgvector HNSW, cosine)
- **Reciprocal Rank Fusion** of the two lists
- recency decay and a confidence weight
- metadata filters: type, sensitivity ≤ the target endpoint's ceiling, entities,
  approval_status = approved (pending candidates are excluded by default)

## Embeddings

A provider-independent `Embedder` interface. Default: local Ollama `bge-m3`
(multilingual). Each embedding stores its `model_id`. Changing the embedding
model triggers a background re-embed job. Until it finishes, retrieval falls back
to FTS for records that are not yet embedded.

## Consolidation worker

A nightly job with a budget:

1. **Deterministic steps:** expiry, exact duplicates, and near-duplicates (same
   entity + cosine similarity above a threshold).
2. **LLM step,** only for small clusters with suspected contradictions, and only if
   the budget, data class and user settings allow it.
3. The output is **proposals** (merge, supersede, mark stale), surfaced for user approval.
4. The worker can never change policies, tool permissions, or goals.

## User controls

View, search, edit, delete, a per-category switch to turn memory off, "don't
remember this" rules, and export (JSON + Markdown).

## Deletion semantics

- A hard delete of the row, its versions, embeddings and entity links happens in
  one transaction.
- Context snapshots store only IDs, so no content lingers there.
- Derived artifacts that quote a memory are listed to the user during deletion.
- **Backups:** deleted data persists in encrypted backups until they rotate out
  (default retention 14 days). This is documented in PRIVACY.md.
