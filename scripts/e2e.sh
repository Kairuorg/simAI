#!/usr/bin/env bash
# End-to-end test against an isolated, throwaway Compose project (simai-e2e).
# Uses its own database volume, ports and master key; removes everything afterwards.
set -euo pipefail
cd "$(dirname "$0")/.."

export COMPOSE_PROJECT_NAME=simai-e2e
export SIMAI_WEB_PORT=18080 SIMAI_DB_PORT=55433
export SIMAI_PUBLIC_URL="http://localhost:${SIMAI_WEB_PORT}"
export POSTGRES_PASSWORD="$(openssl rand -hex 24)"
workdir="$(mktemp -d)"
export SIMAI_MASTER_KEY_PATH="${workdir}/master.key"
(cd backend && PYTHONPATH=src uv run --quiet python -m simai gen-master-key) > "${SIMAI_MASTER_KEY_PATH}"
chmod 600 "${SIMAI_MASTER_KEY_PATH}"

# Model provider: a deterministic local stub (backend/tests/support/llm_stub.py).
# E2E never uses a real provider or a paid API key.
export ANTHROPIC_API_KEY=""
stub_port="${SIMAI_E2E_STUB_PORT:-18434}"
export SIMAI_OPENAI_COMPAT_BASE_URL="http://host.docker.internal:${stub_port}/v1"
export SIMAI_DEFAULT_CHAT_MODEL="openai_compat:qwen3.5:4b"
(cd backend && exec uv run --quiet python tests/support/llm_stub.py "${stub_port}") &
stub_pid=$!

dc() { docker compose -f deploy/compose.yaml -f deploy/compose.dev.yaml "$@"; }
cleanup() {
  kill "${stub_pid}" >/dev/null 2>&1 || true
  pkill -f "tests/support/llm_stub.py ${stub_port}" >/dev/null 2>&1 || true
  dc down -v --remove-orphans >/dev/null 2>&1 || true
  rm -rf "${workdir}"
}
trap cleanup EXIT

dc up -d --build --wait
code="$(dc logs api 2>/dev/null | grep -oE '[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}' | tail -1)"
[[ -n "${code}" ]] || { echo "setup code not found in api logs" >&2; exit 1; }

cd web
SIMAI_SETUP_CODE="${code}" SIMAI_E2E_BASE_URL="${SIMAI_PUBLIC_URL}" npx playwright test "$@"
