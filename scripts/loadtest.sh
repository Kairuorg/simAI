#!/usr/bin/env bash
# Load and latency measurements against an isolated, throwaway Compose project
# (simai-load) with the stub model: no paid API, no real accounts, synthetic data only.
# Removes everything afterwards. Results: docs/performance/results/<date>/.
#
#   ./scripts/loadtest.sh            # full run (about 10 minutes)
#   ./scripts/loadtest.sh --quick    # smoke run
#
# Stub model timing (tune to resemble a hosted model): SIMAI_STUB_TTFT_MS (default 400),
# SIMAI_STUB_CHUNK_MS (default 25), SIMAI_STUB_REPLY_WORDS (default 80).
set -euo pipefail
cd "$(dirname "$0")/.."

export COMPOSE_PROJECT_NAME=simai-load
export SIMAI_WEB_PORT="${SIMAI_LOAD_WEB_PORT:-18090}" SIMAI_DB_PORT="${SIMAI_LOAD_DB_PORT:-55436}"
export SIMAI_PUBLIC_URL="http://localhost:${SIMAI_WEB_PORT}"
export POSTGRES_PASSWORD="$(openssl rand -hex 24)"
workdir="$(mktemp -d)"
export SIMAI_MASTER_KEY_PATH="${workdir}/master.key"
(cd backend && PYTHONPATH=src uv run --quiet python -m simai gen-master-key) > "${SIMAI_MASTER_KEY_PATH}"
chmod 600 "${SIMAI_MASTER_KEY_PATH}"
# The containers run as uid 10001 and the key must stay 0600, so on Linux the file has to
# belong to that uid (Docker Desktop on macOS maps file ownership, so nothing to do there).
if [[ "$(uname -s)" == "Linux" ]]; then sudo chown 10001:10001 "${SIMAI_MASTER_KEY_PATH}"; fi

export ANTHROPIC_API_KEY=""
stub_port="${SIMAI_LOAD_STUB_PORT:-18444}"
export SIMAI_OPENAI_COMPAT_BASE_URL="http://host.docker.internal:${stub_port}/v1"
export SIMAI_DEFAULT_CHAT_MODEL="openai_compat:qwen3.5:4b"
export SIMAI_STUB_TTFT_MS="${SIMAI_STUB_TTFT_MS:-400}"
export SIMAI_STUB_CHUNK_MS="${SIMAI_STUB_CHUNK_MS:-25}"
export SIMAI_STUB_REPLY_WORDS="${SIMAI_STUB_REPLY_WORDS:-80}"
# Defaults unless overridden: the measurement is of the shipped configuration.
export SIMAI_WORKER_CONCURRENCY="${SIMAI_WORKER_CONCURRENCY:-4}"
(cd backend && exec uv run --quiet python tests/support/llm_stub.py "${stub_port}") &
stub_pid=$!

out="docs/performance/results/$(date +%Y-%m-%d)${SIMAI_LOAD_TAG:+-${SIMAI_LOAD_TAG}}"
mkdir -p "${out}"

dc() { docker compose -f deploy/compose.yaml -f deploy/compose.dev.yaml "$@"; }
stats_pid=""
activity_pid=""
cleanup() {
  [[ -n "${stats_pid}" ]] && kill "${stats_pid}" >/dev/null 2>&1 || true
  [[ -n "${activity_pid}" ]] && kill "${activity_pid}" >/dev/null 2>&1 || true
  kill "${stub_pid}" >/dev/null 2>&1 || true
  pkill -f "tests/support/llm_stub.py ${stub_port}" >/dev/null 2>&1 || true
  dc down -v --remove-orphans >/dev/null 2>&1 || true
  rm -rf "${workdir}"
}
trap cleanup EXIT

dc up -d --build --wait || { dc logs migrate api worker 2>&1 | tail -60 >&2; exit 1; }
code="$(dc logs api 2>/dev/null | grep -oE '[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}' | tail -1)"
[[ -n "${code}" ]] || { echo "setup code not found in api logs" >&2; exit 1; }

sql() { dc exec -T postgres psql -U simai -d simai -At -F $'\t' -c "$1"; }
sizes() {
  sql "SELECT relname, pg_total_relation_size(relid), n_live_tup FROM pg_stat_user_tables ORDER BY 2 DESC"
}
sql "SELECT pg_database_size('simai')" > "${out}/db-size-before.txt"
sizes > "${out}/tables-before.tsv"

# Container CPU and memory every 2 seconds while the scenarios run.
(
  while true; do
    docker stats --no-stream --format '{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}' \
      $(dc ps -q) 2>/dev/null | sed "s/^/$(date +%s)\t/"
    sleep 2
  done
) > "${out}/docker-stats.tsv" &
stats_pid=$!
# What database sessions wait on (locks, client, I/O), every second.
(
  while true; do
    sql "SELECT extract(epoch from now())::int, state, coalesce(wait_event_type,'-'),
           coalesce(wait_event,'-'), left(regexp_replace(query, '\s+', ' ', 'g'), 80), count(*)
         FROM pg_stat_activity WHERE datname = 'simai' AND pid <> pg_backend_pid()
         GROUP BY 1, 2, 3, 4, 5" 2>/dev/null
    sleep 1
  done
) > "${out}/pg-activity.tsv" &
activity_pid=$!

(cd backend && uv run --quiet python tools/loadtest.py \
  --base-url "${SIMAI_PUBLIC_URL}" --setup-code "${code}" --out "../${out}/result.json" "$@")

kill "${stats_pid}" "${activity_pid}" >/dev/null 2>&1 || true
stats_pid=""
activity_pid=""
sql "SELECT pg_database_size('simai')" > "${out}/db-size-after.txt"
sizes > "${out}/tables-after.tsv"
sql "SELECT count(*) FROM runs" > "${out}/runs.txt"
dc logs api worker 2>&1 | grep -ciE '"level": ?"error"|Traceback|QueuePool limit' > "${out}/log-errors.txt" || true
echo "results in ${out}" >&2
