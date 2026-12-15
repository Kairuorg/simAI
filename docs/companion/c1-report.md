# Companion Phase 1 Report — web character "Sim"

Date: 2026-12-15 · Status: complete locally; **CI has not run yet** (no remote exists).
Decisions: [ADR-0019](../adr/0019-companion-web-character-c1.md).
Next: core Phase 7, **after the owner approves it**.

Commits: C1.1 `bdcba30` (account stream, Presence) · C1.2 `04036a8` (personality and
character settings) · C1.3 + C1.4 (shared packages, character, bubbles, settings UI, E2E,
docs): the commit that adds this report.

## Acceptance criteria (phases.md)

| Criterion | Evidence |
|---|---|
| Table-driven state tests pass | `packages/companion-state/src/derive.test.ts` covers every priority row, every competing pair, `nextChange` and dwell. The backend has `tests/unit/test_companion.py`. |
| A failed run never shows `success` | `test_a_failure_never_shows_success` (unit); `test_failed_run_is_error_never_success` (integration, real harness); `derive` pair tests |
| Stream drop → `reconnecting`/`offline` → resume without lost events | E2E `companion.spec.ts`: with the browser offline, the header shows `reconnecting` and then `offline`. An approval is created while it is away. Back online, the state is `waiting_approval` and the **missed** approval's bubble appears, because the event was replayed with `after=`. The unit test `stream.test.ts` covers the 45 s watchdog, backoff, dedupe and stale presence. |
| Approval → `waiting_approval` in < 1 s | E2E measures from the approval row's `created_at` to the header attribute changing (MutationObserver in the page). Result: **15–17 ms** on the local stack (three runs). |
| Bubbles link to the right task/notification/approval | E2E: the approval bubble opens `/chat?c=<conversation>`, where the approval card is approved. `bubbles.test.ts` checks the links for notifications, workflow reviews, failures and completions. |
| Quiet hours respected | E2E: during quiet hours the state still shows `waiting_approval`, but no bubble appears (`bubbles.test.ts` too). |
| Idle CPU measured and reported | E2E with CDP `Performance.getMetrics` (`TaskDuration`) over 20 s idle on Today; see the table below. |

### Idle CPU (local, Chromium headless, Today page, 20 s)

| Character | CPU (main thread) | Script | Layouts |
|---|---|---|---|
| Animation full | 0.32–0.41 % | 4–5 ms | 71–92 |
| Animation off | 0.11–0.23 % | 1–2 ms | 1 |

(Three runs.)

The "full" window starts right after sign-in, so it includes the 30 s before the idle
character stops moving. After that it is still, the same as "off". Set
`SIMAI_E2E_IDLE_SECONDS=60` for a longer run.

## Delivered

- **Backend:**
  - `simai.stream`: `client_events`, transactional publish with `pg_notify`, replay
    window and purge, `ClientEventBus`, Pydantic protocol v1, the TypeScript generator.
  - `simai.companion`: Presence from facts, snapshot, "errors seen".
  - Routes `/api/stream`, `/api/companion/snapshot`, `/api/companion/seen`.
  - The harness, workflows, approvals and notify publish their events.
  - `Tool.activity` tags.
  - Personality and character settings with a style-only prompt block.
  - Migrations 0011 and 0012.
- **Shared packages:** `packages/companion-state` and `packages/companion-protocol`.
  Both have no dependencies and are imported as source.
- **Web:**
  - `CompanionStream`, which handles resume, dedupe, the watchdog, backoff, and the
    browser's `offline`/`online` events.
  - `CompanionProvider`: one stream per session, query invalidation, a single wake-up
    timer, the daily greeting, sleeping after 10 min, still after 30 s idle or when
    hidden.
  - The SVG character, plus the header status with its panel (counts and links), the
    Today card, speech bubbles, and the Personality and Character settings with a live
    preview.
  - tr/en labels for every state.

## Security and privacy

- Stream `data` carries ids and short display fields only. A test searches the stored
  events for the message text and the tool output and finds neither.
- Each owner sees only their own stream (tested). The stream needs a session and closes
  at the next keep-alive after sign-out (tested).
- Personality never reaches authorization. import-linter forbids `simai.policy` and
  `simai.tools.executor` from importing `simai.profile`, and a test shows that policy
  decisions do not change with the style.
- Bubble links are app paths only (`safeLink`), and notification titles are rendered as
  text.
- The client makes no permission decision. Approving still happens on the existing
  approval card.
- No new dependencies, no new OS permissions, and no secrets in the frontend.

## Tests run

| Suite | Result |
|---|---|
| Backend `pytest -q` | 547 passed, 2 deselected |
| `ruff check`, `ruff format --check`, `pyright`, `lint-imports` | clean · 0 errors · 4 contracts kept |
| Web `vitest` (includes `packages/*`) | 180 passed |
| Web `format:check`, `lint`, `typecheck`, `build`, licences | clean |
| E2E `./scripts/e2e.sh` (full suite) | 28 passed |

## Known limitations

- The personality's answer length is a style hint only; `max_tokens` does not change.
- The style block is used in chat only. Automations, briefings and workflows keep their
  own prompts.
- A notification held back by quiet hours does not get a bubble when it is delivered
  later. It still appears in the bell and in Web Push.
- `waiting_event` has no server fact yet. The state exists but is never shown.
- eslint does not cover `packages/` (Prettier and tsc do).
- Presence is recomputed after each batch of events: a few small queries per connected
  client. That is fine for one owner; it would need caching for many.
- C1 does not include task pause/resume, devices, `X-SimAI-Client`, voice, or the
  `memory.updated`/`goal.updated` events (see ADR-0019).
