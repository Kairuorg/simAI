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
