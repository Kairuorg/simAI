# Phase 1 Report — Foundation

Date: 2026-12-14 · Status: complete locally; **CI has not run yet** (no remote exists).
Awaiting owner approval for Phase 2.

## Delivered and verified

| Item | Evidence |
|---|---|
| Independent repo, home-repo exclude | `git rev-parse --show-toplevel` = repo; `Desktop/simAI/` in `~/.git/info/exclude` |
| ADR-0001…0010 accepted; ADR-0011 added | `docs/adr/` |
| Backend package (`core`, `auth`, `vault`, `api`) | ruff, pyright (strict on `src/`), import-linter: 2/2 contracts kept |
| PostgreSQL 18 + pgvector, Alembic migration 0001 | migration applied in Compose and in tests; `alembic check` test passes |
| Setup code → owner account; login/logout; sessions; CSRF; rate limit | 24 API integration tests + 4 Playwright E2E tests |
| Encrypted vault (AES-256-GCM, AAD-bound, key rotation) | 11 unit + 5 integration tests (backend only, no API yet) |
| JSON logging with secret redaction | 10 unit tests |
| Vite + React SPA: setup, login, Today placeholder, tr/en, light/dark | vitest 6 tests, E2E, no CSP violations in the browser |
| Docker Compose dev stack | `up --wait` → all healthy; api uid 10001, web uid 65534 (nobody), postgres 999; `cap_drop: ALL`, `no-new-privileges`, read-only rootfs (api/web); DB on an internal network |
| Supply chain | uv lock with `exclude-newer` cooldown; npm installed with `--before`; images and Actions pinned by digest/SHA; Dependabot cooldown 14 days |
| Security scans | gitleaks (git mode) clean; zizmor clean; pip-audit: no known vulns; npm audit: 0 (one low-severity minimatch advisory fixed) |
| License checks | Python runtime 35 dists, npm production 20 packages: none denied, none unknown |

## Not done / deferred

- **CI has never executed** — the workflow file is written and linted (zizmor), but there is
  no GitHub remote. It will run only after the owner approves creating a remote.
- arm64 vs amd64: images were built and run on arm64 (Mac) only; the multi-arch buildx job is deferred to Phase 9.
- Python 3.14 compatibility not yet tested (planned CI matrix).
- PWA service worker not added (only a web manifest). Planned with notifications (Phase 6) and validation (Phase 9).
- Assistant name and model-provider onboarding steps → Phase 2 (they need the gateway).
- GitHub issue/PR templates, CONTRIBUTING, CODE_OF_CONDUCT → Phase 8.
- The Docker Desktop on the dev Mac is still the old version (Engine 25.0.2) — owner action.

## Decisions made during Phase 1

- PostgreSQL **18** (pgvector image) rather than 17.
- ADR-0011: session auth, one-time setup code, two-layer CSRF, bind guard.
- Hand-written Alembic migrations, with a test that fails when models drift.
- Integration tests fail (not skip) without a database, and only run against `*_test` databases.
- A dev Vite proxy that presents the configured Origin (dev-only convenience).
- shadcn/ui-style components are written in-repo (Button, Field) instead of running
  the shadcn CLI. This keeps the dependency surface small.

## Security assessment

- Controls in place: see the table above and ADR-0011.
- Residual risks:
  - The setup code is visible to anyone with log access until setup completes.
  - The rate limiter is in-process; a single API process is required.
  - Non-browser clients must send an Origin header.
  - The DB role is the Postgres superuser in dev (it is needed for `CREATE EXTENSION`).
    A least-privilege app role is planned for Phase 9.
  - The local `.env` holds the DB password in plaintext. It is gitignored and has mode 600.

## Technical debt

1. App DB role separation (owner vs runtime role; audit log append-only grants) — Phase 2/9.
2. Postgres-backed rate limiting before more than one API process — Phase 4.
3. `uv run` occasionally re-creates the editable `.pth` with the macOS hidden flag;
   this is mitigated by `pythonpath`/`PYTHONPATH`.
4. Today page status list is static text.

## Resource usage (measured, idle, dev stack on M1 Pro)

| Container | Memory | CPU |
|---|---|---|
| postgres | ~90 MiB | ~3 % (startup) |
| api | ~65 MiB | <1 % |
| web (Caddy) | ~14 MiB | 0 % |

Images: backend 384 MB, web 63 MB. DB volume: 75 MB. No model tokens and no cost (no LLM yet).

## Reproduce

```bash
cd ~/Desktop/simAI
export PATH=/opt/homebrew/opt/node/bin:$PATH
./scripts/dev-init.sh
docker compose --env-file .env -f deploy/compose.yaml -f deploy/compose.dev.yaml up -d --build --wait
(cd backend && uv run ruff check src tests tools && uv run pyright && PYTHONPATH=src uv run lint-imports \
  && SIMAI_TEST_DATABASE_URL="postgresql+asyncpg://simai:$(grep ^POSTGRES_PASSWORD ../.env | cut -d= -f2)@127.0.0.1:55432/simai_test" uv run pytest -q)
(cd web && npm ci && npm run lint && npm run typecheck && npm test && npm run build)
./scripts/e2e.sh
docker run --rm -v "$PWD:/repo:ro" ghcr.io/gitleaks/gitleaks:v8.30.1 git /repo --no-banner --log-opts=--all
```

## Next phase: Phase 2 — Agent runtime

Scope: model gateway (Anthropic + OpenAI-compatible/Ollama adapters, capability
registry, timeouts, retries, fallback, usage ledger), harness (run state machine,
budgets, checkpoints), tool registry and ToolExecutor with the policy engine,
parameter-bound approvals, audit log, SSE chat, and onboarding (assistant name + model provider).

Risks: streaming and tool-call differences between providers; small local models
being weak at tool use; harness complexity.

Acceptance: runtime failure scenarios covered by tests with a fake provider; a
real chat via local Ollama; approval reject/expire/param-change tests; hard stop on
budget exceed; audit records for every model and tool call.

Needed from the owner: which cloud provider key (if any) to use for manual
testing (an Anthropic or OpenAI key, or Ollama only).
