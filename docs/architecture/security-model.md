# Security and Permission Model

Status: **Proposed (Phase 0)**.

## Policy engine (LLM-independent)

Every tool declares metadata in code:

| Field | Values |
|---|---|
| `category` | `read_only`, `reversible_write`, `external_comm`, `sensitive_read`, `financial`, `destructive`, `privileged` |
| `idempotent` | bool |
| `reversible` | bool |
| `data_class_out` | the highest data class the tool can return |
| `verify_outcome` | optional read probe used for crash recovery |

`policy.evaluate(actor, run_context, tool, params) -> allow | require_approval | deny`
runs **only** inside `ToolExecutor`, at the execution boundary. It is deny by
default. Default rules ship as YAML, and the user can override them in the DB
through authenticated UI actions. The agent has no tool that can read-modify-write
policies.

### Defaults

| Action | Decision |
|---|---|
| Read authorized email/calendar | allow |
| Create a draft inside SimAI | allow |
| Send email | require_approval |
| Create or modify a calendar event | require_approval |
| Delete a file or record | require_approval |
| Share a document | require_approval |
| Other external writes | require_approval |
| Arbitrary shell / terminal | deny (no such tool) |
| Financial operations | deny |
| Policy changes | not available to the agent |

## Taint tracking

A run becomes **tainted** as soon as untrusted content (email body, web page, MCP
output, document text) enters its context. In a tainted run:

- every `external_comm` and `sensitive_read` call requires approval, at any autonomy level;
- outbound URLs whose host comes from untrusted content are blocked unless the user allowlists the host;
- memory writes derived from the run are forced to `pending`;
- remote (MCP) tools need approval (`[remote] tainted`).

Independently of taint, a remote tool needs approval while the run holds
`confidential` or `restricted` data (`[remote] sensitive`, Phase 7), so such data cannot
leave through MCP arguments unseen.

This is the structural defence against indirect prompt injection. Prompt-level
delimiting ("spotlighting") is added as defence in depth, never as the only control.

## Approvals

- `action_hash = SHA-256(tool_name ‖ tool_schema_hash ‖ canonical_json(params))`
- An approval stores the proposed action, its reason, the target, the data
  involved, the expected effect, the risk level, and `expires_at`.
- It is single-use (`used_at`). Executing with a different hash requires a new
  approval. Expired or used approvals are rejected.
- The user can approve, reject, request edits, or cancel the task.
- Approvals survive restarts because they live in Postgres.
- Optional (ADR-0020): approving an `external_comm`, `destructive`, `financial` or
  `privileged` action also needs a passkey assertion bound to that approval's id and
  `action_hash`.

## Data classification and routing

Levels: `public < internal < personal < confidential < restricted`. Every context
item carries a class, and every model endpoint has `max_data_class`. Items above
the ceiling are excluded by the Context Engine, and the gateway checks again before
sending. Users see per-endpoint which classes may be sent.

## Network

- Web fetch: resolve DNS, then block private, loopback, link-local, CGNAT and
  cloud-metadata ranges; pin the connection to the resolved IP; re-check on every
  redirect (max 5); enforce size, time and content-type limits.
- Postgres is never published to the internet. In dev it binds to
  `127.0.0.1:55432`, since host port 5432 is already in use on the dev Mac.

## Authentication

- A single local account with an Argon2id password hash.
- Server-side sessions with `HttpOnly; Secure; SameSite=Lax` cookies, rotated on login.
- CSRF: an Origin check plus a double-submit token on state-changing requests.
- **First-run setup token** printed to the server log, required to create the
  first account (prevents setup hijacking).
- The server refuses to bind to a non-loopback interface unless HTTPS (via the
  proxy) and auth are configured.
- Second factors (Phase 7, ADR-0020): TOTP, passkeys (user verification required, so a
  passkey alone signs in) and 10 single-use recovery codes. A right password alone
  only returns a 5-minute, single-use challenge when a factor exists.
- Step-up: changing factors, recovery codes, the password or the approval setting
  needs a sign-in or re-authentication within 10 minutes; with a factor, only a factor
  counts. Factor and password changes sign all other sessions out.
- Rate limits per IP (the real client address behind Caddy, `SIMAI_TRUSTED_PROXIES`)
  and, for second-factor guesses, per account.
- Lost every factor: `python -m simai reset-mfa --email …` on the server (audited).

## Secrets

API keys and OAuth tokens are encrypted with AES-256-GCM using a master key from a
file or env var, with a `key_version` column for rotation. They are never logged:
a redaction filter runs on all log records and error messages. Limitation: an
attacker holding both the DB and the master key can decrypt them; this is documented.

## Containers

Non-root users, `cap_drop: [ALL]`, `no-new-privileges`, read-only root filesystem
where possible, no Docker socket mounts, no broad host mounts. Untrusted code
(stdio MCP servers) runs only in a separate sandbox container that has no secrets
(later phase).

## UI

Model output is rendered from sanitized Markdown with no raw HTML. Remote images
are not auto-loaded (blocks pixel exfiltration). A strict CSP is set. The PWA
service worker never caches API responses.

## Emergency stop

One setting halts new tool executions and proactive rule evaluation across all workers.
