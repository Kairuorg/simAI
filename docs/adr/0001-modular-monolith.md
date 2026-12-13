# ADR-0001: Modular monolith, single Python package

Status: Proposed (2026-12-13)

## Context
The specification lists about 20 logical modules and asks that they be separable
later without building microservices now. The suggested layout gave each module its
own package under `packages/`.

## Decision
One Python distribution, `simai`, with one subpackage per module. Boundaries are
enforced by `import-linter` contracts in CI: each module exposes a public `service.py`
/ `schemas.py`, and its internals are private. Modules never access each other's
tables. One Docker image runs as `api`, `worker` or `scheduler`.

## Consequences
+ Simple builds, imports and versioning; one lockfile; fast refactors.
+ Boundaries are still checked mechanically.
− Boundary discipline relies on CI contracts, not packaging. Splitting a module out
  later means adding a transport (HTTP/queue) behind its existing interface.

## Alternatives
uv workspace with ~15 packages (more ceremony, no real isolation); microservices
(rejected for MVP).
