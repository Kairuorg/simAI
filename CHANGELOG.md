# Changelog

All notable changes are documented here. Format: Keep a Changelog. No releases yet.

## [Unreleased]

### Added
- Phase 0: architecture, threat model, ADR-0001–0010, roadmap.
- Phase 1 foundation:
  - Backend package `simai` (FastAPI, SQLAlchemy async, Alembic) with `core`, `auth`,
    `vault` and `api` modules and import-linter boundary contracts.
  - First-run setup with a one-time setup code; owner account; login/logout;
    server-side sessions; Origin check + CSRF token; login rate limiting (ADR-0011).
  - AES-256-GCM secret vault with key versioning and rotation (no API surface yet).
  - JSON logging with secret redaction.
  - Vite + React SPA: setup, login and a "Today" placeholder; Turkish/English; light/dark.
  - Docker Compose dev stack (pgvector/PostgreSQL 18, Caddy), non-root, hardened containers.
  - CI workflow (SHA-pinned actions), Dependabot with cooldown, pre-commit hooks,
    gitleaks, zizmor, pip-audit, npm audit, license checks, Playwright E2E.
- Phase 2 agent runtime (ADR-0012):
  - Model gateway with Anthropic (official SDK, prompt caching, server-side refusal
    fallback) and OpenAI-compatible (Ollama etc.) adapters, a TOML capability/price
    catalog, retries, model fallback, a data-class ceiling per provider and a usage ledger.
  - Harness: checkpointed runs, iteration/cost/daily/wall-clock budgets as hard stops,
    repeat detector, cancellation, startup recovery.
  - Tool registry and ToolExecutor with a deterministic, deny-by-default policy engine,
    taint escalation, emergency stop, and hash-bound, single-use, expiring approvals.
  - Append-only, hash-chained audit log (DB trigger + verification endpoint).
  - Chat over SSE with resume; assistant onboarding (name + model); activity page
    (cost, audit log, chain verification); notes tools.
  - Migration 0002; 150 backend tests, 13 web unit tests, browser E2E with a local LLM stub.
- Phase 3 memory (ADR-0013):
  - Memory items with versions, embeddings, suppression rules and per-owner switches
    (memory on/off, per-type); hard delete of item, versions and embeddings.
  - Hybrid retrieval in one SQL query: Turkish/English full-text with folded prefix
    matching, pgvector cosine, Reciprocal Rank Fusion, confidence and recency weights.
  - Local embeddings through the OpenAI-compatible endpoint (default Ollama `bge-m3`),
    data-class gated, best effort with background backfill.
  - Duplicate refusal and contradiction detection (trigram + cosine); approve with
    supersede.
  - Assistant tools `memory_search` and `memory_propose` (proposals always wait for the
    owner; tainted runs are flagged).
  - Context Engine: approved memories injected into the current chat turn within the
    route's data-class ceiling; ID-only context snapshots; `context.used` SSE event.
  - Memory page: pending suggestions with conflict review, search, add, edit, history,
    delete, export (JSON/Markdown), "don't remember" rules and switches.
  - Migration 0003 (pg_trgm, memory and context tables); synthetic golden set and
    `pytest -m eval` measurements.

### Fixed
- Tool output data class (`data_class_out`) now raises the run's data class (Phase 2 gap).
- Deleting a conversation now removes its content from the runs, tool calls and
  approvals that outlive it.
