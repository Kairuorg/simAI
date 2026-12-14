# ADR-0014: Jobs, worker, scheduler and the proactive engine for Phase 4

Status: Accepted (2026-12-14, implemented in Phase 4)

## Context
Phase 2 ran agent runs as asyncio tasks inside the API process (ADR-0012). A restart
failed every active run, and the SSE bus lived in memory, so only that one process
could stream a run. Phase 4 adds proactivity: schedules, events, rules, goals and
notifications. Runs started without a user present must survive crashes and must not
run twice. ADR-0003 already chose a PostgreSQL job queue over Celery/Redis; this ADR
records how it was built and the decisions taken during implementation.

## Decision

### Job queue (`simai.jobs`)
- Table `jobs`:
  - kind, payload (ids only), `dedupe_key` UNIQUE;
  - status `queued | running | done | dead`;
  - attempts / max_attempts, `run_after`, `lease_until`, `locked_by`, `last_error`.
- `enqueue` runs in the **caller's transaction** (transactional outbox), with
  `INSERT … ON CONFLICT (dedupe_key) DO NOTHING` and `pg_notify('simai_jobs')`. A job
  exists exactly when the change that caused it is committed.
- **Claiming:**
  - `claim` takes the next due job, or one whose lease expired, with
    `FOR UPDATE SKIP LOCKED`.
  - Each claim counts an attempt. After `max_attempts` the job is `dead`; this also
    stops a job that keeps crashing its worker.
- **While a job runs:**
  - Handlers run with a **lease** (default 60 s), renewed every lease/3.
  - Failures back off exponentially (2 s · 2ⁿ).
  - `RetryLater` hands a job back without counting the attempt (a busy resource).
  - On graceful shutdown in-flight jobs get 20 s, then are released for immediate
    pickup.
- Delivery is **at least once**. Handlers are idempotent (see runs and events below).
- Finished jobs are deleted after 7 days.

### Worker process
- `python -m simai worker` runs the job worker and the scheduler. It is a new Compose
  service with the same image and environment as `api`, no ports, non-root and a
  read-only root filesystem.
- Concurrency is 4 by default.
- Wake-ups come from `LISTEN simai_jobs`, with polling as the fallback (2 s).
- `SIMAI_EMBEDDED_WORKER=true` runs the same loop inside the API process. The
  integration tests use it; it is not used in Compose.

### Runs execute only as jobs
- The API creates the run, its `run.execute` job and its first SSE events in **one
  transaction**:
  - a new message is enqueued with reason `start`;
  - an approval decision with `approval:<id>`;
  - an expiry with `expired:<id>`.
  - The reason is part of the dedupe key, so a double submit cannot queue twice.
- A run is driven under a per-run PostgreSQL **advisory lock**, held on a dedicated
  connection. If another worker still holds it, the job is retried later. If the
  holder dies, PostgreSQL releases the lock when its connection drops.
- **Crash recovery (replaces Phase 2's "fail interrupted runs at startup"):**
  1. A run found in `executing` state is resumed from its checkpoint.
  2. Its tool calls caught in `executing` become `uncertain` and are never re-run.
     `proposed` calls become `failed`. This is scoped to the run, because other
     workers may be executing tools.
  3. If the checkpoint ends with an assistant turn whose tool results are missing,
     the harness re-runs `_run_tools` with the same step numbers. The same
     idempotency keys find the existing rows, so finished calls return their stored
     outcome and nothing executes twice.
  4. The run emits `run.recovered`, and the audit log gets `run.recovered`.
- `reconcile` (every maintenance pass) queues active runs that have no job.
- Cancellation is still a database flag, checked between steps.

### Cross-process SSE (supersedes the in-memory bus of ADR-0012)
- Run events go to a `run_events` table, whose identity column is the SSE id, plus
  `NOTIFY simai_run_events '<run_id>'`.
- The API keeps one LISTEN connection per process and wakes the matching streams. It
  also polls every second, so a lost notification only adds latency.
- An internal `_close` marker ends a stream when the run stops or pauses. The stream
  ends only if the marker is the latest event, so a resumed run keeps streaming.
- Text deltas are batched by time (50 ms) so each token is not a database write.
- **Retention:** events are deleted 10 minutes after the run ends, and in any case
  after a day. They hold streamed text, so they must not outlive the run's purpose.
- The UI drops partial text on `run.recovered`, because the interrupted model turn is
  streamed again from the start.

### Scheduler: inside the worker, behind a leader lock (deviation)
- Phase 0 planned a separate `scheduler` service. Instead, every worker runs a
  scheduler loop, and only the holder of the `simai:scheduler` advisory lock ticks.
  It re-acquires the lock every 60 s, which detects a lost connection.
- Rationale: one service fewer and no single point of failure. Two schedulers can
  never both tick, and every effect is also deduplicated by event keys.
- Each tick (default 5 s) runs:
  - due schedules;
  - goal deadlines (every 60 s);
  - maintenance every 30 s: approval expiry, run reconcile, memory embedding backfill,
    **expired-memory deletion** (closes a Phase 3 gap), and purging run events, jobs
    and notifications.

### Schedules and cron
- In-house 5-field cron parser (`core/cron.py`, no dependency):
  - lists, ranges and steps;
  - Vixie OR semantics when both day fields are restricted;
  - evaluated in the schedule's IANA time zone, which defaults to the owner's.
- **Daylight saving time:** a wall-clock time that does not exist is skipped; a time
  that occurs twice fires once, at the first occurrence.
- **Catch-up after downtime:**
  - only the latest missed occurrence inside a grace window (default 1 h) fires,
    once;
  - anything older is skipped and audited as `schedule.missed`;
  - a long outage never produces a burst of runs.

### Events and rules (`simai.proactive`)
- **Events:**
  - `events` follow envelope v1, with `UNIQUE(owner_id, dedupe_key)`;
  - only an actual insert enqueues `event.process` (dedupe `event:<id>`);
  - a duplicate event is a no-op: no job and no firing.
- **Rules** are data, evaluated in code:
  - `event_type`: exact, or a prefix ending in `.*`;
  - conditions as `{path, op, value}` over the payload (`eq`, `ne`, `in`, `contains`,
    `gt`, `gte`, `lt`, `lte`, `exists`); malformed conditions never match;
  - an action, a cooldown and a daily limit.
- Processing order: conditions → emergency stop → cooldown → daily limit → autonomy → budget
  (daily cost and `SIMAI_PROACTIVE_MAX_RUNS_PER_DAY`, default 20) → action.
- `rule_firings` has `UNIQUE(rule_id, event_id)`. It is the idempotency guard for
  retried jobs and also the rate-limit ledger.
- An event is processed in **one transaction**, with its firings, notifications,
  runs and run jobs. The owner's rules are locked `FOR UPDATE`, so concurrent events
  see each other's firings.
- **Actions:**
  - `notify`: templates fill only `{{key}}` from top-level scalar payload values,
    with nothing else evaluated.
  - `agent_run`: an automation run (`kind=proactive`, `trigger_ref=rule:<id>`).
    - Its own system prompt tells the model that nobody is watching live and that it
      must not invent facts.
    - The owner's instruction plus the trigger data form the user turn. Data from
      non-internal sources is wrapped as untrusted, and the run is tainted.
    - The memory context is the same as in chat.
    - The result or failure arrives as a notification. A pause for approval creates a
      high-priority "approval needed" notification.
- An "automation" in the UI is a schedule plus a rule bound to it. "Run now" emits a
  manual `simai.schedule.fired` event through the same pipeline.

### Autonomy (deviation from the Phase 0 table)
Autonomy maps to the **tool categories** an automation run may be offered, in code:

| Level | Effect |
|---|---|
| passive | no rule fires |
| informative (default) | notifications; runs with `read_only` tools |
| suggestive | + `reversible_write` |
| controlled | + `sensitive_read`, `external_comm` |
| advanced | every category the policy offers |

- Phase 0 allowed agent runs only from "controlled" upward. That contradicted the
  MVP-α Daily Briefing scenario (§22), which runs at "informative". Read-only runs
  cannot change anything, so "informative" allows them.
- The policy engine still applies on top: approvals and denials are unchanged at
  every level. The list is an intersection with the policy-visible tools, so autonomy
  can only narrow.

### Goals (`simai.goals`) and notifications (`simai.notify`)
- **Goals:**
  - created and changed by the owner only; the model gets a read-only `goals_list`
    tool;
  - progress is set manually;
  - due-soon (24 h) and overdue events are emitted once per due date;
  - an optional reminder rule is created with the goal and deleted with it.
- **Notifications:**
  - **Deduplication:** a dedupe key per owner.
  - **Grouping:** notifications with the same group key are merged while unread
    (count).
  - **Quiet hours:** read from the profile and evaluated in the owner's time zone.
    Normal and low priority are deferred (`deliver_after`), not dropped; high
    priority is delivered immediately.
  - **Delivery:** in-app only, with the bell polling every 30 s. Web Push is Phase 6.
  - **Retention:** read notifications are deleted after 30 days, unread ones after
    90.
- Calendar: a `CalendarProvider` interface plus a read-only, untrusted-output
  `calendar_list_events` tool. It is registered only when a provider exists. Phase 4
  ships no adapter (Google is Phase 5); the test adapter lives in `tests/`.

## Consequences
- **Runs survive restarts and crashes.**
  - Verified by killing a real `python -m simai worker` process mid-run in a test.
  - Verified manually with `docker kill` on the worker container: a real local model
    run and its browser SSE stream completed after the restart.
- **Resume latency is bounded by the lease:** up to `SIMAI_JOB_LEASE_SECONDS`
  (default 60 s). A shorter lease adds heartbeat writes.
- **No streaming without a worker.** The API no longer executes runs, so a stack
  without the worker service queues them forever. Compose always starts it, and
  `SIMAI_EMBEDDED_WORKER` exists for single-process setups.
- **Extra database writes.** Streaming now writes to PostgreSQL, about 20 rows/s per
  active run, deleted shortly after the run ends. This is acceptable at personal scale.
- **Not in this phase:**
  - system-proposed rules;
  - goal budgets and computed progress;
  - generic webhooks and pollers;
  - Web Push;
  - the LLM memory consolidation job (see the Phase 4 report).
