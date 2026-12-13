# SimAI

**Your AI. Your Memory. Your Control.**

> **Status: Phase 0 — architecture & planning.** There is no runnable code yet.
> Everything below describes the *intended* design. Nothing in this repository
> should be read as an implemented or supported feature until it appears under
> "Current features" with passing tests.

[Türkçe README](README.tr.md)

SimAI is a planned open-source, self-hosted, proactive personal AI agent platform.
It aims to let a single user run their own assistant on their own infrastructure,
with persistent memory they can inspect and edit, model-provider independence,
and a deterministic (non-LLM) policy and approval layer around every action.

SimAI is developed independently. It is not affiliated with, endorsed by, or a copy
of any AI company's product (including OpenAI, Anthropic, or Google).

## Current features

None yet. See [ROADMAP.md](ROADMAP.md).

## Planned capabilities (not implemented)

- Persistent chat with streaming responses
- Custom agent harness with budgets, checkpoints, crash recovery and human approval
- User-owned memory (view, search, edit, delete, export) with hybrid retrieval
- Proactive engine: schedules, external events, goals, quiet hours, rate limits
- Model gateway: Anthropic and OpenAI-compatible endpoints first (incl. Ollama)
- Read-only Google Calendar and Gmail integrations (MVP), MCP later
- Activity / audit log and cost tracking
- Docker Compose deployment for macOS (dev) and Linux VPS (prod)

## Architecture at a glance

```
[PWA (Vite + React)] --HTTPS--> [Caddy] --> [api: FastAPI] --SSE--> PWA
                                                |
 [scheduler] --events/jobs--> [PostgreSQL + pgvector] <--lease-- [worker]
                                                                    |
     proactive rules -> agent harness -> context -> model gateway -> provider
                                     \-> tool executor -> policy -> approval -> integration
```

See [ARCHITECTURE.md](ARCHITECTURE.md) and [docs/adr](docs/adr).

## Security & privacy approach

- Authorization is decided by a deterministic policy engine at the tool-execution
  boundary — never by the LLM. Deny by default.
- Risky actions (sending email, modifying calendars, deleting, sharing) require
  explicit, parameter-bound, single-use approvals.
- No mandatory telemetry. No central SimAI service.
- **Self-hosted does not mean all data stays local**: when you configure a cloud
  LLM provider, the context sent to that provider leaves your server. SimAI will
  let you restrict which data classes may go to which provider.

See [SECURITY.md](SECURITY.md), [THREAT_MODEL.md](THREAT_MODEL.md), [PRIVACY.md](PRIVACY.md).

## Quick start

Not available yet (planned for Phase 1).

## License

Not yet chosen. The license decision (Apache-2.0 / MIT / AGPL-3.0) is pending
owner approval; until a LICENSE file exists, no license is granted.
