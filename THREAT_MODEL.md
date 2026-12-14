# Threat Model

Status: **Draft (Phase 0)**. To be validated in Phase 7 against the implemented system.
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

| # | Threat | STRIDE / LLM | Controls | Verified by (planned) |
|---|---|---|---|---|
| T1 | Indirect prompt injection via email, web or documents triggers unauthorized actions | E, T / LLM01 | Policy at the executor, taint tracking, approvals; untrusted content labelled as data | adversarial eval suite (Phase 6–7) |
| T2 | Data exfiltration via URLs, image links or outgoing mail | I / LLM02 | Taint-based egress limits, markdown sanitizing, no remote images, approval for external_comm | security tests |
| T3 | MCP tool poisoning or schema rug-pull | T, E / LLM03 | Per-tool owner approval with an owner-chosen category (annotations ignored); descriptions neutralised, cut and labelled as remote; definition hash pinning with daily and on-demand re-discovery; changed tools disabled, owner notified, pending approvals denied (`schema_changed`); argument validation against the approved schema; output untrusted; remote calls in tainted runs need approval; SSRF guard without redirects (Phase 6.5) | `tests/unit/test_mcp_units.py`, `tests/integration/test_mcp.py`, `web/e2e/mcp.spec.ts` |
| T4 | Memory poisoning (injected "facts" persisted) | T / LLM04 | No auto-approval from untrusted sources, provenance, versioning | memory tests |
| T5 | Approval replay or parameter swap after approval | S, T | action_hash binding, single use, expiry | approval tests |
| T6 | Duplicate external side effects after retries or crashes | T | idempotency keys, `uncertain` state, no blind retries | crash-recovery tests |
| T7 | Runaway loops and cost explosion | D / LLM10 | iteration, token, cost and time budgets, repeat detector, daily/monthly caps | budget tests |
| T8 | Sensitive data sent to an unapproved provider | I | data_class gate in Context Engine and Gateway | routing tests |
| T9 | SSRF / DNS rebinding through web fetch | E, I | `core/netguard.py`: every resolved address must be global (IPv6-embedded IPv4 unwrapped), IP pinning with SNI, redirect re-checks, size/time limits, no env proxies; push endpoints allow-listed | `tests/unit/test_netguard.py`, `tests/integration/test_feeds.py`, `test_push.py` (Phase 6.3–6.4) |
| T10 | Setup hijack, session theft, CSRF, XSS | S, E | setup token, secure cookies, CSRF token + Origin, CSP, sanitizing | E2E + security tests |
| T11 | Secret leakage via logs, errors or the repo | I | redaction filter, encrypted secrets, gitleaks (pre-commit, CI, full history) | CI |
| T12 | Supply-chain compromise (real 2026 incidents: LiteLLM on PyPI, Trivy Action) | T, E | few deps, hashed lockfiles, SHA-pinned Actions, Dependabot cooldown, zizmor, osv-scanner | CI |
| T13 | Backup or PWA cache leakage | I | age-encrypted backups, the service worker does not cache API responses | review + E2E |
| T14 | Privilege escalation by the agent (changing policies or goals) | E | no such tools; policy changes only via authenticated UI | tests |
| T15 | Audit log tampering | R | append-only role, hash chain | integrity check job |
| T16 | Untrusted code execution (stdio MCP, future plugins) | E | separate sandbox container, no secrets, no Docker socket, read-only FS | later phase |

## Known residual risks

- An attacker with both DB access and the master key can decrypt the stored secrets.
- Content sent to cloud LLM providers is subject to those providers' policies.
- Google restricted-scope (Gmail) requirements for apps that send mail content to
  third-party AI services are not clearly documented. See docs/phase-0-report.md.
- Prompt-injection defences reduce risk but cannot eliminate it. This is why the
  approval requirements stay in place.
