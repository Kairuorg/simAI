# ADR-0009: Policy enforcement at the tool-execution boundary + taint tracking

Status: Accepted (2026-12-14)

## Decision
- All tool calls pass through `ToolExecutor`, which calls the deterministic
  `policy.evaluate()` → allow, require_approval or deny. Deny by default. There is
  no other code path to integrations.
- Approvals are bound to `action_hash` (tool, schema hash, canonical params). They
  are single-use and expire.
- A run is marked *tainted* once untrusted content enters its context. Tainted runs
  must get approval for `external_comm` and `sensitive_read`, cannot reach hosts
  that came from untrusted content, and can write memory only as pending.

## Rationale
Prompt-level defences against injection are bypassable. Structural limits on what a
compromised model can do are not, provided they are enforced outside the model.
See THREAT_MODEL.md T1–T5.
