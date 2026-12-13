# Deployment

Status: **local development only (Phase 1).** Production deployment (HTTPS, backups,
VPS hardening) is Phase 9 and is not supported yet.

## Supported environments

| Environment | Status |
|---|---|
| Apple Silicon macOS (Docker Desktop) | tested (Phase 1) |
| Intel macOS, Linux, Windows + WSL2 | not tested |
| Remote Linux VPS | not supported yet (Phase 9) |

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
and `web` (Caddy serving the SPA and proxying `/api`, uid 65534, published on
127.0.0.1:8080 only).

**Back up `data/secrets/master.key`.** Without it, stored credentials cannot be decrypted.

Stop with `... down`; `... down -v` also deletes the database volume.

## Frontend hot reload (optional)

With the stack running: `cd web && npm run dev` serves on http://127.0.0.1:5173 and
proxies `/api` to the stack on :8080.
