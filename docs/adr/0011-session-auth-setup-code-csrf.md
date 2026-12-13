# ADR-0011: Server-side sessions, one-time setup code, layered CSRF defence

Status: Accepted (2026-12-14, implemented in Phase 1)

## Context
SimAI is single-user, self-hosted and may be exposed to the internet. The first-run
"create account" screen is a classic takeover point (setup hijacking), and a browser
SPA needs CSRF protection on cookie-authenticated requests.

## Decision
- **Setup code:** while no account exists, the API generates a one-time code
  (16 characters from an unambiguous alphabet, ~79 bits), stores only its SHA-256,
  and prints it once to the server log. It expires after 60 minutes, is single-use,
  and is replaced on every restart. Creating the account requires it.
- **Sessions:** opaque random tokens; only the SHA-256 is stored (`sessions.id`).
  Idle timeout 7 days, absolute 30 days, revocation on logout, rotation on login
  (presented sessions are revoked to prevent fixation). Cookie: `HttpOnly`, `SameSite=Lax`,
  `Secure` + `__Host-` prefix when served over HTTPS.
- **Passwords:** Argon2id (argon2-cffi defaults), minimum 12 characters; the work
  is the same whether or not the user exists (dummy-hash verification).
- **CSRF:** (1) every state-changing request must carry an `Origin` (or `Referer`)
  equal to `SIMAI_PUBLIC_URL`; (2) authenticated state-changing requests must send
  `X-CSRF-Token`, which is checked against a per-session digest (synchronizer token).
  The token is delivered in a non-HttpOnly cookie for the SPA to read.
- **Bind guard:** the server refuses a non-loopback bind outside prod unless it is
  explicitly acknowledged (`SIMAI_ALLOW_INSECURE_BIND`, used only inside dev
  containers whose ports are published on 127.0.0.1). Prod requires an https public URL.
  Authentication cannot be disabled.
- **Rate limit:** 10 login/setup attempts per IP per 15 minutes, in-process.

## Consequences
+ No default credentials; no window for a stranger to claim a fresh instance.
− The setup code appears in logs (by design, once). Log access equals setup access
  until setup completes.
− The in-process rate limiter and setup code require a single API process; moving
  to several processes needs Postgres-backed counters (tracked as technical debt).
− Non-browser clients must send an `Origin` header on state-changing requests.
