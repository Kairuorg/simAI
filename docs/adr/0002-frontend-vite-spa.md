# ADR-0002: Vite + React SPA instead of Next.js

Status: Accepted (2026-12-14)

## Context
The UI is an authenticated, single-user dashboard and PWA. SSR and SEO add nothing to
it. Next.js would add a production Node.js server (RAM, another runtime to patch).
Next.js and React Server Components had several critical vulnerabilities in 2025–2026
(e.g. a middleware authorization bypass, RSC-related RCE, and a critical fix in the
August 2026 security release).

## Decision
Vite + React + TypeScript (strict), Tailwind CSS, shadcn/ui, TanStack Router and Query,
vite-plugin-pwa, and i18n (Turkish default, English). It is built to static files and
served by Caddy. All secrets and provider calls stay in the FastAPI backend, which
the SPA calls with a cookie session.

## Consequences
+ No Node runtime in production; smaller attack surface; simpler deployment.
+ shadcn/ui and Tailwind work unchanged.
− No server components; all data comes through the API, which is intended anyway.

## Alternatives
Next.js 16 (static export would lose most of its value); SvelteKit (smaller ecosystem
for shadcn-style components).
