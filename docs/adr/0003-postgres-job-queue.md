# ADR-0003: PostgreSQL-backed job queue instead of Celery

Status: Proposed (2026-12-13)

## Context
Agent runs are long, must survive restarts, must not run twice, and must be
enqueued atomically with the domain writes that cause them. The load is personal
scale (far below 100 jobs/s). With a Redis broker, Celery's visibility-timeout
semantics can re-deliver long tasks. Celery Beat is single-instance and does not
persist schedules by default.

## Decision
A small in-house queue in the `jobs` module:
- `jobs` table; claim with `SELECT ... FOR UPDATE SKIP LOCKED`; lease plus heartbeat; retry with backoff; `dedupe_key UNIQUE`.
- Wakeups via `LISTEN/NOTIFY`, with polling as a fallback.
- Scheduler: `schedules` table with cron + timezone and `next_run_at`; a single
  leader elected via `pg_try_advisory_lock`.
- Enqueue in the same DB transaction as the domain change (transactional outbox).
- Hidden behind a `JobQueue` interface so it can be swapped later (e.g. Procrastinate).

## Consequences
+ One stateful service; consistent backups; exactly-once enqueue semantics with the data.
− We own roughly a few hundred lines of concurrency-sensitive code, which needs
  thorough tests (crash, lease expiry, duplicate delivery).

## Alternatives
Celery + Beat + Redis (more services, poorer fit for long runs); Procrastinate (good
fit, but its docs say it is seeking maintainers; kept as the fallback); Dramatiq,
arq or SAQ (need Redis).
