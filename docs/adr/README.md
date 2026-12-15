# Architecture Decision Records

Format: Context → Decision → Consequences → Alternatives considered.
Status values: Proposed, Accepted, Superseded. All Phase 0 ADRs were **accepted** by the owner on 2026-12-14.
 

| # | Title | Status |
|---|---|---|
| 0001 | Modular monolith, single Python package | Accepted |
| 0002 | Vite + React SPA instead of Next.js | Accepted |
| 0003 | PostgreSQL-backed job queue instead of Celery | Accepted |
| 0004 | No Redis in the MVP | Accepted |
| 0005 | Own model gateway; no LiteLLM in process | Accepted |
| 0006 | SSE for streaming | Accepted |
| 0007 | Caddy as reverse proxy | Accepted |
| 0008 | Python 3.13 + uv; CI supply-chain hygiene | Accepted |
| 0009 | Policy at the tool-execution boundary + taint tracking | Accepted |
| 0010 | Hybrid memory retrieval in Postgres; local default embeddings | Accepted |
| 0011 | Server-side sessions, one-time setup code, layered CSRF defence | Accepted |
| 0012 | Agent runtime shape for Phase 2 (in-process runs, in-memory SSE bus, TOML catalog/policy) | Accepted; run execution and SSE bus superseded by 0014 |
| 0013 | Memory, retrieval and context for Phase 3 (folded FTS, exact vector scan, context injection) | Accepted |
| 0014 | Jobs, worker, scheduler and the proactive engine for Phase 4 (leases, crash resume, Postgres SSE, rules, autonomy) | Accepted |
| 0015 | OAuth integrations, Google Calendar read-only and the daily briefing for Phase 5 (PKCE, vault tokens, validated summary, reasoning control) | Accepted |
| 0016 | MVP-β (Phase 6): workflow engine, Gmail read-only, quote follow-up, Web Push, RSS, remote MCP; untrusted-data boundary fix | Accepted |
| 0017 | Companion architecture: one server agent, state machine, account-wide event stream, device registry and native auth, step-up | Accepted |
| 0018 | Companion client technology: Tauri 2 (Electron fallback), Expo, SVG character, local voice, direct push | Accepted |
| 0019 | Companion C1: account stream (`simai.stream`), Presence as facts, shared TS packages without workspaces, generated protocol types, style-only personality | Accepted |
| 0020 | Second factors (TOTP, passkeys, recovery codes), step-up, passkey-bound risky approvals, `reset-mfa` | Accepted |
