# SimAI

**Your AI. Your Memory. Your Control.**

> **Status: Phase 6 — MVP-β (pre-alpha).** Only the features listed under
> "Current features" exist. Everything else describes the *intended* design.

[Türkçe README](README.tr.md)

SimAI is a planned open-source, self-hosted, proactive personal AI agent platform.
It aims to let a single user run their own assistant on their own infrastructure,
with persistent memory they can inspect and edit, model-provider independence,
and a deterministic (non-LLM) policy and approval layer around every action.

SimAI is developed independently. It is not affiliated with, endorsed by, or a copy
of any AI company's product (including OpenAI, Anthropic, or Google).

## Current features

Tested on Apple Silicon macOS with Docker Desktop:

- First-run setup protected by a one-time setup code; a single owner account
- Login/logout with server-side sessions, CSRF protection and rate limiting
- An encrypted credential vault (backend only; holds OAuth tokens)
- A web app (Turkish/English, light/dark) with chat, assistant settings and an activity page
- Chat with streaming replies (SSE) through Anthropic Claude or a local
  OpenAI-compatible server such as Ollama; onboarding to name the assistant and pick a model
- A model gateway with retries, model fallback, a per-provider data-class limit and a cost ledger
- Hard budget stops: steps per run, cost per run, cost per day
- Tools behind a deterministic policy engine: allowed, denied, or paused for your
  approval (approvals are bound to the exact action, single-use and expire)
- A small notes tool set (create, list, delete — delete needs approval)
- Memory you own: the assistant suggests, you approve; search (keyword + local
  semantic embeddings), edit with history, delete (including vectors), export as
  JSON/Markdown, "don't remember" rules, conflict review; approved memories are used
  in chat within each model's data-class limit
- Automations: daily or weekday schedules that run the assistant (or just remind you),
  with autonomy levels, cooldowns, daily limits and budgets; results arrive as in-app
  notifications, respecting quiet hours
- Goals with due dates and reminders
- Google Calendar, read-only, with your own OAuth client: connect, health check,
  reconnect when access expires, disconnect (revokes at Google)
- A daily briefing automation: today's calendar and upcoming goals, a short summary
  checked against the real data (no invented meetings or times), on the Today page and
  as a notification
- Gmail, read-only (same Google connection, permission chosen per capability) and a
  quote follow-up workflow: unanswered sent quotes → your review → drafts checked
  against the original (no new prices, dates, links or addresses) that stay in SimAI;
  you send them yourself
- A small workflow engine (coded steps with conditions and approval steps)
- Web Push notifications per browser (title and link only; quiet hours respected)
- RSS/Atom feeds with title alerts, behind an outbound SSRF guard
- Remote MCP tools over Streamable HTTP: each tool reviewed and turned on by you,
  disabled again if the server changes it
- Third-party content (mail, feeds, MCP output) is handled as data: runs that read it
  ask for approval before sensitive or remote actions
- Crash-safe background runs: a separate worker process; a run interrupted by a crash
  resumes without repeating tool calls
- An append-only, hash-chained audit log of every model and tool call, with verification
- A Docker Compose development stack, CI configuration, and security checks

Integrations: Google Calendar and Gmail (read-only), RSS feeds, remote MCP servers; see
[docs/integrations/](docs/integrations/) and [ROADMAP.md](ROADMAP.md).

## Planned capabilities (not implemented)

- Incoming webhooks; MCP OAuth and sandboxed stdio MCP servers
- Desktop and mobile companion apps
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

## Quick start (local development only)

See [DEPLOYMENT.md](DEPLOYMENT.md):

```bash
./scripts/dev-init.sh
docker compose --env-file .env -f deploy/compose.yaml -f deploy/compose.dev.yaml up -d --build --wait
```

Then open http://localhost:8080 and enter the setup code printed in the `api` logs.

## License

Not yet chosen. The license decision (Apache-2.0 / MIT / AGPL-3.0) is pending
owner approval; until a LICENSE file exists, no license is granted.
