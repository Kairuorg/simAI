# Phase 4 Report — Proactive

Date: 2026-12-14 · Status: complete locally; **CI has not run yet** (no remote exists).
Awaiting owner approval for Phase 5.

## Delivered and verified

| Item | Evidence |
|---|---|
| PostgreSQL job queue: transactional enqueue with dedupe keys, `SKIP LOCKED` claims, leases + heartbeats, backoff, `RetryLater`, dead letters, retention | `test_jobs.py` (8 tests) |
| `worker` service (`python -m simai worker`): job worker + leader-locked scheduler; non-root, read-only rootfs, no ports | dev stack: `worker` healthy, uid 10001, `worker_started` in logs; E2E runs automations on it |
| **Kill the worker → run resumes** | `test_killed_worker_process_run_resumes_on_another_worker`: a real `python -m simai worker` subprocess is `SIGKILL`ed mid-stream; a second worker completes the run (`run.recovered` once, 2 attempts). `test_interrupted_run_resumes_and_never_repeats_the_tool`: in-flight tool → `uncertain`, not re-executed. Manual: `docker kill -s KILL` on the worker container during a real `qwen3.5:4b` answer; after `docker start` the same browser-side SSE stream got `run.recovered` and completed (67 s) |
| Cross-process SSE: `run_events` + LISTEN/NOTIFY, replay with Last-Event-ID, keepalive, close markers, time-batched deltas | bus tests in `test_jobs.py`; every chat E2E now streams from the worker through the API |
| **Duplicate event → single job** (and a single firing) | `test_duplicate_event_creates_one_job_and_one_notification` |
| Rules: conditions, emergency stop, cooldown, daily limit (also under concurrent events), autonomy, budget; firing history | `test_conditions_cooldown_and_daily_limit`, `test_emergency_stop_skips_every_rule`, `test_proactive_units.py` |
| Schedules: in-house cron (time zones, DST gaps/overlaps, Vixie day semantics), bounded catch-up, `schedule.missed` audit, "run now", single active scheduler | unit cron/DST tests, `test_missed_schedules_catch_up_once_or_skip`, `test_scheduler_runs_on_one_leader_only` |
| **Quiet hours**: normal notifications deferred to the window end (owner's time zone), high priority delivered immediately | `test_quiet_hours_defer_notifications_until_the_window_ends`, unit `quiet_until` tests |
| **Full chain with a test-only fake calendar**: schedule → event → rule → automation run calling `calendar_list_events` (`FakeCalendar` in `tests/`) → notification, audited | `test_scheduled_automation_full_chain_with_fake_calendar` |
| Autonomy levels narrow the tools an automation run gets; passive fires nothing; policy and approvals unchanged; approval pause → high-priority notification | `test_passive_autonomy_fires_nothing`, `test_run_now_and_autonomy_widening`, `test_automation_waiting_for_approval_notifies_the_owner` |
| Goals (owner-only), due-soon/overdue events once per due date, optional reminder rule, read-only `goals_list` tool | `test_goal_deadline_reminders_fire_once`, `test_goals_tool_lists_goals_read_only` |
| In-app notifications: dedupe, grouping, unread count, read/read all/delete, retention 30/90 days | `test_automation_and_notification_api_validation`, E2E |
| Retention jobs: run events (10 min after run end / 1 day), jobs (7 days), notifications, processed events (30 days), **expired memories hard-deleted** (Phase 3 gap) | `test_jobs.py`, `test_proactive.py`, `test_search_respects_owner_status_sensitivity_and_expiry` |
| UI (tr/en): Automations, Goals, Notifications (with pending approvals), notification bell, autonomy + quiet hours in assistant settings | Playwright `e2e/proactive.spec.ts` (3 tests), vitest |
| Real model (manual, throwaway `simai-manual` stack, local Ollama, $0) | "Run now" on an automation: `qwen3.5:4b` called `goals_list` and summarised the synthetic goal; result arrived as `automation.result` in 16 s; audit chain OK; firings `fired/ok` |

## Test results (this machine, 2026-12-14)

- **Backend:** ruff and format clean; pyright strict 0 errors; import-linter 2/2
  contracts kept; **pytest 235 passed, 2 deselected (eval)**; the full suite was run
  repeatedly with no flakes. `pytest -m eval`: 2 passed.
- **Migration 0004:** downgrade → upgrade on the test DB OK; applied to the dev DB
  (`0003 -> 0004`).
- **Web:** eslint, tsc and prettier clean; **vitest 16 passed**; production build OK.
- **E2E:** **15 passed** (`./scripts/e2e.sh`, separate worker container).
- **Security:**
  - gitleaks: the only working-tree finding is the gitignored `.env`; full history
    clean;
  - pip-audit: no known vulnerabilities;
  - npm audit: 0;
  - licenses: 80 Python distributions and 20 npm production packages checked, none
    denied;
  - no new dependencies (cron parser and queue are in-house).

## Not done / deferred

- LLM memory consolidation job and entities (deferred again; the queue now exists).
- System-proposed rules, rule versioning, per-goal budgets, progress computed from tasks.
- Webhooks, pollers, RSS, email triggers; Web Push (Phase 6). The bell polls every 30 s.
- No real calendar adapter (Google Calendar is Phase 5).
- Active goals are not injected into the chat context; the model reads them with `goals_list`.
- The Automations UI creates daily/weekday schedules only; the API accepts any 5-field cron.
- Automation runs cannot be deleted one by one; their transcripts stay like chat runs.
- An "approval needed" notification links to the Notifications page (approvals are
  listed there), not to the run.
- CI has not run on GitHub (no remote).

## Architecture decisions

ADR-0014. In short:
- Runs execute only as leased jobs on workers.
- Crash recovery resumes from the checkpoint; in-flight tools become `uncertain` and
  are never repeated.
- SSE events are stored in PostgreSQL and fanned out with LISTEN/NOTIFY.
- The scheduler runs inside each worker behind an advisory-lock leader election, not
  as a separate service.
- The cron parser is in-house; catch-up is bounded.
- Rules are data evaluated in code.
- Autonomy narrows tool categories, and "informative" allows read-only runs (deviation
  from the Phase 0 table, needed by the Daily Briefing).

## Security

- **No new privilege paths.** Autonomy can only narrow the tools an automation run is
  offered; the policy engine and approvals apply unchanged. `SIMAI_EMERGENCY_STOP`
  now also skips every rule.
- **Untrusted data:**
  - event payloads from non-internal sources are wrapped as untrusted, and the run is
    tainted;
  - calendar tool output is untrusted;
  - notification templates substitute top-level scalars only, truncated.
- **Abuse limits:** cooldowns, daily limits, per-owner automation run cap (20/day),
  daily cost limit, bounded catch-up after downtime, dedupe at every hop (events,
  jobs, firings, notifications).
- **Containers:**
  - the worker is non-root with a read-only rootfs and no published ports;
  - it has no Docker socket and no host mounts beyond the read-only master key.
- **Data:** run events with streamed text are deleted shortly after the run ends;
  retention is documented in PRIVACY.md.

## Technical debt

- `run_events` writes ~20 rows/s per active run (deleted soon after). Fine at personal
  scale; revisit if many concurrent runs are needed.
- Resume after a hard crash waits for the lease (default 60 s).
- `Harness` grew job and recovery logic; it may be split when workflows arrive (Phase 6).

## Resource use (measured, dev stack idle, `docker stats`)

| Service | Memory |
|---|---|
| postgres | 423 MiB |
| api | 120 MiB |
| worker | 110 MiB |
| web (Caddy) | 16 MiB |

LLM cost this phase: **$0** (local Ollama only; automated tests use fake providers).

## Verification commands

```bash
cd backend
uv run ruff check src tests && uv run pyright && PYTHONPATH=src uv run lint-imports
SIMAI_TEST_DATABASE_URL=postgresql+asyncpg://simai:<pw>@127.0.0.1:55432/simai_test uv run pytest -q
cd ../web && npm run lint && npm run typecheck && npm test
cd .. && ./scripts/e2e.sh
docker compose --env-file .env -f deploy/compose.yaml -f deploy/compose.dev.yaml up -d --build --wait
```

## Next phase

Phase 5 (MVP-α): OAuth framework (refresh, revoke, health), Google Calendar read-only
adapter behind the existing `CalendarProvider` interface, and the Daily Briefing
workflow. It needs an owner-approved Google test account and OAuth client.
