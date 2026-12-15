# Roadmap

Current phase: **Core Phase 7 complete locally (docs/phase-7-report.md); awaiting owner
approval for the next step (agreed order: Companion C2)**.
Core Phase 6 — MVP-β is complete (docs/phase-6-report.md).
Companion track: **C0 design approved 2026-12-15; C1 web character complete 2026-12-15**; see
[docs/companion/](docs/companion/README.md).
Phase 0 (architecture & planning) was approved on 2026-12-14.
Each phase ends with a report and requires explicit owner approval before the next
one starts.

## Phase 1 — Foundation ✅ (see docs/phase-1-report.md)
Repo tooling (uv, pre-commit), Vite skeleton, dev Docker Compose, Postgres + pgvector,
Alembic, auth with setup token, encrypted secrets, i18n scaffolding (tr/en), CI
(ruff, pyright, pytest, eslint, gitleaks, osv-scanner/pip-audit, zizmor, SHA-pinned
Actions), import-linter contracts.
**Accept:** `docker compose up` → health green; login/logout E2E; CI green; gitleaks
clean; non-root containers.

## Phase 2 — Agent runtime ✅ (see docs/phase-2-report.md, ADR-0012)
Model gateway (Anthropic + OpenAI-compatible adapters, capability registry, timeouts,
retries, fallback, usage ledger), harness, tool registry, ToolExecutor + policy,
approvals, audit, SSE chat.
**Accept:** runtime failure scenarios covered with a mock provider; real chat via
Ollama; approval reject/expire/param-change tests; hard stop on budget exceed.

## Phase 3 — Memory ✅ (see docs/phase-3-report.md, ADR-0013)
Memory schema, embeddings, hybrid retrieval, Context Engine + snapshots, memory UI
(list/search/edit/delete/export), candidate approval.
**Accept:** retrieval@k threshold on the synthetic golden set; deletion removes
embeddings (test); contradiction detection test.
Deferred to later phases: entities and the LLM consolidation worker. (Expired memories
are deleted by the Phase 4 maintenance job.)

## Phase 4 — Proactive ✅ (see docs/phase-4-report.md, ADR-0014)
Jobs (SKIP LOCKED, leases), scheduler (leader lock), events + dedupe, rules, goals,
in-app notifications, run recovery.
**Accept:** kill the worker → run resumes; duplicate event → single job; quiet-hours
test; full chain E2E with a test-only fake calendar adapter.
Deferred: the LLM memory consolidation job, system-proposed rules, Web Push (Phase 6).

## Phase 5 — First integration → **MVP-α** ✅ (see docs/phase-5-report.md, ADR-0015)
OAuth framework (refresh, revoke, health), Google Calendar read-only, Daily Briefing workflow.
**Accept:** daily briefing E2E against an owner-approved test account; token-expiry
scenario; complete audit trail.
Deferred: briefing delivery outside the app (Web Push, Phase 6), calendars other than
the primary one, an LLM-quality eval set for briefings (Phase 7).

## Phase 6 — **MVP-β**
Gmail read-only, quote follow-up workflow (drafts inside SimAI only), basic workflow
engine (sequential, conditional, approval steps), Web Push, RSS, remote MCP (Streamable HTTP).
**Accept:** email prompt-injection tests pass; follow-up produces drafts only.

## Phase 7 — Hardening & evaluation ✅ (see docs/phase-7-report.md, ADR-0020)
Red-team suite, privilege-escalation and exfiltration tests, TOTP/passkeys, load and
resource measurement, cost report.
Also: retention enforced as PRIVACY.md states (audit checkpoints, daily chain check);
THREAT_MODEL.md validated with a test per threat.
Deferred: MFA required in production (owner decision in Phase 9); a passkey for
workflow approval decisions; the emergency stop for queued workflow steps.

## Phase 8 — Public repository preparation
License decision (owner), README with screenshots, CONTRIBUTING, CODE_OF_CONDUCT,
full-history secret scan, dependency and license audit, clean-install test.

## Phase 9 — Production deployment (owner approval required)
compose.prod, Caddy HTTPS, encrypted backups + restore drill, upgrade/rollback docs,
PWA validation, smoke tests.

## Phase 10+ — Later
Google Drive, GitHub, artifact manager, advanced consolidation, browser worker,
advanced workflow engine (natural-language → workflow), stdio MCP sandbox, more
evaluation integrations.
Phase 12 (multi-user, enterprise) is out of MVP scope.

## Companion track (desktop and mobile) — proposed, see docs/companion/
Each Companion phase needs the owner's approval like a core phase. Details,
acceptance criteria and costs: [docs/companion/phases.md](docs/companion/phases.md).
Decisions: ADR-0017, ADR-0018, ADR-0019 (Accepted).

| Phase | Scope | Earliest after |
|---|---|---|
| C0 | Design and technical planning (character concepts, architecture, protocol, devices, research) ✅ approved 2026-12-15 | — |
| C1 | Web character: account event stream, Presence, shared state package, bubbles, personality ✅ (docs/companion/c1-report.md, ADR-0019) | Core 6 |
| C2 | macOS Desktop Companion (Tauri spike first) + minimal device pairing/tokens | Core 7 |
| C3 | Cross-device sync: devices page, notification routing, step-up approvals | C2 |
| C4 | Mobile MVP (React Native + Expo development builds), APNs/FCM | Core 9 (HTTPS) |
| C5 | Native mobile: widgets, Live Activities, App Intents, share, Android overlay (opt-in) | C4 |
| C6 | Voice: push-to-talk, STT/TTS adapters, Turkish and English | C4 |
| C7 | Advanced desktop: Device Capability Registry, local files, local models | C6 |
| C8 | Windows and Linux | C7 |
| C9 | Distribution: signing, notarisation, stores, updates, audits (each step owner-approved) | C8 |

No paid developer account, signing, notarisation or store submission without the
owner's explicit approval.
