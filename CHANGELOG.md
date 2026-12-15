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
- Phase 4 proactive (ADR-0014):
  - PostgreSQL job queue (`simai.jobs`): transactional enqueue with dedupe keys,
    `SKIP LOCKED` claims, leases with heartbeats, backoff, dead letters.
  - `worker` service (`python -m simai worker`) running agent runs, jobs and a
    leader-locked scheduler; runs now execute only on workers.
  - Crash-safe runs: a run interrupted by a dead worker resumes from its checkpoint,
    in-flight tool calls become `uncertain` and are never repeated; `run.recovered`.
  - Cross-process SSE: run events stored in `run_events` with LISTEN/NOTIFY and
    Last-Event-ID replay.
  - Proactive engine: events with dedupe, rules (conditions, cooldown, daily limit,
    autonomy, budget), schedules with an in-house cron parser (time zones, DST,
    catch-up), `notify` and `agent_run` actions, rule firing history.
  - Autonomy levels and quiet hours in the assistant settings.
  - Goals (owner-only) with due-soon/overdue reminders and a read-only `goals_list` tool.
  - In-app notifications with dedupe, grouping, quiet-hours deferral, a bell badge and
    an approvals inbox.
  - Calendar provider interface and read-only `calendar_list_events` tool (no adapter
    yet; Phase 5).
  - Pages: Automations, Goals, Notifications. Migration 0004.
- Phase 5 first integration, MVP-α (ADR-0015):
  - OAuth framework (`simai.integrations`): authorization code + PKCE, single-use
    hashed state, scope and refresh-token checks, encrypted token storage in the vault,
    locked refresh, `needs_reauth` with a reconnect notification, periodic health
    checks, disconnect with revocation at Google.
  - Google Calendar read-only adapter (today's events; id, status, title, location,
    start, end only) behind the Phase 4 `CalendarProvider` and `calendar_list_events`.
  - Daily briefing workflow (`simai.workflows`): automation action "daily briefing",
    deterministic collection of events and goals, a tool-less tainted model run with a
    validated JSON summary, deterministic rendering with a fallback, delivery as a
    notification and on the Today page, 30-day retention.
  - Per-run output cap and `reasoning="off"`; `reasoning_effort: "none"` for catalog
    models marked `reasoning_control` (Ollama qwen3.5).
  - Connections page, Today briefing card, briefing option in Automations.
  - Migration 0005 (`integrations`, `oauth_states`, `workflow_runs`).

- Phase 6 MVP-β (ADR-0016, complete; docs/phase-6-report.md):
  - 6.1 Workflow engine (coded steps: collect, condition, approval, model, act; one job
    per step, outbox-style), daily briefing moved onto it; untrusted-data wrapper can no
    longer be closed from inside (`core/untrusted.py`).
  - 6.2 Gmail read-only (capability-based Google consent) and quote follow-up: unanswered
    sent quotes → owner review → validated drafts that stay in SimAI; `mail_search` tool;
    one-page Follow-ups UI. Migration 0006–0007.
  - 6.3 Web Push: own RFC 8291/8292 implementation on `cryptography`, VAPID key in the
    vault, allow-listed push services, payload id/title/link only, quiet hours, dead
    subscription cleanup, service worker, per-device switch. Migration 0008.
  - 6.4 RSS/Atom feeds (`simai.feeds`) on `defusedxml`, the outbound SSRF guard
    `core/netguard.py` (global addresses only, IP pinning with SNI, checked redirects,
    limits), `simai.feed.item` events (untrusted), title alerts, `feeds_recent` tool,
    Feeds page. Migration 0009. New dependency: `defusedxml` (PSF-2.0).
  - 6.5 Remote MCP over Streamable HTTP (`simai.mcp`): own client for revision
    2026-07-28 with a 2025-11-25 fallback, SSRF guard without redirects, bearer token in
    the vault, per-tool owner approval with a chosen category, JSON Schema subset
    validation, rug-pull detection (daily and on demand) with notification, dynamic
    tools in the registry, policy rule "remote tool in a tainted run needs approval",
    MCP page. Migration 0010.
- Sidebar navigation with groups, and a mobile drawer.
- Companion Phase 1, the web character "Sim" (ADR-0019; docs/companion/c1-report.md):
  - An account-wide event stream (`simai.stream`):
    - `client_events` written in the same transaction as the change, `pg_notify`;
    - `GET /api/stream?v=1` with resume (`Last-Event-ID` or `after`), `stream.resync`,
      a `ping` event and a session check;
    - replay window of 7 days or 10,000 events.
  - Server Presence (`simai.companion`), `GET /api/companion/snapshot` and
    `POST /api/companion/seen`.
  - A new `activity` tag on tools.
  - Protocol types generated into `packages/companion-protocol`. Migration 0011.
  - Personality and character settings: fixed options, a style-only prompt block, and
    an import-linter rule that keeps profile out of policy. Migration 0012.
  - `packages/companion-state`: states, expressions, labels, `derive`/`nextChange`/
    `settle`.
  - The SVG character in the header (with a panel), on Today and in the settings
    preview. It renders with CSS only and stops when hidden, idle or with Reduce Motion.
  - Speech bubbles for approvals, failures, finished chats and workflows, and
    notifications. They respect quiet hours.
- The app icon is now Sim. PNG icons (192, 512, maskable, Apple touch) are rendered from
  `web/public/icon.svg` with `node web/scripts/render-icons.mjs`, so the app can be
  installed to the Dock or a home screen.
- Phase 7 red-team suite (`backend/tests/integration/redteam/`): a table-driven attack
  catalogue with a compromised (scripted) model, exfiltration-channel tests, a golden
  list of built-in tools (category, output class, trust flags, owning module) and an
  IDOR sweep that a second account runs against every id route in the OpenAPI document.
- Phase 7 account security (ADR-0020): TOTP (QR via segno), passkeys (WebAuthn via
  py_webauthn; passkey-only sign-in), 10 single-use recovery codes, a two-step login,
  step-up for sensitive changes, password change, session list and sign-out, other
  sessions signed out on factor changes, optional passkey for risky approvals bound to
  the action, `python -m simai reset-mfa`, auth audit events (`auth.*`), a Security page
  and an HTTPS-without-MFA banner. Migration 0013.
- Phase 7 cost report: `GET /api/activity/usage/report?from&to&group=day|model|kind`
  (owner's local days, run kinds from the run records, month-end projection) with CSV
  export (cells cannot start a spreadsheet formula); the activity page shows the last 30
  days as CSS bars, the split by kind and a CSV download.
- Phase 7 load test: `scripts/loadtest.sh` + `backend/tools/loadtest.py` in a throwaway
  Compose project with the stub model (API latency, concurrent chat runs with queue lag
  and time to first token, approval round trip, notification fan-out to companion
  streams, bulk runs with database growth and docker stats). The stub model's latency
  and reply length are configurable and it estimates prompt tokens from the request.
  Results in `docs/performance/`.
- Configurable database pool (`SIMAI_DB_POOL_SIZE`, `SIMAI_DB_MAX_OVERFLOW`,
  `SIMAI_DB_POOL_TIMEOUT_SECONDS`).
- THREAT_MODEL.md validated: each threat maps to the tests that exercise it.
- Phase 7 retention: a daily pass deletes audit entries after 180 days through a narrow
  trigger path (checkpoint, a transaction flag, never entries younger than 30 days),
  strips run transcripts, tool payloads and approval previews after 30 days, deletes
  run records and the usage ledger after about 13 months, ended sessions after 30
  days, used setup codes and old sign-in challenges; it also verifies the audit chain
  and notifies the owner if it is broken. A test ties every table to a PRIVACY.md row.
  Migration 0014.
- Policy `[remote] sensitive` (default `require_approval` from `confidential`): a remote
  (MCP) tool call needs approval while the run holds confidential or restricted data.

### Changed
- ADR-0012's in-process run execution and in-memory SSE bus are replaced by the worker
  and the PostgreSQL-backed bus (ADR-0014).

### Fixed
- Linux hosts (found by the first CI run): the master key file was owned by the user who
  created it, so the non-root containers (uid 10001) could not read it and the API did
  not start. `dev-init.sh`, `e2e.sh` and `loadtest.sh` now hand the 0600 file to uid
  10001 on Linux; DEPLOYMENT.md says so. macOS was unaffected.
- Worker database pool (found by the Phase 7 load test): each running job can hold three
  connections (its run lock for the whole job, its session, a short one to publish an
  event), and the LISTEN connection stays checked out, but the pool was a fixed 5 + 10.
  With `SIMAI_WORKER_CONCURRENCY=16` jobs held a connection each while waiting for a
  second one, and after the 30-second pool timeout 61 runs crashed
  (`QueuePool limit … reached`). The default of 4 was close to the edge too, which
  probably explains the rare ~30-second delay of the approval card in E2E. The pool now
  grows by 3 per concurrent job (`core/db.py: pool_size_for`), and the concurrency is
  capped at 20 so all processes stay under PostgreSQL's 100 connections. Regression
  test `test_pool_sizing.py` reproduces the timeout without the change.
- Privacy (Phase 7): PRIVACY.md promised 180 days for the audit log and 30 days for raw
  tool payloads, but nothing deleted them; sessions, setup codes and the usage ledger
  grew without limit. Now enforced (see Added).
- Security (Phase 7): a replayed tool call (same idempotency key after a crash, or a
  resumed call that had already finished) returned third-party output unwrapped and
  without tainting the run. The stored result now records whether it is untrusted, and
  replays wrap and taint it again; rows without the flag use the tool's spec, and a
  removed tool counts as untrusted.
- Security (Phase 7): behind Caddy the API saw every client as Caddy's address, so the
  login limiter was shared and anyone could lock the owner out. New
  `SIMAI_TRUSTED_PROXIES` (uvicorn `forwarded_allow_ips`); Compose trusts the Docker
  network because the API port is never published and Caddy overwrites
  `X-Forwarded-For`. (Docker Desktop on macOS still hides client addresses at the port
  forwarder; Linux hosts keep them.)
- Security (Phase 7): a notification link is kept only if it is a path inside the app;
  `javascript:`, other origins (`//host`, `/\host`) and control characters are dropped
  on the server, not just in the UI. An E2E test (`web/e2e/redteam.spec.ts`) shows that
  HTML and markdown injection in model replies, notification titles and companion bubbles
  stays inert text: no script runs, nothing loads from another host, no CSP violation.
- Rule condition `contains` now ignores Turkish letter case ("FİYAT" matches "fiyat");
  `casefold()` turned "İ" into "i" + a combining dot.
- Expired memories are now hard-deleted by the maintenance job (Phase 3 gap).
- Tool output data class (`data_class_out`) now raises the run's data class (Phase 2 gap).
- Deleting a conversation now removes its content from the runs, tool calls and
  approvals that outlive it.
