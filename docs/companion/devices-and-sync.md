# Devices, authentication, sync and notification routing

Status: **Approved design (Companion Phase 0, 2026-12-15).** Extends ADR-0011 (sessions) and
[security-model.md](../architecture/security-model.md). Nothing here is implemented.

## 1. One agent, many doors

The server is the only place that runs the agent and holds memory, goals, tasks,
approvals, notifications, integrations and preferences. Clients hold a session and a
cache. A new device never creates a new agent, memory or conversation space. If the
server is down, nothing runs; clients say so (`offline`), they never pretend.

## 2. Device registry

Table `devices` (owner-scoped):

| Field | Notes |
|---|---|
| `id` | UUIDv7 |
| `name` | owner-editable ("Yasemin'in MacBook'u") |
| `type` | `web`, `desktop`, `mobile` |
| `platform`, `os_version`, `app_version` | reported by the client |
| `created_at`, `last_seen_at`, `last_ip` | coarse; IP truncated |
| `status` | `active`, `revoked` |
| `notify_prefs` | per category on/off, preview level (`full`, `title`, `none`), quiet-hours override |
| `capabilities` | declared by the client: `notifications`, `push`, `microphone`, `overlay`, `widgets`, `live_activities`, `local_files`… |
| `permissions` | what the OS actually granted, as last reported |
| `push` | provider (`webpush`, `apns`, `fcm`) + token/subscription, **encrypted in the vault** |
| `device_key` | public key for step-up verification (§4) |

Browsers get a lightweight `web` device row tied to their session, so web push and the
devices page work the same way.

## 3. Pairing and tokens (native apps)

The web UI keeps cookie sessions + CSRF (ADR-0011). Native apps use bearer tokens:

1. Owner opens **Devices → Add device** in the web UI: a one-time pairing code (and QR)
   valid 10 minutes, shown once, stored hashed. Pairing can also start from the app with
   the owner's password + (Phase 7) TOTP/passkey.
2. The app sends the code, its device info and a freshly generated **device key pair's
   public key** (private key in Secure Enclave / Keychain on Apple, StrongBox/Keystore on
   Android).
3. The server returns an **access token (15 min)** and a **refresh token** (opaque,
   random, stored as SHA-256). Every refresh **rotates** the refresh token; reuse of an
   old refresh token revokes the device (theft detection).
4. Access tokens are opaque and checked against the `devices` row on every request, so
   revocation is immediate (no JWT revocation lists). Bearer requests need no CSRF token;
   CORS stays closed (native apps are not browsers).

Tokens live only in Keychain (macOS/iOS) or Keystore-backed storage (Android). No model
or integration credential ever reaches a client.

## 4. Step-up for risky approvals

Approving `external_comm`, `destructive` or similar requests from a native device
requires user verification that the **server can check**:

- The server issues a challenge bound to the approval's `action_hash` (ADR-0009).
- The app unlocks the device private key with Face ID / Touch ID / BiometricPrompt and
  signs the challenge; the server verifies it with `device_key`.
- A client merely saying "biometrics passed" is never accepted. Web uses the session
  plus (Phase 7) a passkey for the same step.
- Approvals are never accepted offline and never queued.

## 5. Revocation and loss

- Devices page: rename, revoke, see last activity and granted permissions.
- Revoke = status `revoked`, refresh/access tokens invalid at once, open stream closed,
  push token deleted, audit entry. A revoked app shows a sign-in screen and wipes its
  cache.
- "Sign out everywhere" revokes all devices and web sessions.

## 6. Sync model

The server is the source of truth for: profile, agent name and personality, character
preferences, conversations, memory, tasks and history, goals, notifications (incl. read
state), approvals, artifacts, integration status, model preferences and autonomy level.

- Clients render from REST snapshots + the event stream ([protocol.md](protocol.md)).
- Writes go to the server; optimistic UI is allowed only for reversible, non-risky
  actions (mark read, rename) and is rolled back on error.
- Local cache: only what is needed to show the last known state; encrypted at rest
  (OS data protection), excludes mail bodies and memory content by default, wiped on
  revoke/sign-out, with a short TTL.
- Offline: the client shows `offline`, cached read-only data and lets the user write a
  draft chat message; it is sent with its `client_message_id` when back online.
  Nothing that needs the server is executed offline and nothing is shown as done.

Device-local preferences (window position, size, always-on-top, monitor, autostart,
animation level) stay on the device.

## 7. Notification routing

For each notification the server decides channels once, deterministically:

1. **Quiet hours and priority** as today (`notify` module). Low priority never pushes.
2. **Foreground wins.** If a device reported "visible" in the last 60 s (heartbeat on
   the stream), the notification is shown there in-app/bubble only; no push to others.
3. Otherwise push to devices whose prefs allow the category, newest-active first;
   desktop native notification and mobile push both carry the same `collapse` key
   (`dedupe_key`) so OS-level duplicates merge.
4. Read on one device → `notification.read` event and badge update elsewhere.
5. Delivery attempts are recorded per device (`sent`, `failed`, `expired`), with
   retries and expiry (`ttl`).

Payload privacy: push payloads carry only `title` (or a generic "SimAI: 1 new item" when
the device's preview level is `none`), the notification id and the in-app link. Bodies
are fetched after unlock. Lock-screen previews are off for `sensitive` categories by
default (mail, approvals).

## 8. Cross-device scenario (acceptance)

1. Mac: the owner starts a research task → `task.created` (origin: Mac).
2. Mac closes; the server keeps running the task (it never depended on the client).
3. Task completes → notification → no device visible → push to the phone.
4. Phone opens the result, approves the follow-up action with Face ID (step-up §4).
5. Mac opens later → replays `approval.resolved`, `task.completed` → same history.

Automated tests cover this with two simulated clients against one server; real-device
runs are reported separately and only claimed when actually done.
