#!/usr/bin/env bash
# Creates local development secrets. Safe to re-run: never overwrites existing files.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077

if [[ ! -f .env ]]; then
  pw="$(openssl rand -hex 24)"
  sed "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=${pw}/" .env.example > .env
  echo "created .env"
else
  echo ".env exists, leaving it unchanged"
fi

mkdir -p data/secrets
if [[ ! -f data/secrets/master.key ]]; then
  (cd backend && PYTHONPATH=src uv run --quiet python -m simai gen-master-key) > data/secrets/master.key
  chmod 600 data/secrets/master.key
  echo "created data/secrets/master.key (back it up: without it stored secrets are unrecoverable)"
else
  echo "data/secrets/master.key exists, leaving it unchanged"
fi
