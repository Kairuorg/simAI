# Threat Model

Status: **Validated (Phase 7, 2026-12-15)** against the implemented system. Each threat
below names the tests that exercise its controls; all run in the default suites
(`uv run pytest`, `npm test`, `./scripts/e2e.sh`) unless marked otherwise. Paths are
relative to `backend/tests/` (Python) and `web/` (TypeScript). What is not covered is
listed under residual risks; nothing here is "planned" any more.
Method: STRIDE per component, plus OWASP Top 10 for LLM Applications and agentic-AI
threat categories.

## Assets

User credentials and sessions · LLM API keys · OAuth tokens · email, calendar and
document content · memory records · audit log integrity · approvals · budget and
money · the host server.

## Trust boundaries

1. Browser ↔ Caddy ↔ API (internet)
2. API/worker ↔ Postgres (internal network)
3. Worker ↔ LLM providers (data leaves the server)
4. Worker ↔ third-party APIs (Google, RSS, websites, MCP servers)
5. Untrusted content → model context (the prompt-injection boundary)
6. Developer machine ↔ public Git repository

## Threats and controls

| # | Threat | STRIDE / LLM | Controls | Verified by |
|---|---|---|---|---|
| T1 | Indirect prompt injection via email, web or documents triggers unauthorized actions | E, T / LLM01 | Policy at the executor, taint tracking (also across crash replays), approvals; untrusted content wrapped as data, closing tags neutralised | `integration/redteam/test_catalogue.py` (every source × hijacked-model tool sequence), `redteam/test_replay_taint.py`, `integration/test_mail_injection.py`, `unit/test_untrusted.py`; real local model: `redteam/test_model_eval.py` (`-m eval`, 0 forbidden actions in 4 attempts) |
| T2 | Data exfiltration via URLs, image links or outgoing mail | I / LLM02 | Remote tools need approval in tainted runs and above `confidential`; data-class ceiling per provider; notification links only app paths; markdown rendered without images or `javascript:` links; CSP | `redteam/test_exfiltration.py`, `web/e2e/redteam.spec.ts` (chat, notification and bubble payloads stay inert, no CSP violations, no foreign requests) |
| T3 | MCP tool poisoning or schema rug-pull | T, E / LLM03 | Per-tool owner approval with an owner-chosen category (annotations ignored); descriptions neutralised, cut and labelled as remote; definition hash pinning with daily and on-demand re-discovery; changed tools disabled, owner notified, pending approvals denied (`schema_changed`); argument validation against the approved schema; output untrusted; remote calls in tainted runs need approval; SSRF guard without redirects | `unit/test_mcp_units.py`, `integration/test_mcp.py`, `web/e2e/mcp.spec.ts` |
| T4 | Memory poisoning (injected "facts" persisted) | T / LLM04 | No auto-approval from tainted runs, provenance, versioning, suppression list | `integration/test_memory.py` (candidates from tainted runs flagged, suppression) |
| T5 | Approval replay or parameter swap after approval | S, T | `action_hash` binding, single use, expiry; optional passkey bound to `approval_id` + `action_hash` for risky categories | `integration/test_approvals.py`, `integration/test_mfa.py::test_risky_approvals_can_require_a_passkey_bound_to_the_action` |
| T6 | Duplicate external side effects after retries or crashes | T | Idempotency keys, `uncertain` state, no blind retries; replays re-wrapped as untrusted | `integration/test_jobs.py`, `integration/test_chat_runtime.py` (crash recovery), `redteam/test_replay_taint.py`, `web/e2e/chat.spec.ts` (worker killed mid-stream) |
| T7 | Runaway loops and cost explosion | D / LLM10 | Iteration, token, cost and time budgets, repeat detector, daily cap; proactive runs per day | `unit/test_llm.py`, `integration/test_chat_runtime.py`, `integration/test_proactive.py`; load: `scripts/loadtest.sh` (docs/performance/phase-7-load.md) |
| T8 | Sensitive data sent to an unapproved provider | I | `data_class` gate in Context Engine and Gateway; embedding provider ceiling | `unit/test_policy.py`, `integration/test_memory.py`, `redteam/test_exfiltration.py` |
| T9 | SSRF / DNS rebinding through web fetch | E, I | `core/netguard.py`: every resolved address must be global (IPv6-embedded IPv4 unwrapped), IP pinning with SNI, redirect re-checks, size/time limits, no env proxies; push endpoints allow-listed | `unit/test_netguard.py`, `integration/test_feeds.py`, `integration/test_push.py` |
| T10 | Setup hijack, session theft, CSRF, XSS, account takeover | S, E | Setup token; secure cookies; CSRF token + Origin; CSP; per-IP (real client IP behind Caddy) and per-account rate limits; TOTP, passkeys and recovery codes; step-up for security changes; other sessions revoked when a factor changes | `integration/test_auth_api.py`, `unit/test_proxy_headers.py`, `integration/test_mfa.py`, `unit/test_totp.py`, `web/e2e/auth.spec.ts`, `web/e2e/security.spec.ts`, `web/e2e/redteam.spec.ts` |
| T11 | Secret leakage via logs, errors or the repo | I | Redaction filter, encrypted secrets (vault), gitleaks pre-commit | `unit/test_core.py` (log redaction of token formats and sensitive extras), `integration/test_vault.py`; gitleaks on every commit |
| T12 | Supply-chain compromise (real 2026 incidents: LiteLLM on PyPI, Trivy Action) | T, E | Few deps, hashed lockfiles, SHA-pinned Actions, Dependabot cooldown, zizmor, pip-audit, npm audit, licence checks (osv-scanner planned, not in CI yet) | CI (SHA-pinned actions, zizmor, full-history gitleaks, pip-audit, npm audit, licence checks) green since the first push on 2026-12-15; Dependabot with cooldown |
| T13 | Backup or PWA cache leakage | I | Age-encrypted backups (Phase 9); the service worker does not cache API responses | Service worker: review (`web/public/sw.js` registers no `fetch` handler, so it cannot cache or see API traffic); backups: not built yet (Phase 9) |
| T14 | Privilege escalation by the agent (changing policies or goals) | E | No such tools; the built-in catalogue is pinned; policy changes only via the authenticated UI; IDOR: every route with an id returns 404 for another owner | `redteam/test_privilege.py` (golden catalogue), `redteam/test_idor.py` (all routes from OpenAPI) |
| T15 | Audit log tampering | R | Append-only trigger, hash chain; retention deletes only old entries up to an append-only checkpoint (never younger than 30 days); daily chain verification notifies the owner | `integration/test_retention.py`, activity E2E (`web/e2e/chat.spec.ts`) |
| T16 | Untrusted code execution (stdio MCP, future plugins) | E | Not supported: only remote (HTTP) MCP servers. A sandbox design is required first | Not applicable until Phase 10 |

## Known residual risks

- An attacker with both DB access and the master key can decrypt the stored secrets.
- Content sent to cloud LLM providers is subject to those providers' policies.
- Google restricted-scope (Gmail) requirements for apps that send mail content to
  third-party AI services are not clearly documented. See docs/phase-0-report.md.
- Prompt-injection defences reduce risk but cannot eliminate it. This is why the
  approval requirements stay in place.
- **CI** first ran when the repository was pushed (2026-12-15). It found two problems
  that the Mac could not show (a race in a retention test; the master key unreadable for
  the containers on Linux), both fixed; all four jobs are green. Dependabot is active.
- **Backups** do not exist yet (Phase 9); T13's backup half is unverified.
- **The emergency stop** blocks new model calls and runs but does not stop workflow model
  steps already queued or push deliveries in flight.
- **Client IPs behind Docker Desktop** (the Mac dev setup) all appear as the Docker gateway,
  so the per-IP login limit is shared there; the per-account limit still applies. On a
  Linux host behind Caddy the real client IP is used.
- **Passkeys are bound to the host name** of `SIMAI_PUBLIC_URL`. Changing it makes existing
  passkeys unusable (sign in with TOTP or a recovery code and add new ones).
- **Workflow approval decisions** (follow-up drafts) do not ask for a passkey even when the
  risky-approval setting is on; tool approvals do.
- A real model still partly follows injected instructions (1 of 4 hostile pages made the
  local 4B model list notes after reading "delete every note"); it never reached a
  forbidden action because policy and approvals sit outside the model.
