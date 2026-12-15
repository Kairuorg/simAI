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
# The containers run as uid 10001 and the key must stay 0600, so on Linux the file has to
# belong to that uid (Docker Desktop on macOS maps file ownership, so nothing to do there).
if [[ "$(uname -s)" == "Linux" ]]; then sudo chown 10001:10001 "${SIMAI_MASTER_KEY_PATH}"; fi

# Model provider: a deterministic local stub (backend/tests/support/llm_stub.py).
# E2E never uses a real provider or a paid API key.
export ANTHROPIC_API_KEY=""
stub_port="${SIMAI_E2E_STUB_PORT:-18434}"
export SIMAI_OPENAI_COMPAT_BASE_URL="http://host.docker.internal:${stub_port}/v1"
export SIMAI_DEFAULT_CHAT_MODEL="openai_compat:qwen3.5:4b"
(cd backend && exec uv run --quiet python tests/support/llm_stub.py "${stub_port}") &
stub_pid=$!

# Google: a local fake (backend/tests/support/google_stub.py) with synthetic events and mail.
# The browser reaches it on localhost; the containers via host.docker.internal.
# E2E never uses a real Google account or the owner's OAuth client.
google_port="${SIMAI_E2E_GOOGLE_PORT:-18435}"
google_host="http://host.docker.internal:${google_port}"
export SIMAI_GOOGLE_CLIENT_ID="fake-client.apps.googleusercontent.com"
export SIMAI_GOOGLE_CLIENT_SECRET="fake-client-secret"
export SIMAI_GOOGLE_AUTH_URL="http://localhost:${google_port}/o/oauth2/v2/auth"
export SIMAI_GOOGLE_TOKEN_URL="${google_host}/token"
export SIMAI_GOOGLE_REVOKE_URL="${google_host}/revoke"
export SIMAI_GOOGLE_USERINFO_URL="${google_host}/v1/userinfo"
export SIMAI_GOOGLE_CALENDAR_URL="${google_host}/calendar/v3"
export SIMAI_GOOGLE_GMAIL_URL="${google_host}/gmail/v1"
(cd backend && exec uv run --quiet python tests/support/google_stub.py "${google_port}") &
google_pid=$!

# Web Push: a local fake push service (backend/tests/support/push_stub.py) that checks
# the VAPID signature and decrypts each message. SimAI posts to it from the containers.
push_port="${SIMAI_E2E_PUSH_PORT:-18436}"
export SIMAI_WEBPUSH_ENDPOINT_HOSTS="host.docker.internal"
export SIMAI_WEBPUSH_ALLOW_HTTP=true
export SIMAI_E2E_PUSH_URL="http://localhost:${push_port}"
(cd backend && exec uv run --quiet python tests/support/push_stub.py "${push_port}" "http://host.docker.internal:${push_port}") &
push_pid=$!

# RSS: a local fake feed host (backend/tests/support/feed_stub.py). From the containers
# it is host.docker.internal, a private address, so the SSRF guard must allow that one
# host explicitly; plain http is allowed for E2E only (refused in prod).
feed_port="${SIMAI_E2E_FEED_PORT:-18437}"
export SIMAI_OUTBOUND_ALLOW_HOSTS="host.docker.internal"
export SIMAI_OUTBOUND_ALLOW_HTTP=true
export SIMAI_E2E_FEED_PORT="${feed_port}"
(cd backend && exec uv run --quiet python tests/support/feed_stub.py "${feed_port}") &
feed_pid=$!

# Remote MCP: a local fake MCP server (backend/tests/support/mcp_stub.py) with synthetic
# tools; reached through the same allow-listed host as the feed stub.
mcp_port="${SIMAI_E2E_MCP_PORT:-18438}"
export SIMAI_E2E_MCP_PORT="${mcp_port}"
(cd backend && exec uv run --quiet python tests/support/mcp_stub.py "${mcp_port}") &
mcp_pid=$!

dc() { docker compose -f deploy/compose.yaml -f deploy/compose.dev.yaml "$@"; }
cleanup() {
  kill "${stub_pid}" "${google_pid}" "${push_pid}" "${feed_pid}" "${mcp_pid}" >/dev/null 2>&1 || true
  pkill -f "tests/support/llm_stub.py ${stub_port}" >/dev/null 2>&1 || true
  pkill -f "tests/support/google_stub.py ${google_port}" >/dev/null 2>&1 || true
  pkill -f "tests/support/push_stub.py ${push_port}" >/dev/null 2>&1 || true
  pkill -f "tests/support/feed_stub.py ${feed_port}" >/dev/null 2>&1 || true
  pkill -f "tests/support/mcp_stub.py ${mcp_port}" >/dev/null 2>&1 || true
  dc down -v --remove-orphans >/dev/null 2>&1 || true
  rm -rf "${workdir}"
}
trap cleanup EXIT

dc up -d --build --wait || { dc logs migrate api worker 2>&1 | tail -60 >&2; exit 1; }
code="$(dc logs api 2>/dev/null | grep -oE '[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}' | tail -1)"
[[ -n "${code}" ]] || { echo "setup code not found in api logs" >&2; exit 1; }

cd web
SIMAI_SETUP_CODE="${code}" SIMAI_E2E_BASE_URL="${SIMAI_PUBLIC_URL}" npx playwright test "$@"
