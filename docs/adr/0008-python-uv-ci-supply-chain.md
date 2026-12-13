# ADR-0008: Python 3.13 + uv; CI supply-chain hygiene

Status: Accepted (2026-12-14)

## Decision
- Python 3.13 in containers. The CI matrix also tries 3.14 before we consider switching.
- uv for dependency management, with a hashed `uv.lock`.
- CI: ruff, pyright, pytest, import-linter, eslint, prettier, tsc, Playwright,
  gitleaks (including a full-history scan), osv-scanner and/or pip-audit, `npm audit`,
  zizmor (Actions linting), license checks, and Docker buildx builds for amd64 and arm64.
- **All GitHub Actions are pinned to full commit SHAs.** Dependabot has a cooldown
  so brand-new releases are not adopted immediately.
- Trivy is optional. In March 2026 the `aquasecurity/trivy-action` tags and Trivy
  v0.69.4 were compromised (GHSA-69fq-xp46-6x23), so if Trivy is used it must be
  SHA- or digest-pinned.

## Context
The dev Mac has Node 20 (EOL 2026-04-30) and an older Docker Desktop. Node 24 LTS
(or containerised frontend tooling) and a Docker Desktop update are prerequisites
for Phase 1.
