# Phase 7 — load and resource measurements

Date: 2026-12-15 · Tool: `scripts/loadtest.sh` + `backend/tools/loadtest.py` (TESTING.md)
· Raw results: [`results/`](results/) (JSON, docker stats, table sizes, Postgres wait
samples).

## Setup

- Throwaway Compose project `simai-load` on the owner's Mac (Apple Silicon, 10 CPUs and
  7.7 GiB given to Docker Desktop), the same images and hardening as the dev stack.
- Model: the stub (`backend/tests/support/llm_stub.py`), set to resemble a hosted model:
  400 ms to the first token, then 80 words at 25 ms per chunk (about 2.4 s per call).
  No paid API, synthetic account and messages.
- One owner account. Every client shares its session, like several tabs and devices.
- "Queue lag" is the time from posting a message to the run's `executing` event,
  "TTFT" to the first streamed text, "total" to `completed`, all seen by the client
  over the run's SSE stream (so they include the browser-side path through Caddy).

## Results with the shipped defaults (`results/2026-12-15-default`)

`SIMAI_WORKER_CONCURRENCY=4`, pools 5 + 10 (API) and 5 + 12 + 10 (worker).

**Reading pages** (`/api/auth/me`, conversations, notifications, usage, companion
snapshot in turn, 20 s per level):

| Clients | Requests/s | p50 | p95 | max | Errors |
|---|---|---|---|---|---|
| 1 | 183 | 4 ms | 11 ms | 36 ms | 0 |
| 10 | 336 | 25 ms | 58 ms | 200 ms | 0 |
| 50 | 307 | 133 ms | 384 ms | 2.4 s | 0 |

The API process saturates at about 330 requests/s (one uvicorn worker); latency then
grows with the queue, without errors.

**Chat runs** (3 rounds per level):

| Concurrent | Completed | Queue lag p50 / p95 | TTFT p50 / p95 | Total p50 / p95 |
|---|---|---|---|---|
| 1 | 3/3 | 62 / 98 ms | 0.54 / 0.60 s | 2.90 / 2.93 s |
| 5 | 15/15 | 0.10 / 2.8 s | 0.57 / 3.3 s | 2.86 / 5.6 s |
| 20 | 60/60 | 5.9 / 11.4 s | 6.3 / 11.9 s | 8.6 / 14.2 s |

With one run, SimAI adds about 140 ms to the model's own 400 ms first-token time and
about 0.5 s to the whole run. Beyond 4 concurrent runs the rest wait in the queue:
nothing fails, they start as slots free up.

**Approval round trip** (10 times: a run that creates a note, then asks to delete it):
the approval card arrives after 1.14 s (p50; p95 1.39 s); after "approve" the run is
completed in 0.64 s (p95 0.68 s).

**Notification fan-out** to open companion streams (`/api/stream`), from "run now" on a
notify automation to the event at every stream: 1 device 96 ms, 5 devices 67 ms
(p95 69 ms), 20 devices 45 ms (p95 56 ms). Fan-out cost is not measurable at this scale
(each stream polls the same table and is woken by `NOTIFY`).

**Bulk: 1,000 runs**, 20 clients: all completed, 0 failures, 762 s, **1.31 runs/s**
(= 4 slots / 3 s per run). Total p50 14.0 s, p95 22.2 s (queueing).

**Database growth** for 1,088 runs: 10.3 MB → 29.8 MB, about 18 KB per run. Of that,
`run_events` (6.2 KB per run, the streamed text) is deleted 10 minutes after a run
ends, and `jobs` and `client_events` after 7 days. What stays is about 9 KB per run:
`runs` 3.7 KB, `audit_log` 2.3 KB, `messages` 1.2 KB, `usage_ledger` 0.8 KB (two rows
per run: the chat call and the memory search embedding), `context_snapshots` 0.4 KB.
At 50 runs a day that is about 160 MB a year before retention (PRIVACY.md) trims it.

**Containers** (194 samples every 2 s across the whole run):

| Container | CPU avg | CPU p95 | CPU max | Memory max |
|---|---|---|---|---|
| api | 23 % | 54 % | 118 % | 159 MiB |
| worker | 16 % | 24 % | 67 % | 142 MiB |
| postgres | 12 % | 21 % | 41 % | 121 MiB |
| web (Caddy) | 2 % | 7 % | 12 % | 71 MiB |

(100 % = one CPU.) No errors in the api or worker logs.

## Finding: the worker's connection pool deadlocked above the default concurrency

A comparison run with `SIMAI_WORKER_CONCURRENCY=16` on the old code crashed 61 runs
with `QueuePool limit of size 5 overflow 10 reached, connection timed out, timeout 30`.
Each running job holds up to three connections at once: its run lock (a session-level
advisory lock on its own connection, held for the whole job), its session (kept open
across the model call), and a short one for each published event; the LISTEN connection
also stays checked out. With a fixed 15-connection pool, 16 jobs each held one and
waited for a second until the timeout. At the default of 4 the worker needs about 14 of
its 15 connections at peak, so a scheduled job or a workflow step on top could make a run
wait the full 30 seconds; this probably explains the rare ~30-second delay of the
approval card seen once in four E2E runs during Phase 7.

Fix: the worker's pool grows by 3 per concurrent job (`core/db.py: pool_size_for`), and
`SIMAI_WORKER_CONCURRENCY` is capped at 20 so the processes together stay under
PostgreSQL's 100 connections. `tests/integration/test_pool_sizing.py` runs 6 concurrent
runs with a base pool of 1 and reproduces the exact timeout without the change.

After the fix (`results/2026-12-15-worker16`, concurrency 16): chat at 1/5/20 concurrent
all completed (TTFT p50 0.54 / 0.59 / 0.90 s), approval card p50 1.15 s, 400 bulk runs
with 0 failures at **4.13 runs/s**; postgres peaked at 57 % CPU and 238 MiB. A second
probe (`results/2026-12-15-probe`, 300 runs) reached **5.72 runs/s** with total p95 5.0 s,
and its Postgres wait samples showed almost no lock waits (1 advisory, 3 WAL samples
of 373).

**Open observation:** the first post-fix run had single outliers (one approval card after
11.7 s, one bulk run queued 23.5 s) that the probe did not reproduce. The cause is not
known; `loadtest.sh` now records Postgres wait events every second to catch it if it
happens again.

## Conclusions

- For one owner the defaults have a wide margin: a typical day is a few dozen runs and a
  handful of open devices, while the stack completes 1.3 runs/s (4.1 at concurrency 16)
  and serves 300 page requests/s.
- Throughput is bound by the worker's concurrency and the model's speed, not CPU or
  memory. Raising `SIMAI_WORKER_CONCURRENCY` is now safe up to 20.
- Suggested container limits for `compose.prod` (Phase 9) are in DEPLOYMENT.md
  ("Resources and connection pool").
- Not measured: real model latency under load (the stub stands in), a Linux host, and
  more than one owner (out of scope for a personal server).
