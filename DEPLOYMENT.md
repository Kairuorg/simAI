# Deployment

Status: **local development only (Phases 1–2).** Production deployment (HTTPS, backups,
VPS hardening) is Phase 9 and is not supported yet.

## Supported environments

| Environment | Status |
|---|---|
| Apple Silicon macOS (Docker Desktop) | tested (Phase 1) |
| Intel macOS, Linux, Windows + WSL2 | not tested |
| Linux server, private access over an SSH tunnel | interim guide: [docs/install-linux-server.md](docs/install-linux-server.md) |
| Linux server reachable from the network (HTTPS, domain) | not supported yet (Phase 9) |

## Local stack

Requirements: Docker with Compose v2.24+, `uv`, and `openssl`.

```bash
./scripts/dev-init.sh      # creates .env (random DB password) and data/secrets/master.key
docker compose --env-file .env -f deploy/compose.yaml -f deploy/compose.dev.yaml up -d --build --wait
docker compose --env-file .env -f deploy/compose.yaml -f deploy/compose.dev.yaml logs api | grep "SETUP REQUIRED"
open http://localhost:8080
```

Services: `postgres` (pgvector, internal network; dev publishes 127.0.0.1:55432),
`migrate` (one-shot Alembic upgrade), `api` (FastAPI, uid 10001, read-only rootfs),
`worker` (same image, `python -m simai worker`: runs agent runs, background jobs and
the leader-locked scheduler; no ports, uid 10001, read-only rootfs), and `web` (Caddy
serving the SPA and proxying `/api`, uid 65534, published on 127.0.0.1:8080 only).

**The worker is required.** Since Phase 4 the API only queues runs; without a running
`worker` service chat replies and automations stay queued. You can run more than one
worker: jobs are claimed with `SKIP LOCKED` and only one scheduler is active at a time.

**Back up `data/secrets/master.key`.** Without it, stored credentials cannot be decrypted.
The containers run as uid 10001 and refuse a key file that group or others can read, so
on a Linux host the file must be `0600` and owned by that uid
(`sudo chown 10001:10001 data/secrets/master.key`; `dev-init.sh` does this). Docker
Desktop on macOS maps ownership, so nothing is needed there.

Stop with `... down`; `... down -v` also deletes the database volume.

## Frontend hot reload (optional)

With the stack running: `cd web && npm run dev` serves on http://127.0.0.1:5173 and
proxies `/api` to the stack on :8080.

## Model providers and budgets (Phase 2)

Set these in `.env` (gitignored, `chmod 600`). Never put keys in code or commits.

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | empty | Enables `anthropic:*` models. |
| `SIMAI_OPENAI_COMPAT_BASE_URL` | dev: `http://host.docker.internal:11434/v1` | OpenAI-compatible server (Ollama). |
| `SIMAI_DEFAULT_CHAT_MODEL` | `anthropic:claude-opus-5-5` | Used until the owner picks a model in onboarding. |
| `SIMAI_CHAT_FALLBACK_MODELS` | empty | Comma-separated model ids tried after the chosen one. |
| `SIMAI_DAILY_COST_LIMIT_USD` | `2.00` | Hard stop per UTC day (estimated cost). |
| `SIMAI_RUN_MAX_COST_USD` | `0.50` | Hard stop per run. |
| `SIMAI_RUN_MAX_ITERATIONS` | `8` | Model calls per run. |
| `SIMAI_EMERGENCY_STOP` | `false` | `true` denies every tool call and hides all tools. |
| `SIMAI_EMBEDDING_MODEL` | `openai_compat:bge-m3` | Memory embeddings via the OpenAI-compatible server (`ollama pull bge-m3`). Empty = keyword search only. |
| `SIMAI_EMBEDDING_DIMS` | `1024` | Must match the embedding model. |

Restart the `api` and `worker` services after changing them. Prices used for the cost
estimate are in `backend/src/simai/llm/catalog.toml` (with their source); provider
invoices are authoritative.

## Worker and proactive engine (Phase 4)

| Variable | Default | Meaning |
|---|---|---|
| `SIMAI_WORKER_CONCURRENCY` | `4` | Jobs one worker runs at the same time. |
| `SIMAI_JOB_LEASE_SECONDS` | `60` | How long a crashed worker's job stays claimed before another worker resumes it. |
| `SIMAI_PROACTIVE_MAX_RUNS_PER_DAY` | `20` | Automation agent runs per owner per rolling 24 h (on top of the daily cost limit). |
| `SIMAI_SCHEDULE_CATCHUP_SECONDS` | `3600` | After downtime, a missed schedule still fires once if it was due within this window. |
| `SIMAI_EMBEDDED_WORKER` | `false` | Run the worker inside the API process (single-process setups and tests only). |

Restarting or killing the worker does not lose runs: an interrupted run is resumed by
the next worker (after the lease expires) and tool calls that were mid-flight are
marked `uncertain`, never repeated. Stop the worker gracefully with `docker compose
stop worker` (30 s grace period).

## Google Calendar (Phase 5)

Optional. Without these the Connections page says the integration is not configured.
Setup: [docs/integrations/google.md](docs/integrations/google.md).

| Variable | Default | Meaning |
|---|---|---|
| `SIMAI_GOOGLE_CLIENT_ID` | empty | Your OAuth client ID (Web application). |
| `SIMAI_GOOGLE_CLIENT_SECRET` | empty | Its secret. `.env` only; never in git. |
| `SIMAI_INTEGRATION_HEALTH_HOURS` | `6` | How often the worker checks (refreshes) each connection. |
| `SIMAI_GOOGLE_*_URL` | Google's endpoints | Test/E2E overrides only; must be https in production. |

The redirect URI registered at Google must be `SIMAI_PUBLIC_URL` +
`/api/integrations/google/callback`.

## Account security (Phase 7)

Second factors are set up on the **Security** page (TOTP, passkeys, recovery codes,
sessions, password). See ADR-0020.

| Variable | Default | Meaning |
|---|---|---|
| `SIMAI_REAUTH_WINDOW_MINUTES` | `10` | How recent a sign-in or step-up must be for sensitive account changes. |
| `SIMAI_TRUSTED_PROXIES` | `127.0.0.1` | Addresses whose `X-Forwarded-For` uvicorn trusts. Compose sets `*` (the API port is never published; Caddy overwrites the header). |

- Passkeys are bound to the host of `SIMAI_PUBLIC_URL`. Changing the host makes them
  unusable; TOTP and recovery codes keep working.
- TOTP needs the master key (the secret is sealed in the vault).
- Locked out (device and recovery codes lost):
  `docker compose exec api python -m simai reset-mfa --email you@example.com`
  removes every second factor and signs all sessions out. The action is audited.
- With HTTPS and no second factor, every page shows a banner until one is added.

## Retention (Phase 7)

The worker runs a retention pass once a day (and soon after it starts). Rules and
defaults are listed in [PRIVACY.md](PRIVACY.md#retention-defaults-configurable).

| Variable | Default | Meaning |
|---|---|---|
| `SIMAI_AUDIT_RETENTION_DAYS` | `180` | Audit entries older than this are deleted (minimum 30; the database refuses younger ones). |
| `SIMAI_RUN_CONTENT_RETENTION_DAYS` | `30` | Transcripts, tool parameters/results and approval previews of finished runs. |
| `SIMAI_RUN_RETENTION_DAYS` | `400` | Run records and the usage ledger (cost report history). |
| `SIMAI_SESSION_RETENTION_DAYS` | `30` | Ended sign-in sessions. |
| `SIMAI_RETENTION_INTERVAL_SECONDS` | `86400` | How often the pass runs. |

The same pass verifies the audit hash chain; if it is broken the owner gets a
high-priority notification. Purged audit entries leave a checkpoint (`audit_checkpoints`,
itself append-only), and verification starts from it.

## Resources and connection pool (Phase 7)

Measured with `scripts/loadtest.sh` (docs/performance/phase-7-load.md). One owner with a
few devices is far below these numbers; they are what the defaults survive.

| Variable | Default | Meaning |
|---|---|---|
| `SIMAI_WORKER_CONCURRENCY` | `4` | Runs and other jobs executed at once (1–20). Throughput is bound by this and the model's speed, not CPU. |
| `SIMAI_DB_POOL_SIZE` | `5` | Base connections per process. The worker adds 3 per concurrent job. |
| `SIMAI_DB_MAX_OVERFLOW` | `10` | Extra connections under bursts. |
| `SIMAI_DB_POOL_TIMEOUT_SECONDS` | `30` | How long a request waits for a connection before failing. |

Worst case connections: API `pool + overflow` (15) plus worker `pool + 3 × concurrency +
overflow` (27 at the default, 75 at 20). Keep the sum under PostgreSQL's
`max_connections` (100).

Suggested limits for `compose.prod` (Phase 9), from the measured peaks with headroom:
api 512 MiB / 1 CPU, worker 512 MiB / 1 CPU, postgres 1 GiB / 1 CPU, web (Caddy)
128 MiB / 0.5 CPU. Measured peaks under the full load test: api 159 MiB, worker 142 MiB,
postgres 121 MiB, web 71 MiB.
