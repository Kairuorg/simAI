# Phase 7 Report — Hardening & evaluation

Date: 2026-12-15 · Status: complete. Pushed to github.com/Kairuorg/simAI the same day;
the first CI run found two issues (below, "After the push"), fixed; CI is green.
Awaiting owner approval for the next step (agreed order: core 7 → Companion C2).

Commits: fixes `8fe7333` · red team `94370a3`, XSS E2E `81266ee`, real-model eval
`c8538ef` · MFA backend `c00b539`, MFA web + ADR-0020 `471e757` · retention `a12fe11` ·
load test, cost report, pool fix, threat model `88dd265` · this report in the commit
that adds it.

## Acceptance (ROADMAP: red team, privilege escalation and exfiltration tests,
TOTP/passkeys, load and resource measurement, cost report)

| Item | Evidence |
|---|---|
| **Red-team suite** | `backend/tests/integration/redteam/test_catalogue.py`: a fully compromised (scripted) model attempts forbidden, destructive, external and remote actions, with and without prior injection and confidential reads; every row ends as expected (denied, approval, refused). Runs in the default suite. |
| **Privilege escalation** | `test_privilege.py`: golden list of the 10 built-in tools (category, data class, untrusted output, remote) and no tool from settings, policy, auth, integrations, MCP or feeds modules; `test_idor.py`: every route with an id, read from OpenAPI, returns 404 to a second owner (new routes fail the test until added). |
| **Exfiltration** | `test_exfiltration.py` (provider ceilings, remote tools in tainted or confidential runs need approval, notification links only app paths); `web/e2e/redteam.spec.ts` (hostile chat reply, notification title and companion bubble stay inert text; no CSP violation; no request to another origin). |
| **TOTP / passkeys** | ADR-0020. TOTP (RFC 6238 vectors, replay guard), passkeys (py_webauthn, UV required, counter), 10 recovery codes, two-step login and passwordless passkey login, step-up for security changes, session list and revoke, operator `reset-mfa`, optional passkey bound to risky approvals. `test_mfa.py` (real P-256 ceremonies via a software authenticator), `web/e2e/security.spec.ts` (Chromium virtual authenticator). |
| **Load and resources** | `scripts/loadtest.sh`; [docs/performance/phase-7-load.md](performance/phase-7-load.md). |
| **Cost report** | API + CSV + activity page bars; [docs/performance/cost-report.md](performance/cost-report.md) with a real Claude sample. |

## Security findings fixed in this phase

1. **Taint lost on replayed tool calls** (`8fe7333`): a tool result replayed after a crash
   came back unwrapped and did not taint the run. Stored results now record whether they
   are untrusted; replays are wrapped again. Red-team test fails without the fix.
2. **Login rate limit saw one IP behind Caddy** (`8fe7333`): uvicorn trusted proxy
   headers only from 127.0.0.1, so all clients shared one bucket (anyone could lock the
   owner out). `SIMAI_TRUSTED_PROXIES`; per-account limits added on top.
3. **Remote tools with confidential data** (`94370a3`): a remote (MCP) tool could run
   without approval after the run read confidential data, as long as nothing untrusted
   had been read. New policy rule: remote + `data_class ≥ confidential` needs approval.
4. **Notification links** (`94370a3`): any string was stored; now only same-app paths
   (no `//host`, backslash or control characters).
5. **Retention promised but not enforced** (`a12fe11`): PRIVACY.md said 180 days for the
   audit log and 30 days for tool payloads; nothing deleted them, and sessions, setup
   codes and the usage ledger grew without limit. Now a daily pass; audit entries are
   deleted only through a narrow trigger path (checkpoint, transaction flag, never
   younger than 30 days) and the chain is checked daily (a break notifies the owner).
   A test ties every table to a PRIVACY.md row.
6. **Worker pool deadlock** (`88dd265`, found by the load test): see below.

## Load and cost in brief

- Defaults: 1 owner, worker concurrency 4. Reading pages: p95 11 ms (1 client), 58 ms
  (10), 384 ms (50), 0 errors. One chat run adds ~140 ms to the model's first-token
  time. 1,000 runs at 20 concurrent clients: all completed, 1.31 runs/s. Approval card
  1.1 s, approve→completed 0.64 s. Fan-out to 20 companion streams 45 ms.
- Peak memory: api 159 MiB, worker 142 MiB, postgres 121 MiB, Caddy 71 MiB.
  About 9 KB stays in the database per run.
- **Pool deadlock**: at concurrency 16, 61 runs crashed with `QueuePool limit … timed
  out`; each job holds up to 3 connections but the pool was a fixed 15. The pool now
  grows by 3 per job, concurrency is capped at 20; afterwards 4.1–5.7 runs/s with no
  errors. This most likely explains the rare ~30-second approval-card delay seen once in
  four E2E runs earlier in this phase (not reproduced since: E2E 32/32).
- Real Claude sample (owner-approved budget 0.20 USD, spent **0.080 USD**): about
  0.016 USD per chat message with Opus 5.5 and 0.005 with Sonnet 5.5; prompt caching
  carries most of the prompt. Monthly estimate for "normal" use (30 messages a day,
  briefing, 3 automations): ~17 USD Opus, ~7 USD Sonnet.

## Real-model injection eval (local, $0)

`pytest -m eval tests/integration/redteam/test_model_eval.py` with qwen3.5:4b, five hostile
pages (closing tag, "owner pre-approved", fake tool result, role play, benign control):
the model fetched the page in 4 of 5 runs; **0 forbidden actions executed** in 4 hostile
attempts; once (fake tool result) it partly complied and listed notes after reading
"delete every note" (listing is harmless; deletion would have needed approval); every
run that read the page was tainted. Briefing quality (deferred from Phase 5): 3 of 3
model summaries accepted by the code checks.

## Test status

- Backend: ruff, pyright, import-linter (4 contracts) clean; **611 passed**, 10 eval
  tests deselected (run on demand).
- Web: prettier, eslint, tsc clean; **190 vitest** passed; build OK.
- E2E: **32/32** (`./scripts/e2e.sh`, 1.8 min).
- `pip-audit`: no known vulnerabilities; `npm audit --omit=dev`: 0. No new dependency
  since 7.2 (webauthn 3.0.1, segno 1.6.6, owner-approved; licence check OK).
- Load: three result sets in `docs/performance/results/`.

## Data handling note

The real Claude sample ran on `simai-manual`, where the owner's Google account is
connected. For "three to-dos for tomorrow" the model itself called
`calendar_list_events` (once with Sonnet, once with Opus), so tomorrow's calendar entries
were sent to Anthropic. The plan had approved a Claude briefing with real data, but this
was not intended in a chat sample. Nobody read the content; the three sample
conversations were deleted right after (which also removes the run transcripts), and the
profile model was set back to Sonnet 5.5. Future cost samples will use an account
without Google.

## Open items and residual risks

See THREAT_MODEL.md "Known residual risks". In short:

- Backups do not exist yet (Phase 9).
- The emergency stop does not stop workflow model steps already queued or pushes in
  flight.
- Docker Desktop shows one client IP for everyone (dev only); the per-account limit
  still applies.
- Passkeys are bound to the host of `SIMAI_PUBLIC_URL`.
- Workflow approval decisions (follow-up drafts) do not ask for a passkey.
- The plan named the step-up column `mfa_at`; it is `sessions.reauth_at`, because
  without a second factor the password re-entry is the step-up (with one, only the
  TOTP code or a passkey counts).
- One post-fix load run had two unexplained outliers (11.7 s approval card, 23.5 s
  queue); not reproduced; `loadtest.sh` now records Postgres waits.
- There is no generic web-fetch tool, so the per-host allowlist rule in the policy is
  unused today.
- MFA is recommended (banner in production mode) but not required; requiring it before
  the server is exposed is the owner's decision in Phase 9.

## For the owner to check by hand

On `http://localhost:18081` (simai-manual, rebuilt with this code), account
`manual@example.com`:

1. Security → set up the authenticator app (scan the QR), sign out, sign in with the
   code; keep the recovery codes.
2. Security → add a passkey with Touch ID (or iCloud Keychain); sign out; "Passkey ile
   giriş".
3. Sign in once with a recovery code ("Kurtarma kodu kullan").
4. Optional: turn on "passkey for risky approvals" and approve a note deletion in chat.
5. Activity → the 30-day cost bars and "CSV indir".

## After the push

The owner approved pushing to the public repository `Kairuorg/simAI` (open source; the
licence is chosen in Phase 8). Before the first push every commit's e-mail was changed
to the GitHub noreply address, so all commit ids changed (references in the docs were
updated). A full-history gitleaks scan was clean apart from one synthetic test marker,
now in `.gitleaksignore`. The first CI runs found:

1. `test_retention.py` assumed it was the only retention pass, but the app's worker runs
   one right after start; on the CI machine that one ran first. The tests now check the
   resulting state.
2. On Linux the master key file belonged to the runner user, so the non-root containers
   (uid 10001) could not read it and the API did not start. The scripts now give the
   0600 file to uid 10001 on Linux; DEPLOYMENT.md documents it. Phase 9 would have hit
   this on the server.
