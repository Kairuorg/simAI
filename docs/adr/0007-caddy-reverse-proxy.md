# ADR-0007: Caddy as reverse proxy

Status: Accepted (2026-12-14)

## Decision
Caddy serves the static SPA, proxies `/api` to FastAPI, terminates TLS with automatic
certificates, and sets security headers (HSTS, CSP, frame-ancestors, referrer policy).

## Alternatives
Traefik (label-driven, more moving parts); nginx + certbot (more manual config).
