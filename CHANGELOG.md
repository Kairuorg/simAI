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
