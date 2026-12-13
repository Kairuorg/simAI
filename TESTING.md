# Testing

All commands run from the repository root unless noted. The macOS dev setup needs
Node 24 first on `PATH` (e.g. `export PATH=/opt/homebrew/opt/node/bin:$PATH`).

## Backend (`backend/`)

```bash
cd backend
uv sync --frozen
uv run ruff format --check src tests && uv run ruff check src tests
uv run pyright                       # strict on src/
PYTHONPATH=src uv run lint-imports   # module boundary contracts
uv run pytest -q tests/unit          # no external services
# integration tests need PostgreSQL (dev stack publishes it on 127.0.0.1:55432):
SIMAI_TEST_DATABASE_URL="postgresql+asyncpg://simai:$(grep ^POSTGRES_PASSWORD ../.env | cut -d= -f2)@127.0.0.1:55432/simai_test" \
  uv run pytest -q
```

- Integration tests **fail** (they do not skip) when `SIMAI_TEST_DATABASE_URL` is missing.
  They refuse to run against a database whose name does not end in `_test`, because
  they drop and recreate its `public` schema.
- `tests/integration/test_migrations.py` fails if models change without an Alembic migration.
- Warnings are errors (`filterwarnings = ["error"]`).

## Frontend (`web/`)

```bash
cd web
npm ci
npm run format:check && npm run lint && npm run typecheck && npm test && npm run build
node scripts/check-licenses.mjs
```

## End-to-end

```bash
./scripts/e2e.sh
```

This starts an isolated Compose project (`simai-e2e`: its own DB volume, ports
18080/55433, a temporary master key), reads the one-time setup code from the API log,
runs Playwright (Chromium), and removes everything afterwards.

The model in E2E is a deterministic OpenAI-compatible stub
(`backend/tests/support/llm_stub.py`, port 18434) started by the script. E2E never uses
a real provider; the script clears `ANTHROPIC_API_KEY`.

## Agent runtime tests (Phase 2)

- `backend/tests/fakes.py`: `ScriptedProvider` (scripted model turns, errors, gates for
  cancellation) and test-only tools for each policy category.
- `tests/integration/test_chat_runtime.py`: chat through the HTTP API, SSE replay,
  onboarding, tools, budgets, provider retries/fallback/data-class gate, cancellation,
  recovery, owner scoping.
- `tests/integration/test_approvals.py`: approve, reject, expiry (endpoint and sweeper),
  changed parameters, single use, cancel while waiting, taint, append-only audit.
- `tests/unit/test_llm.py`: catalog, Anthropic and OpenAI-compatible adapters against
  fake HTTP transports (no network).

Real providers are checked manually only (they cost money or need a local model).

## Security checks

```bash
docker run --rm -v "$PWD:/repo:ro" ghcr.io/gitleaks/gitleaks:v8.30.1 git /repo --no-banner --log-opts=--all
uvx zizmor@1.33.1 --persona=regular .github/workflows
(cd web && npm audit)
```

`gitleaks dir` also scans gitignored local files such as `.env`; use `git` mode to
check what is actually committed.

## Known local quirk (macOS)

Python 3.13+ ignores `.pth` files carrying the macOS `hidden` flag, which can break
the editable install (`No module named simai`). pytest and the scripts set
`PYTHONPATH=src`, so they are unaffected. To repair the venv:
`chflags nohidden backend/.venv/lib/python3.13/site-packages/*.pth`.

## Mocks vs real integrations

Test doubles live only under `backend/tests/` and `web/src/**/*.test.ts`. There are
no mock integrations in application code.
