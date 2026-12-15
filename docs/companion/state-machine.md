# Companion State Machine

Status: **Approved design (Companion Phase 0, 2026-12-15); implemented for the web in
Companion Phase 1 ([ADR-0019](../adr/0019-companion-web-character-c1.md)).**

C1 notes:
- `derive`, `nextChange` (when the state will next change, for a single timer) and
  `settle` (minimum dwell) are in `packages/companion-state`.
- `waiting_event` is defined, but has no priority row yet: no server fact reports it
  until goals/workflows can wait for external events.
- `listening` is wired as a local fact but always false until voice (C6).
- Server Presence is in `backend/src/simai/companion/presence.py`.

The character shows what the SimAI server is really doing. It never animates work
that is not happening, never looks successful after a failure, and "sleeping" never
means "server down".

## 1. Two sources, one function

A displayed state is computed by one pure function shared by every client:

```
display = derive(server: Presence, local: LocalFacts, prefs: CompanionPrefs, now)
```

- **`Presence` (server-authoritative).** Computed in the backend from database facts
  only, and pushed as `agent.state_changed` (see [protocol.md](protocol.md)). A client
  never invents a server state.
- **`LocalFacts` (client-only).** Connection state, microphone open, app just opened,
  user inactivity, OS focus/full-screen/screen-sharing, Reduce Motion.
- **`CompanionPrefs`.** Animation level (full / reduced / off), bubbles on/off, do not
  disturb.

`derive` lives in `packages/companion-state` (TypeScript, no dependencies) and is used
by web, desktop and mobile. Its decision table is data, not code paths, and is tested
table-driven. The backend half (`Presence`) is a Python function over the same facts
the harness, approvals, workflows and notify modules already store.

## 2. States

| State | Source | Meaning (real condition) |
|---|---|---|
| `offline` | local | the client cannot reach the server (stream closed, retries failing) |
| `reconnecting` | local | the client is re-establishing the stream (backoff in progress) |
| `listening` | local | the microphone is open (push-to-talk held); always visible |
| `waiting_approval` | server | ≥1 pending tool approval or workflow review for the owner |
| `error` | server | a run/workflow failed or an integration needs reconnecting, not yet seen |
| `paused` | server | the owner paused the task, or the emergency stop is on |
| `notification` | server | a notification was created in the last 8 s (transient) |
| `success` | server | a user-visible task completed in the last 4 s (transient) |
| `writing` | server | the active run is calling a tool that creates text (draft, note, report) |
| `reading` | server | the active run is reading mail/documents (`sensitive_read` on mail/docs) |
| `researching` | server | the active run is calling a web/RSS/MCP search or fetch tool |
| `thinking` | server | the active run is waiting for a model response |
| `working` | server | a run/workflow step is executing and none of the above applies |
| `waiting_event` | server | a goal/workflow waits for an external event (e.g. a reply) |
| `greeting` | local | first open of the day / after sign-in (once, 2 s) |
| `idle` | server+local | nothing running; the user is around |
| `sleeping` | local | nothing running and no user interaction for N minutes (default 10) |

"Activity" for `writing/reading/researching/thinking` comes from the harness's real
step (model call or the tool's declared category and a new `activity` tag on the tool
spec). A tool without a tag maps to `working`.

## 3. Priority (several things at once)

Highest first; the first matching row wins.

1. `offline`, `reconnecting` — the client cannot vouch for anything else.
2. `listening` — the user is talking; the mic indicator must never be hidden.
3. `waiting_approval` — needs the user, blocks work.
4. `error` — unseen failure (cleared when the user opens it or after 30 min; the
   notification stays).
5. `paused`.
6. `notification` (transient, high/normal priority only; low priority never animates).
7. `success` (transient).
8. Activity of the **most important active task**: user-initiated (chat) before
   automation; within those, the most recent. → `writing` / `reading` /
   `researching` / `thinking` / `working`.
9. `waiting_event`.
10. `greeting`.
11. `idle` or `sleeping`.

`Presence` carries the counts behind the decision (`active`, `approvals`, `failed`),
so the bubble can say "2 tasks running, 1 waiting for you" without another request.

## 4. Transitions and timing

- Server states change only on database facts (run status, approval rows, workflow
  status, notification rows). `Presence` is recomputed on each such change and pushed
  with a monotonically increasing `seq`; a client ignores an older `seq`.
- Transient states (`success`, `notification`) carry `until`; the client returns to
  the next state by priority when it passes. They are never re-shown on reconnect.
- Minimum dwell 600 ms per displayed state (no flicker); `error`, `waiting_approval`
  and `listening` bypass the dwell.
- Do-not-disturb, full-screen, presentation or screen sharing: the desktop window
  hides; states keep updating silently; bubbles are queued and merged.
- Reduce Motion / animation "off": the same states are shown as still poses (the
  concept page shows each one), never omitted.

## 5. Animation contract

Each state maps to a small set of expression primitives, the same for every skin:

| Primitive | Values |
|---|---|
| `eyes` | open, wide, up, down, scan, happy, flat, closed |
| `indicator` | orbit-slow, orbit-fast, orbit-search, trace, hold, pulse, ripple, dashed, dashed-spin, broken, off |
| `tone` | accent, approval, ok, error, off |
| `motion` | breathe, slow, nudge, hop, shake, still (playful: also tilt, dance, squash-and-stretch hop) |
| `mouth` (playful) | smile, grin, o, side, tongue, wavy, flat, sleep |
| `brows` (playful) | neutral, up, down, worried, quirk, hidden |
| `cheeks`, `fx` (playful) | cheeks on/off; fx: thought dots, question mark, exclamation, sweat drop, z z |

Skins (concepts A/B/C in [concepts/index.html](concepts/index.html)) implement the
primitives. A **playfulness** preference (`calm` / `playful`) adds the face layer
(mouth, brows, cheeks, effects) and livelier motion; the state and its meaning never
change, only the expression. Rendering stops (no animation frame loop) in `idle` after 30 s, in
`sleeping`, `offline` and when the window/app is hidden.

## 6. Tests (Companion Phase 1)

- Table-driven tests of `derive` for every row and every pair of competing states.
- Backend: `Presence` for synthetic database states (active run + approval →
  `waiting_approval`; failed workflow → `error`; emergency stop → `paused`; quiet DB →
  `idle`), and that a failed run never yields `success`.
- Client: stream drop → `reconnecting` → `offline`; reconnect replays missed events and
  lands on the server's current state; stale `seq` ignored.
- Accessibility: every state has a text label for screen readers; Reduce Motion
  honoured.
