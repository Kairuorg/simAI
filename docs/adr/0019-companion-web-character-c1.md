# ADR-0019: Companion C1 — account stream, Presence as facts, shared TS packages

Status: Accepted (2026-12-15, owner approved the C1 plan)

## Context
Companion Phase 1 puts the "Sim" character in the web app. It must show only what the
server is really doing ([state-machine.md](../companion/state-machine.md)), survive
dropped connections without losing events ([protocol.md](../companion/protocol.md)),
and let the owner change the assistant's style without that style ever reaching a
permission decision. ADR-0017 fixed the overall shape; this ADR records the concrete
choices made while implementing it.

## Decision
1. **A new bottom-layer module `simai.stream`.**
   - Table `client_events`: identity id, owner, type, JSONB data and time.
   - `publish()` adds the row **in the caller's transaction** and sends `pg_notify`
     (channel `simai_client_events`, payload = owner id). An event therefore exists
     only if the change that caused it was committed.
   - `client_events` sits beside `auth | vault | profile | jobs`, so policy, notify,
     harness and workflows can all publish without importing each other.
   - It reuses the existing `Listener` (`core/pg.py`) and run-event bus pattern.
   - Replay window: 7 days or 10,000 events per owner; purged by the background
     purge job.
   - `data` holds ids and short display fields only. Messages, mail, memory, prompts
     and tool output never enter the stream; tests check this.
2. **Presence is a bundle of facts, recomputed and not stored.**
   - `simai.companion` reads other modules only through their public query functions.
   - The facts it reads: active runs and their activity, pending approvals and
     reviews, unseen failures, emergency stop, the last notification and the last
     success, and quiet hours.
   - It picks a `state` by the priority table and adds the `until` times for
     transient states.
   - The stream sends Presence on connect, then again after each batch of events, and
     only when it changed. Its `seq` is the last event id, so it is monotonic.
   - The client derives transient and local states from the same facts; no timer
     message is needed.
3. **`Tool.activity`** (`reading | writing | researching`) is a new optional field on
   the tool spec. The harness publishes `task.progress` with it before each tool call,
   and `thinking` before each model call. An untagged tool shows `working`.
4. **Resuming the stream with `EventSource`:**
   - A new `EventSource` cannot send `Last-Event-ID`, so the stream also accepts
     `?after=N`.
   - Keep-alive is a named `ping` event instead of an SSE comment, because comments
     are invisible to `EventSource` and the client needs them for its 45 s silence
     watchdog.
   - Every keep-alive also checks the session, so a signed-out session is closed
     within 15 s.
5. **Shared TypeScript lives under `packages/`, without npm workspaces.**
   - `packages/companion-state` holds states, expressions, labels, `derive`,
     `nextChange` and `settle`.
   - `packages/companion-protocol` holds the generated types.
   - Neither package has dependencies. Web imports them as source through
     Vite/tsconfig aliases, and the Docker build gets them as an extra build context.
     Desktop and mobile will import the same sources.
6. **Protocol types are generated from Pydantic.**
   - The source models are in `simai/stream/schema_v1.py`, not
     `core/events/companion/v1.py` as protocol.md first suggested: the stream module
     owns its schema.
   - `tools/gen_companion_protocol.py` writes `v1.ts`, and a unit test fails if that
     file is stale.
7. **Personality and character settings.**
   - Both are Pydantic models with fixed options, stored as JSONB on the profile.
     Invalid stored data falls back to the defaults.
   - The chat prompt gets a style block assembled from fixed lines only. An honesty
     line says the assistant claims no feelings or consciousness.
   - import-linter forbids `simai.policy` and `simai.tools.executor` from importing
     `simai.profile`, so style can never influence an authorization decision.
8. **One timer, no polling, on the client.**
   - `nextChange()` returns when the derived state will next change (an `until`, the
     sleep threshold, the end of the greeting). The provider sets a single timeout for
     it.
   - The character uses CSS animations only. It stops (`data-still`) when the page is
     hidden, after 30 s in `idle`, in still states, and when Reduce Motion or
     animation "off" is set.

## Consequences
- **Gains:**
  - No new infrastructure: still Postgres, SSE and REST.
  - Events are exactly as durable as the change that caused them.
  - The shared packages are ready for desktop (C2) and mobile (C4).
- **Costs:**
  - Every publishing module now depends on `simai.stream`.
  - Presence is recomputed per event batch: a few small queries per connected client,
    which is fine for one owner and a few devices.
- **Not in C1:**
  - task pause/resume;
  - devices and `device.*` events;
  - `X-SimAI-Client` and the 426 response;
  - `listening` and voice;
  - `memory.updated` and `goal.updated`;
  - a server fact for `waiting_event`. The state stays in the table but has no
    priority row until that fact exists.
