# ADR-0020: Second factors, step-up and passkey-bound approvals (Phase 7)

Status: Accepted (2026-12-15, owner approved the Phase 7 plan and its new dependencies)

## Context
SimAI had a single password-protected account (ADR-0011). Before it is reachable from
the internet (Phase 9), and before companion devices approve actions (C3), the owner
needs a second factor, a way to prove "it is still me" for sensitive changes, and a way
to recover from a lost device. THREAT_MODEL T1 (account takeover) and T14 (privilege
escalation) list these as Phase 7 work.

## Decision
1. **A new module `simai.mfa`**, on the same layer as `simai.audit` (above `auth` and
   `vault`, which may not import each other). The API layer records the audit events,
   because `auth` may not import `audit`.
2. **TOTP** (RFC 6238, SHA-1, 6 digits, 30 s) with `cryptography`'s TOTP class. One
   authenticator per owner; the secret is sealed in the vault (`kind="totp"`); ±1 step;
   the last accepted step is stored, so a code is never accepted twice. The QR code is
   an SVG data URI made by **segno** (pure Python), allowed by the CSP (`img-src data:`).
3. **Passkeys** (WebAuthn) with **py_webauthn** (Duo Labs) for CBOR/COSE parsing and
   signature checks: RP ID = host of `SIMAI_PUBLIC_URL`, origin = public origin,
   attestation `none`, resident keys and **user verification required** (so a passkey
   alone is two factors and may sign in without the password), signature counter
   checked. The browser side uses `navigator.credentials` directly, no npm package.
4. **Recovery codes**: 10 single-use codes, 12 characters, SHA-256 digests only; created
   with the first factor, replaced on request, deleted when the last factor goes.
5. **Login**: a right password returns a `login` challenge (5 min, single-use, 5
   attempts, digest only) instead of a session when a factor exists. Second-factor
   guesses are rate-limited per IP **and per account** (whoever reaches this step has
   the password and may use many addresses).
6. **Step-up**: `sessions.reauth_at` is set at sign-in and by `/api/security/reauth`.
   Changing factors, recovery codes, the password or the approval setting needs it
   within `SIMAI_REAUTH_WINDOW_MINUTES` (10). With a factor, only a factor counts
   (TOTP or passkey); without one, the password does. The plan called the column
   `mfa_at`; `reauth_at` is used because it also covers the password case.
7. **Factor or password changes sign every other session out**; sessions can be listed
   and closed one by one or all at once.
8. **Passkey for risky approvals** (setting, default off): approving an
   `external_comm`, `destructive`, `financial` or `privileged` action also needs a
   passkey assertion whose challenge row stores the approval id and its `action_hash`.
   A proof made for another approval, or for the same approval after its action
   changed, is refused. This is authentication of the owner at the API, not an
   authorization decision; the policy engine is unchanged. Rejecting never needs it.
9. **Lock-out recovery**: `python -m simai reset-mfa --email …` removes all factors and
   signs every session out (audited as `auth.mfa_reset`). Whoever can run it already
   controls the server, the same root of trust as the setup code.
10. **Prod nudge**: with `https` (secure cookies) and no factor, every page shows a
    banner linking to the Security page. Making a factor mandatory before going public
    is an owner decision for Phase 9.

## Dependencies
`webauthn` 3.0.1 (BSD-3) with `cbor2` (MIT), `pyOpenSSL` (Apache-2.0), `pyasn1` and
`pyasn1-modules` (BSD-2); `segno` 1.6.6 (BSD-3). All older than the uv cooldown date;
pip-audit clean. Hand-writing WebAuthn's CBOR/COSE/signature handling would be
security-sensitive code with no benefit (same reasoning as `defusedxml`).

## Consequences
- Migration 0013: `mfa_totp`, `mfa_recovery_codes`, `webauthn_credentials`,
  `mfa_challenges`, `security_settings`, `sessions.reauth_at`.
- Tests: RFC 6238 vectors; a software authenticator that makes real P-256 signatures
  (wrong origin, wrong RP ID, no UV, cloned counter, unknown key, replayed challenge are
  refused); step-up; per-account limits; the IDOR sweep covers the new id routes; E2E
  uses Chromium's virtual authenticator.
- Changing `SIMAI_PUBLIC_URL`'s host invalidates registered passkeys (WebAuthn binds
  them to the RP ID); TOTP and recovery codes still work.
- Workflow review decisions (`/api/workflow-runs/{id}/decision`) do not ask for a
  passkey: they only approve drafts kept inside SimAI.
