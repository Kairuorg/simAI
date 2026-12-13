# Phase 0 Report — Architecture & Planning

Date: 2026-12-13 · Status: complete, awaiting owner approval for Phase 1.
No application code was written in this phase.

## 1. Development environment audit (verified by command output)

| Item | Finding | Action |
|---|---|---|
| Hardware | Apple M1 Pro, 10 cores, 16 GB RAM, ~489 GB free, macOS 26.5.1, arm64 | sufficient |
| Git | The home directory is itself a Git repository with a GitHub remote; `~/Desktop/simAI` was inside it | SimAI now has its own independent repo (`git init -b main`, no remote) |
| Python | 3.12.8 and 3.13.7 installed | use 3.13 in containers |
| uv | not installed | install in Phase 1 (owner approval) |
| Node | v20.20.0 — **EOL since 2026-04-30** | upgrade to Node 24 LTS, or run frontend tooling in containers |
| Docker | Engine 25.0.2 / Compose 2.24.3 (Docker Desktop, early 2024); VM 8 GB / 10 CPUs | update Docker Desktop before Phase 1 (known container-escape fixes since then, e.g. CVE-2025-9074) |
| Ports in use | Homebrew Postgres 15 on :5432; Ollama on :11434 | Compose must not bind host 5432; containers reach Ollama via `host.docker.internal:11434` in dev |
| Local models | bge-m3, nomic-embed-text, qwen3.5:4b, llama3.2:1b | free local embeddings and a small chat model for dev and tests |
| Security tooling | gitleaks and trivy not installed; pre-commit 4.3.0 present | run via pinned containers or pre-commit hooks |

## 2. External facts checked (December 2026)

- LiteLLM PyPI compromise, 2026-03-24 (1.82.7 and 1.82.8, credential stealer).
  A second incident (1.107.0, Oct 2026) was reported by a single source and is not
  verified. → ADR-0005.
- Trivy GitHub Action and v0.69.4 compromise, 2026-03-19/20 (GHSA-69fq-xp46-6x23). → ADR-0008.
- MCP specification: the latest stable revision is 2026-07-28 (stateless core;
  HTTP+SSE transport deprecated in favour of Streamable HTTP; Roots, Sampling and
  Logging deprecated).
- Google OAuth: apps in "Testing" status get refresh tokens that expire after 7 days.
  `gmail.readonly` is a restricted scope. Personal use is listed as an exception to
  verification. Whether a security assessment (CASA) applies when mail content goes
  to a third-party AI server is **not clearly documented**, so it is an open risk.
  `calendar.readonly` is a sensitive (not restricted) scope.
- Node.js 20 EOL 2026-04-30; Node 26 is Active LTS, 24 and 22 are Maintenance LTS.
- Next.js 16.x is Active LTS; there was a critical security release in August 2026.
- pgvector 0.8.7 (Oct 2026) supports PostgreSQL 18.
- Procrastinate is active but its docs say it is seeking additional maintainers.

Assumption: these facts come from web search results on 2026-12-13. Exact versions
will be re-checked when lockfiles are created in Phase 1.

## 3. Proposed stack changes vs. the initial suggestion

| Suggested | Proposed | ADR |
|---|---|---|
| Next.js | Vite + React SPA (static, served by Caddy) | 0002 |
| Celery + Celery Beat + Redis | Postgres queue + own scheduler; no Redis | 0003, 0004 |
| LiteLLM | own thin adapters + capability registry; LiteLLM Proxy optional, out of process | 0005 |
| Python 3.12 | Python 3.13 (3.14 tested in CI) | 0008 |
| Trivy | gitleaks + osv-scanner/pip-audit + zizmor; Trivy only if SHA-pinned | 0008 |
| `packages/*` per module | single `simai` package + import-linter | 0001 |

Kept as suggested: FastAPI, Pydantic, SQLAlchemy (async), Alembic, PostgreSQL +
pgvector + FTS, Tailwind, shadcn/ui, PWA, SSE, OpenTelemetry (exporters off by
default), Docker Compose, GitHub Actions, Pytest, Playwright.

**Unnecessary complexity to avoid in the MVP:** microservices, one package per
module, Celery/Redis, a general workflow DSL, a graph DB, a message broker,
multi-tenancy, a browser automation worker.

## 4. MVP scope

The 24-item MVP list is too large for a first release. It is split into two tiers:

**MVP-α (vertical slice):** onboarding + login · gateway (Anthropic + OpenAI-compatible,
the latter including Ollama) · persistent SSE chat · harness · tool registry ·
policy + approvals · memory (explicit + candidates + hybrid retrieval) · job queue +
scheduler · basic goals · basic proactive rules · in-app notifications · activity/audit
view · cost tracking · Docker Compose · **Google Calendar read-only** · **Daily
Briefing** · baseline security and eval tests.

**MVP-β:** Gmail read-only · quote follow-up workflow (drafts generated inside SimAI;
sending deferred because it needs write scopes) · Web Push · RSS · remote MCP.

## 5. First end-to-end scenario: Daily Briefing

1. A schedule (07:30 Europe/Istanbul) fires → `simai.schedule.fired` (dedupe: date + schedule ID).
2. A rule matches (autonomy ≥ Informative, budget OK) → an `agent_run` job is enqueued.
3. The harness exposes `calendar.list_events` (read_only → allow) and `tasks.list`.
4. The Context Engine adds preferences, active goals and retrieved memory. Calendar
   data enters the context as untrusted.
5. The model produces a structured briefing. A deterministic validator checks that
   every referenced meeting ID exists in the tool output.
6. The output is stored as an artifact and sent as an in-app notification (quiet
   hours respected). The audit log records the run, tool calls, policy decisions,
   tokens and cost.

Failure cases tested: provider down → fallback, or a "briefing failed" notice; token
expired → "reconnect" notice; worker killed → run resumes and only one notification
is sent.

## 6. License comparison (decision reserved for the owner; no LICENSE file created)

| | Apache-2.0 | MIT | AGPL-3.0 |
|---|---|---|---|
| Community and adoption | very good | best | moderate (some companies ban it) |
| Commercial use | free | free | free, but modifications served over a network must be shared |
| Closed SaaS by third parties | allowed | allowed | effectively prevented |
| Patent grant | explicit grant + retaliation | none | yes (GPLv3) |
| Contributions | DCO suffices | DCO | CLA needed if dual-licensing is planned |
| Enterprise use | easiest | easy | often needs legal review |
| Open-core strategy | easy, but competitors may host SimAI | same | protects the core; CLA required for commercial licensing |
| Dependency compatibility | compatible with MIT/BSD/Apache | same | Apache-2.0 dependencies are compatible with (A)GPLv3 |

Guidance: choose **Apache-2.0** if adoption and enterprise use come first, or
**AGPL-3.0 + CLA** if preventing closed hosted forks comes first. The decision is
needed before Phase 8.

## 7. Public repository security strategy

The repo stays private and local until the owner approves. There is a strict
`.gitignore`. gitleaks runs in pre-commit, in CI, and as a full-history scan before
publishing. Only synthetic data is allowed. Leaked secrets are **rotated first**,
then removed from history (see SECURITY.md). Recommended branch protection:
required CI checks, no force-push to `main`, optionally signed commits.

## 8. Mac → Linux VPS migration plan

- The same `deploy/compose.yaml`, plus `compose.dev.yaml` (hot reload, localhost
  ports) or `compose.prod.yaml` (Caddy, restart policies, resource limits).
- Multi-arch images (arm64 + amd64) built with buildx in CI.
- VPS: SSH key-only login, firewall allowing only 22/80/443, `.env` with mode 600,
  the master key in a separate file, age-encrypted `pg_dump` backups to an offsite
  target of the owner's choice, and a restore drill before go-live.
- The Mac's Ollama is not available in production; use API models or the optional
  `ollama` Compose profile on the VPS. Mac-only capabilities are shown as unavailable
  when the Mac is offline.

## 9. Infrastructure estimate (unmeasured; to be measured in Phases 1 and 9)

Postgres ~300–500 MB, api ~250 MB, worker ~300 MB, scheduler ~150 MB, Caddy ~30 MB
→ ~1–1.5 GB without Ollama; with Ollama + bge-m3 on CPU, roughly +2 GB more. 4 vCPU /
8 GB is comfortable; 80 GB disk is ample.

## 10. Cost estimates (unverified ranges)

- Development: MVP-α roughly 8–12 weeks for one developer with Claude Code; MVP-β another 4–6 weeks.
- Hosting: a 4 vCPU / 8 GB VPS typically costs ~10–50 USD/month depending on the
  provider (check current prices); a domain ~10–20 USD/year; offsite backup a few USD/month.
- LLM: a daily briefing is estimated at ~5–20k input and ~1k output tokens. Real
  figures will come from `usage_ledger` from Phase 2 on. Local models cost close to zero.
- Maintenance: a few hours per month for dependency updates, OAuth upkeep and security follow-up.

## 11. Technical risks

| Risk | Mitigation |
|---|---|
| Google 7-day test tokens; restricted Gmail scope and unclear CASA rules | Start with Calendar; document the own-OAuth-client model; evaluate IMAP + app password in Phase 6 (unverified) |
| Supply chain | minimal deps, hashed locks, SHA-pinned Actions, cooldown |
| Harness complexity | start with a single tool loop + budgets; planning step optional; state-machine tests |
| Weak local models (≤4B) for tool calling | capability flags; tools disabled or limited for weak models |
| Own job queue correctness | small, interface-wrapped, crash and lease tests; Procrastinate as fallback |
| Scope creep | MVP-α/β split; Phase 10+ strictly after the MVP |

## 12. Prerequisites for Phase 1 (owner actions)

1. Update Docker Desktop.
2. Install Node 24 LTS, or agree to containerised frontend tooling.
3. Approve installing `uv`.
4. Decide whether to add `Desktop/simAI/` to the home-directory repository's
   `.git/info/exclude`.
5. Confirm or reject the stack changes in §3 (the ADRs are "Proposed").
