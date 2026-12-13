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

dc() { docker compose -f deploy/compose.yaml -f deploy/compose.dev.yaml "$@"; }
cleanup() { dc down -v --remove-orphans >/dev/null 2>&1 || true; rm -rf "${workdir}"; }
trap cleanup EXIT

dc up -d --build --wait
code="$(dc logs api 2>/dev/null | grep -oE '[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}' | tail -1)"
[[ -n "${code}" ]] || { echo "setup code not found in api logs" >&2; exit 1; }

cd web
SIMAI_SETUP_CODE="${code}" SIMAI_E2E_BASE_URL="${SIMAI_PUBLIC_URL}" npx playwright test "$@"
