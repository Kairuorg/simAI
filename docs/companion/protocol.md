# Companion protocol (server ↔ clients)

Status: **Approved design (Companion Phase 0, 2026-12-15); v1 implemented in Companion
Phase 1 ([ADR-0019](../adr/0019-companion-web-character-c1.md)).** Extends ADR-0006 (SSE)
and [event-schemas.md](../architecture/event-schemas.md).

Implemented in C1: `GET /api/stream?v=1`, `GET /api/companion/snapshot`,
`POST /api/companion/seen`, and the `task.*`, `approval.*`, `notification.*`,
`agent.state_changed` and `stream.resync` events. Not yet: `memory.updated`,
`goal.updated`, `device.*`, `X-SimAI-Client`/426, and the §6 commands.

## 1. Transport decision

| Direction | Mechanism | Why |
|---|---|---|
| Server → client (foreground) | **One account-wide SSE stream** `GET /api/stream` | Already proven in SimAI (run events, `Last-Event-ID`, Postgres `LISTEN/NOTIFY`); works through Caddy and HTTP/2; auto-reconnect is built into `EventSource`; no new infrastructure. |
| Client → server | REST (existing API) | Commands are request/response; idempotency keys are simple there. |
| Server → client (background, app closed) | Web Push / APNs / FCM | Mobile OSes do not keep sockets open in the background; pushes are the only reliable wake-up. |
| Voice audio (Companion Phase 6) | Decided then (WebSocket or chunked HTTP upload) | Only voice needs a bidirectional stream; not worth adding a second channel before. |

WebSocket is **not** introduced for the MVP companion: every event flows server →
client, and SSE already gives ordering, resume and proxy friendliness.

## 2. Envelope (v1)

```json
{
  "v": 1,
  "id": 18452,
  "type": "task.completed",
  "occurred_at": "2026-12-15T09:12:03Z",
  "data": { "task_id": "0193…", "kind": "workflow", "title": "Teklif takibi", "status": "completed" }
}
```

- `id`: owner-wide **monotonic sequence** (Postgres identity on a `client_events`
  table). Gives total order and resume (`Last-Event-ID: 18451`).
- `data` holds ids and short display fields only. Mail text, memory content, prompts
  and tool output are never in the stream; clients fetch details over REST.
- Delivery is at-least-once; clients dedupe by `id`.

## 3. Event catalogue (v1)

| Spec name | Wire `type` | Data (summary) |
|---|---|---|
| AgentStateChanged | `agent.state_changed` | `Presence`: `state`, `seq`, `until?`, `task_id?`, counts |
| TaskCreated / TaskStarted | `task.created`, `task.started` | `task_id`, `kind` (chat run, automation run, workflow), `title`, `origin` (device id or automation) |
| TaskProgressUpdated | `task.progress` | `task_id`, `step`, `activity`, optional `done/total` (throttled ≥1 s) |
| TaskCompleted / TaskFailed | `task.completed`, `task.failed` | `task_id`, `status`, `error_code?` (no stack traces, no content) |
| ApprovalRequested / ApprovalResolved | `approval.requested`, `approval.resolved` | `approval_id` or `workflow_run_id`, `category`, `title`, `expires_at`; resolution + `device_id` that decided |
| NotificationCreated | `notification.created` | `notification_id`, `kind`, `priority`, `title`, `link`; plus `notification.read` to clear it on other devices |
| MemoryUpdated | `memory.updated` | `memory_id`, `change` (candidate, approved, edited, deleted) |
| GoalUpdated | `goal.updated` | `goal_id`, `change`, `progress` |
| DeviceConnected / DeviceDisconnected | `device.connected`, `device.disconnected` | `device_id`, `name` (for the devices page and notification routing) |
| — | `stream.resync` | the requested `Last-Event-ID` is older than the replay window: refetch the snapshot |

"Task" is a **view**, not a new engine: chat runs, automation runs and workflow runs
already exist; the stream maps them to one `task.*` shape.

## 4. Resume, ordering, duplicates

- Replay window: 7 days or 10,000 events per owner, whichever is smaller (rows hold
  references only; purge job as today).
- On connect: client sends `Last-Event-ID`; the server replays newer rows, then live
  events. Older than the window → `stream.resync` → client calls
  `GET /api/companion/snapshot` (presence, active tasks, pending approvals, unread
  notifications, goals summary) and continues from the snapshot's `last_event_id`.
- `agent.state_changed` also carries its own `seq`; a client never moves back to an
  older presence.
- Resume position: the `Last-Event-ID` header, or `?after=N` (a new `EventSource` cannot
  set the header, so the web client uses the query parameter). A position the server
  no longer has, or one newer than its latest event, also gets `stream.resync`.
- Keep-alive: a named `ping` event (`event: ping`, `data: {}`) every 15 s. It is an event
  rather than an SSE comment because `EventSource` hides comments and the client's
  watchdog must see it. Each keep-alive also checks the session; a signed-out session's
  stream closes. The client treats 45 s of silence as a
  drop → `reconnecting` (exponential backoff 1 s → 30 s, jitter) → `offline` after
  3 failed attempts (still retrying).

## 5. Versioning and compatibility

- `GET /api/stream?v=1`; the server serves v1 and v2 side by side when v2 arrives, for
  at least one minor release. Unknown `type`s are ignored by clients (forward
  compatible). Removing a field or changing its meaning is a new version.
- Schemas are Pydantic models in `simai/stream/schema_v1.py`. They are generated into
  TypeScript (`packages/companion-protocol/src/v1.ts`, by
  `backend/tools/gen_companion_protocol.py`), so web, desktop and mobile share one typed
  definition. A backend test fails if the generated types are stale.
- Every client sends `X-SimAI-Client: <app>/<version>`; the server can answer
  `426 Upgrade Required` with the minimum supported version.

## 6. Commands (client → server, REST)

All existing endpoints, plus: `POST /api/tasks/{id}/pause|resume|cancel`,
`POST /api/devices/me/heartbeat` (foreground/visible flag for notification routing),
`POST /api/notifications/{id}/snooze`. Mutations from native clients carry an
`Idempotency-Key` (UUID); chat messages carry a client-generated `client_message_id`
so an offline-queued message is never stored twice.

## 7. Tests (Companion Phase 1–3)

Ordering and resume across a server restart; replay window → `stream.resync`;
duplicate delivery ignored; stale presence ignored; idempotent retries; generated types
match the server schema; revoked device stream closed within one keep-alive.
