# ADR-0004: No Redis in the MVP

Status: Proposed (2026-12-13)

## Context
Redis was proposed for the queue, cache and pub/sub. With ADR-0003, the queue
moves to Postgres. Single-user rate limiting and SSE fan-out are small problems.

## Decision
No Redis in the MVP. Pub/sub uses Postgres `LISTEN/NOTIFY`; rate limits use
in-process token buckets backed by Postgres counters where persistence matters.

## Consequences
+ One less service to secure, back up and monitor.
− If multi-instance API scaling is needed later, add Redis as an optional Compose profile.
