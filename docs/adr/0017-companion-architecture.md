# ADR-0017: Companion architecture — one agent, thin clients, account stream, device auth

Status: Accepted (2026-12-15, owner approved the Companion Phase 0 design)

## Context
Section 48 of the product brief adds a character companion for the web, macOS, iOS,
Android and later Windows/Linux. Every client must show the real state of the same
agent, continue work across devices and deliver approvals and notifications without
duplicates. Until now SimAI served one browser with cookie sessions (ADR-0011) and
per-run SSE streams (ADR-0006, ADR-0014). ARCHITECTURE.md §8 listed the macOS companion
as out of scope for the MVP.

## Decision
1. **The server is the only agent.** Clients run no agent loop. They hold no model or
   integration credentials and no authoritative state. Tasks always run on the server
   and continue when every client is closed. Details:
   [devices-and-sync.md](../companion/devices-and-sync.md).
2. **Companion State Machine.** The backend derives a `Presence` from database facts
   only, and a shared pure TypeScript `derive()` combines it with local facts
   (connection, mic, inactivity). There are 17 states with a fixed priority (offline >
   listening > waiting_approval > error > paused > …). A failed task never shows success.
   Details: [state-machine.md](../companion/state-machine.md).
3. **Account-wide event stream.** `GET /api/stream` (SSE) carries a versioned envelope.
   Events are numbered by an owner-wide monotonic sequence from a `client_events` table,
   resumed with `Last-Event-ID`, replayed for 7 days / 10,000 events, and fall back to a
   snapshot through `stream.resync`.
   - Payloads hold ids and short display fields, never content.
   - The schemas are Pydantic models exported to TypeScript, with a CI check that the
     generated types are current.
   - REST stays the command path, with idempotency keys.
   - WebSocket is deferred until voice (C6).
   - Details: [protocol.md](../companion/protocol.md).
4. **Devices and native auth.** A `devices` registry stores capabilities, permissions,
   push targets in the vault and a device public key. Native apps pair with a one-time
   code. They get opaque 15-minute access tokens and rotating refresh tokens, with reuse
   detection, held in Keychain or Keystore. Revocation takes effect at once and closes
   the stream. The web UI keeps cookie sessions and CSRF.
5. **Server-verified step-up.** Risky approvals from a device require a biometric-unlocked
   device key to sign a challenge bound to the approval's `action_hash`. A client's
   statement that the check passed is never trusted. Approvals are never queued offline.
6. **Notification routing in the server.** The `notify` module applies quiet hours and
   priority. A visible device gets the notification in-app only; other devices receive a
   push with a collapse key, read state syncs everywhere, and payloads carry only a title
   and an id.
7. **Personality is style only.** Server-side profile settings shape tone, formality and
   length through fixed options. Nothing in personality reaches the policy engine. The
   assistant does not claim feelings.
8. **Repository.** `backend/` and `web/` stay where they are. New directories are
   `desktop/`, `mobile/` and `packages/*` (npm workspaces) for the shared state, protocol,
   API client, tokens and character assets. Python modules stay in the monolith
   (ADR-0001).

## Consequences
- New core work before any native app: the stream and `client_events`, `Presence`,
  activity tags on tools, the device registry and tokens, and step-up.
- A second auth path (bearer) increases attack surface; it is limited to paired devices,
  opaque tokens, rotation and immediate revocation, and covered by security tests.
- Clients outside the home network need HTTPS deployment (Core 9) or a private network.
- Supersedes the "macOS companion not in MVP" line in ARCHITECTURE.md §8 once approved;
  extends ADR-0006 and ADR-0011, does not replace them.
