# ADR-0015: OAuth integrations, Google Calendar and the daily briefing (Phase 5)

Status: Accepted (2026-12-14, implemented in Phase 5)

## Context
MVP-α needs one real integration and one end-to-end workflow: a morning briefing built
from the owner's calendar and goals. Phase 4 left a `CalendarProvider` interface and a
read-only `calendar_list_events` tool with no adapter. Calendar text is third-party
content (anyone can invite you to an event with any title), so it must be treated as
untrusted. Google expires refresh tokens of apps in *Testing* after 7 days, so token
expiry is a normal, weekly event rather than an edge case.

## Decision

### OAuth framework (`simai.integrations`)
- Authorization code flow with **PKCE (S256)**, `access_type=offline`,
  `prompt=consent`.
- **State:** a random value, stored only as its SHA-256 hash in `oauth_states`, bound to
  the owner, single use, 10 minutes. The callback rejects replayed, forged, expired and
  foreign states; it resolves the session itself (the callback is a top-level GET) and
  always redirects to `/integrations?connected=…|error=<code>`.
- **Grant checks:** missing calendar scope → revoke + `scope_missing`; no refresh token →
  `no_refresh_token`.
- **Token storage:** the token set is JSON in the vault (`secrets`, kind
  `oauth.google`, AES-256-GCM, owner-bound AAD). `VaultService.replace` re-seals in place
  on refresh. The `integrations` row holds status, scopes, account label, expiry and the
  last error code only.
- **Refresh:** under a row lock (`SELECT … FOR UPDATE`), 60 s before expiry, so
  concurrent workers refresh once. `invalid_grant` → status `needs_reauth` (transition
  recorded once) → audit `integration.needs_reauth` → high-priority notification
  `integration.reauth` linking to `/integrations`.
- **Calendar API errors:** 401 → one forced refresh and retry; 403 with a rate-limit
  reason → transient (`unavailable`); any other 403 → `needs_reauth`.
- **Health:** the maintenance job force-refreshes every `integration_health_hours`
  (6 h); the owner can trigger the same check. Disconnect revokes at Google (best
  effort), deletes the secret and the row, and audits `revoked_at_provider`.
- **Data minimisation:** Calendar requests set `fields=` to id, status, title, location,
  start, end. Descriptions and attendees are never fetched. The audit log never stores
  the account e-mail or event titles.
- All Google endpoints are settings (a fake replaces them in tests and E2E); production
  refuses non-https values. HTTP goes through `httpx2` (MockTransport in tests).

### Workflows module (`simai.workflows`)
A new module on the same layer as `chat` and `proactive`. It reads the calendar only
through `CalendarProvider` and may not import `integrations.google`,
`integrations.service`, `notes` or tool internals (import-linter contract).

### Daily briefing
- **Trigger:** a proactive rule action `{kind: "workflow", workflow: "daily_briefing"}`
  enqueues job `workflow.run` (dedupe per rule and event). Autonomy and budget gates
  apply as for `agent_run`.
- **Collect (deterministic):** today's events in the owner's time zone (max 30) and
  active goals due within 7 days or overdue (max 10). Calendar status is one of `ok`,
  `not_connected`, `reauth`, `unavailable`. A `workflow_runs` row (unique per owner and
  dedupe key) makes a retried job a no-op.
- **No model call** when there is nothing to summarise, or when the route's data-class
  ceiling is below `personal`.
- **Model call:** a tool-less run (`kind=briefing`), tainted when calendar data is
  present, calendar text inside `<untrusted_data>` with closing tags neutralised.
  Output cap 2,048 tokens and **reasoning off** (see below).
- **Validation:** the model must return JSON `{headline, notes{E1|G1: …}, focus}`. The
  validator rejects invalid JSON, unknown refs, notes over 200 characters and any
  `HH:MM` time that is not an event or goal time.
- **Rendering is deterministic:** the event and goal lines always come from the data;
  the model only adds a headline, per-item notes and one suggestion. On any rejection or
  run failure a fixed fallback line is used, so the owner always gets the list.
- Delivery: notification `kind=briefing`, link `/today`, audit `briefing.delivered`
  (counts, calendar status, `model|fallback`, reason). Retention 30 days.

### Reasoning control per run
The real-account test showed that `qwen3.5:4b` (Ollama) thinks by default and spent the
whole 4,096-token output cap on hidden reasoning. A run can now ask for
`reasoning="off"` and its own `max_tokens` (stored in the checkpoint). The gateway turns
that into `reasoning_effort: "none"` only for catalog models marked
`reasoning_control = true`, because other OpenAI-compatible servers may reject an
unknown field. Anthropic models are unaffected (no extended thinking is requested).

## Consequences
- The briefing cannot invent meetings or times in the visible list; the headline and
  notes can still be weak or wrong in non-checkable ways (e.g. tone, a wrong judgement).
  The validator is a guard, not a proof of quality.
- Testing-mode Google apps need reconnecting every 7 days; the UX for that is a
  notification and a one-click reconnect.
- Workflows are code, not a DSL. A general workflow engine is Phase 6.
