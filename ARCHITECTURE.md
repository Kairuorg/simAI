# SimAI Architecture

Status: **Accepted (2026-12-14).** Implemented so far: Phase 1 (`core`, `auth`, `vault`,
`api`, web shell, dev Compose stack) and Phase 2 (`llm` gateway, `harness`, `tools`,
`policy` + approvals, `audit`, `chat`, `profile`, `notes`, `memory`, `context`,
`runtime` wiring; chat, memory, assistant and activity pages), Phase 3 (memory) and
Phase 4 (`jobs` queue, `worker` process with a leader-locked scheduler, Postgres-backed
SSE events, `proactive` events/rules/schedules, `goals`, `notify`, autonomy levels;
ADR-0014) and Phase 5 (`integrations`: OAuth framework + Google Calendar read-only;
`workflows`: daily briefing; ADR-0015). Everything else below is design, not yet
implemented.

Import layers enforced by import-linter (higher may import lower, never the reverse):
`api → runtime | companion → chat | proactive | workflows → harness → context → memory | notes | goals |
notify | integrations | feeds | mcp → tools → policy | llm → audit → auth | vault | profile | jobs |
stream → core`. `policy` may never import `profile` (personality settings never reach
authorization).
Memory and retrieval decisions: ADR-0013. Jobs, worker and proactive engine: ADR-0014.
Integrations and the daily briefing: ADR-0015. Phase 6 (Gmail, workflow engine, Web Push,
RSS with the outbound SSRF guard `core/netguard.py`, remote MCP): ADR-0016.

## 1. Product definition

SimAI is a self-hosted personal agent workspace. It learns about its user over time
through *approved* memory, tracks long-running goals, and can start work on its own
from schedules or external events. Every action passes through a deterministic
policy engine, is approved when risky, and is written to an audit log.

It is **not** a general chatbot, a RAG demo, or a Zapier clone.

## 2. Style: modular monolith

- One Python package, `simai`, with one subpackage per module. Module boundaries are
  enforced in CI with `import-linter` contracts rather than by splitting into many
  separately versioned packages (see [ADR-0001](docs/adr/0001-modular-monolith.md)).
- One backend Docker image, run in three roles:
  - `api` — FastAPI: auth, REST, SSE streaming
  - `worker` — agent runs, jobs, integration calls
  - `scheduler` — cron and trigger evaluation. Single active instance, enforced
    with a Postgres advisory-lock leader election. *As built (ADR-0014): the
    scheduler runs inside every worker process and only the lock holder ticks, so
    Compose has `api` and `worker`, no separate scheduler service.*
- `web` — a static Vite + React PWA, served by Caddy ([ADR-0002](docs/adr/0002-frontend-vite-spa.md))
- `postgres` — PostgreSQL with pgvector. This is the only stateful service in the MVP:
  no Redis ([ADR-0003](docs/adr/0003-postgres-job-queue.md), [ADR-0004](docs/adr/0004-no-redis-in-mvp.md))
- `caddy` — reverse proxy with automatic HTTPS ([ADR-0007](docs/adr/0007-caddy-reverse-proxy.md))

**Rule:** a module never reads or writes another module's tables. Modules talk only
through service interfaces or versioned events, so any of them can later be split
out into its own service.

## 3. Module map

| Subpackage | Logical modules | Responsibility |
|---|---|---|
| `core` | — | config, IDs (UUIDv7), clock, errors, versioned event schemas |
| `llm` | Model Gateway | provider adapters, capability registry, routing, fallback, usage and cost ledger |
| `harness` | Agent Harness | run state machine, budgets, checkpoints, verification |
| `context` | Context Engine | context assembly, ranking, token budgeting, data-class gate, snapshots |
| `memory` | Memory Engine | storage, hybrid retrieval, candidates, consolidation |
| `auth` | User Profile (partial) | owner account, setup code, sessions, CSRF (ADR-0011) |
| `vault` | Integration Manager (credentials) | AES-256-GCM encrypted secrets, key rotation |
| `tools` | Tool Registry | tool declarations, schema validation, `ToolExecutor` (the policy boundary) |
| `policy` | Permission and Approval Engines | rules, decisions, parameter-bound approvals, taint |
| `jobs` | Task queue and scheduler | durable Postgres queue, leases, cron schedules |
| `proactive` | Proactive Engine, Event Bus, Goal Manager | event intake, dedupe, deterministic rules, goals |
| `tasks` | Task Manager | task lifecycle, dependencies |
| `workflows` | Workflow Engine | deterministic workflow definitions and runs |
| `integrations` | Integration Manager, MCP Gateway | OAuth and credentials, Google, RSS, web fetch, MCP |
| `feeds` | Integration Manager (RSS) | RSS/Atom feeds, polling, `simai.feed.item` events (Phase 6.4) |
| `mcp` | MCP Gateway | remote MCP servers (Streamable HTTP), per-tool approval, rug-pull detection, dynamic tools (Phase 6.5) |
| `stream` | Event Bus (clients) | account-wide `client_events`, publish in the caller's transaction, replay window (Companion C1) |
| `companion` | Companion presence | `Presence` from database facts, snapshot, errors-seen marker (Companion C1) |
| `notify` | Notification Engine | in-app, web push, email, dedupe, quiet hours |
| `audit` | Audit and Observability | append-only audit log, OTel traces, structured logs |
| `evals` | Evaluation Engine | evaluation adapter interface, scenario runners |
| `api` | UI backend | HTTP layer; calls service interfaces only |

The User Profile Manager and Artifact Manager start as small services under
`core` and `api`.

## 4. Component interaction

```
[PWA] --HTTPS(cookie session)--> [Caddy] --> [api]
  api: writes commands, enqueues jobs (same transaction), streams via SSE (LISTEN/NOTIFY)
[scheduler] -> events table (dedupe) -> rules -> jobs table
[worker] leases jobs (SELECT ... FOR UPDATE SKIP LOCKED), then:
   proactive.rules -> harness.run
       -> context.build (memory.retrieve, goals, profile, conversation)
       -> llm.gateway.call (data-class gate, budget check, usage ledger)
       -> tools.executor.execute -> policy.evaluate -> [approval?] -> integration / mcp
       -> verify -> memory.propose -> notify -> audit
```

## 5. Repository layout (proposed)

```
backend/   pyproject.toml, uv.lock, src/simai/<modules>, migrations/, tests/{unit,integration,security,evals}
web/       Vite + React + TypeScript + Tailwind + shadcn/ui, i18n (tr default, en)
deploy/    compose.yaml, compose.dev.yaml, compose.prod.yaml, caddy/, scripts/{backup,restore}.sh
evals/     datasets/ (synthetic only)
examples/  docs/{architecture,adr,integrations,deployment,security,companion}  .github/
desktop/  (Companion C2, proposed) Tauri 2 app
mobile/   (Companion C4, proposed) Expo / React Native app
packages/ shared TypeScript, no dependencies, imported as source via aliases (ADR-0019):
          companion-state, companion-protocol (C1); more (api-client, design-tokens,
          character assets) when desktop/mobile need them
```

## 6. Key design documents

- [AGENT_HARNESS.md](AGENT_HARNESS.md) — run lifecycle, idempotency, recovery
- [PROACTIVE_ENGINE.md](PROACTIVE_ENGINE.md) — event lifecycle, rules, autonomy levels
- [MEMORY_DESIGN.md](MEMORY_DESIGN.md) — memory model, retrieval, deletion
- [docs/architecture/context-engine.md](docs/architecture/context-engine.md)
- [docs/architecture/data-model.md](docs/architecture/data-model.md)
- [docs/architecture/event-schemas.md](docs/architecture/event-schemas.md)
- [docs/architecture/security-model.md](docs/architecture/security-model.md)
- [THREAT_MODEL.md](THREAT_MODEL.md)
- [docs/companion/](docs/companion/README.md) — desktop and mobile companion (approved design)

## 7. Technology choices (proposed)

| Area | Choice | ADR |
|---|---|---|
| Backend | Python 3.13, FastAPI, Pydantic v2, SQLAlchemy 2 (async), Alembic, asyncpg | 0001, 0008 |
| Data | PostgreSQL 17/18 + pgvector; Postgres FTS (`turkish`/`english`) | 0003, 0010 |
| Jobs | Own Postgres queue (`SKIP LOCKED`, leases, `LISTEN/NOTIFY`) | 0003 |
| LLM | Own thin adapters (Anthropic, OpenAI-compatible) + YAML capability registry; no LiteLLM in process | 0005 |
| Frontend | Vite + React + TS, Tailwind, shadcn/ui, TanStack Router/Query, PWA | 0002 |
| Streaming | SSE | 0006 |
| Proxy | Caddy | 0007 |
| Tooling | uv, ruff, pyright, pytest, eslint, prettier, Playwright, gitleaks, osv-scanner, zizmor | 0008 |
| Agent orchestration | Custom. No LangChain, LangGraph or CrewAI. | — |

## 8. Things deliberately *not* in the MVP

Microservices · one package per module · Redis + Celery + Beat · a general workflow
DSL · a graph database · Kafka/NATS · multi-user and multi-tenant support · a
browser automation worker · native desktop/mobile apps (the Companion track, see §9).

## 9. Companion clients (approved design, ADR-0017/0018; implementation from C1)

One agent, many faces. The server runs every task and holds all state; web, desktop
and mobile clients only render it, start tasks, collect approvals and show
notifications. They never run a second agent or hold model/integration credentials.

```
  web (PWA)   macOS (Tauri)   iOS / Android (Expo)   [Windows/Linux later]
      \            |                  |
       \  REST commands + one SSE stream (foreground)   push when backgrounded
        \          |                  |                  (Web Push / APNs / FCM)
         +---------+------------------+
                   |
   api: /api/stream (versioned events, Last-Event-ID), /api/companion/snapshot,
        devices + pairing + rotating tokens, step-up challenges
                   |
   Presence (derived from harness/approvals/workflows/notify facts) -> agent.state_changed
```

- Companion State Machine: 17 states with a fixed priority, computed from real
  database facts ([state-machine.md](docs/companion/state-machine.md)).
- Devices authenticate with opaque, rotating tokens; risky approvals need a
  server-verified biometric step-up ([devices-and-sync.md](docs/companion/devices-and-sync.md)).
- Personality changes style only; policy and approvals stay in code.

