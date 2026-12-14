# Phase 5 Report — First integration (MVP-α)

Date: 2026-12-14 · Status: complete locally; **CI has not run yet** (no remote exists).
Awaiting owner approval for Phase 6.

## Delivered and verified

| Item | Evidence |
|---|---|
| OAuth framework: authorization code + PKCE (S256), hashed single-use state bound to the owner (10 min), scope and refresh-token checks, callback that always redirects with a coded result | `test_connect_stores_an_encrypted_grant_and_never_exposes_tokens`, `test_callback_rejects_replay_forgery_denial_expiry_and_missing_grants` |
| Tokens encrypted in the vault (`oauth.google`), never in the DB row, audit log, logs or browser | same tests (row + audit checked); manual: api/worker logs searched for token and secret prefixes, 0 hits |
| Refresh under a row lock; `invalid_grant` → `needs_reauth` once → audit + high-priority reconnect notification; reconnect restores `active` | `test_refresh_then_expired_grant_asks_the_owner_to_reconnect`; manual with the real account (below) |
| Calendar API errors: 401 → forced refresh + one retry; rate-limit 403 → transient; other 403 → reconnect | `test_forbidden_and_rate_limited_calendar_answers` |
| Health check every 6 h + manual check; disconnect revokes at Google and deletes secret and row | `test_health_check_and_manual_check_detect_a_revoked_grant`, `test_disconnect_revokes_at_google_and_deletes_the_grant`; manual: `revoked_at_provider: true`, 0 rows/secrets left |
| Google Calendar read-only adapter (today, primary calendar; id, status, title, location, start, end only) behind `CalendarProvider`; chat tool `calendar_list_events` now real, with reconnect messages | `test_calendar_tool_tells_the_model_to_ask_for_a_reconnect`, unit `parse_events`; descriptions/attendees from the fake never reach the model (asserted) |
| **Daily briefing workflow**: automation action → `workflow.run` job → deterministic collection → tool-less tainted run → validated JSON → deterministic rendering → notification + Today card | `test_daily_briefing_full_chain_with_complete_audit_trail`, E2E `workflows.spec.ts` |
| **Complete audit trail**: `automation.created → rule.fired → event.processed → calendar.read → run.created → run.started → model.call → briefing.delivered → run.completed`, ids and counts only | asserted in order in the full-chain test; same sequence observed with the real account; `/api/activity/audit/verify` OK |
| No invented meetings or times: unknown refs, times not in the data, over-long notes and non-JSON answers fall back to the list | `test_invented_items_and_bad_answers_fall_back_to_the_list`, unit validator tests |
| **Token-expiry scenario**: briefing says "reconnect", no model call, reconnect notification | `test_expired_google_grant_gives_a_reconnect_briefing_without_a_model_call`; manual with the real account |
| Model failure, not connected, data-class ceiling below `personal` → list still delivered, no model call where data may not go | `test_model_failure_still_delivers_the_list`, `test_not_connected_and_data_class_ceiling` |
| Idempotent job (a retried job is a no-op); 30-day retention purges snapshot and transcript | `test_retried_job_runs_once_and_old_briefings_are_purged` |
| Per-run output cap and `reasoning="off"` (`reasoning_effort: "none"` only for catalog models marked `reasoning_control`) | `test_reasoning_off_is_sent_only_to_models_that_support_it`; manual (below) |
| UI (tr/en): Connections page, reconnect state, OAuth result messages, Today briefing card, "Daily briefing" automation option, notification kinds; consent URL allow-list | Playwright `workflows.spec.ts` (3 tests), vitest `isSafeConsentUrl` |
| E2E with a local fake Google (consent page on localhost, API via `host.docker.internal`) | `./scripts/e2e.sh` 18 passed |

### Manual check with the owner-approved test account

Throwaway Compose project `simai-manual` (port 18081), the owner's own OAuth client
(from `.env`, never printed), local `qwen3.5:4b` via Ollama, **$0**. Only statuses,
counts and audit action names were read; the briefing text was viewed by the owner only.

1. Connected through Google's real consent flow (unverified-app warning, Testing mode).
2. First briefing: Google returned 1 event, the chain and audit trail were complete,
   but the model spent all 4,096 output tokens on hidden reasoning → `run_truncated`
   → fallback list delivered (correct behaviour, poor result). **Fixed:** per-run
   reasoning off + 2,048-token cap.
3. Second briefing: the model returned the empty JSON template → `invalid_json` →
   fallback. **Fixed:** prompt with a concrete example, "headline is required", weekday
   localised (the model had called Monday "Sunday" in a synthetic probe). Synthetic
   probe against Ollama: valid answers 8/10 before, 15/15 after.
4. Third briefing: `summary: model`, `reason: ok`, 6 s, audit chain OK (39 entries).
5. Owner removed SimAI's access at myaccount.google.com → manual check returned 409,
   status `needs_reauth` (`invalid_grant`), `integration.reauth` notification; a
   briefing in that state had `calendar: reauth`, no model call.
6. Owner reconnected → `active`. Disconnect → 204, `revoked_at_provider: true`, no
   integration, secret or pending state left. Stack and volumes removed.

## Test results (this machine, 2026-12-14)

- **Backend:** ruff and format clean; pyright strict 0 errors; import-linter **3/3**
  contracts kept (new: workflows reach integrations only through the calendar
  interface); **pytest 267 passed, 2 deselected (eval)**; `pytest -m eval`: 2 passed.
- **Migration 0005:** base → head, head → 0004 → head, head → base → head on a scratch
  DB OK; applied to the dev DB (`0004 -> 0005`).
- **Web:** eslint, tsc and prettier clean; **vitest 17 passed**; production build OK.
- **E2E:** **18 passed**.
- **Security:**
  - gitleaks: working tree findings only in the gitignored `.env`; full history clean;
    the real client ID / secret prefix appear in no other file;
  - pip-audit: no known vulnerabilities; npm audit: 0;
  - licenses: 42 runtime Python distributions and 20 npm production packages checked,
    none denied; zizmor: no findings;
  - **no new dependencies** (OAuth and the Google client use the existing `httpx2`).

## Not done / deferred / known limitations

- Only today's events of the **primary** calendar; no other calendars, no multi-day view.
- Briefings are delivered in the app only (Web Push is Phase 6).
- **Testing-mode Google apps expire refresh tokens every 7 days**; the owner reconnects
  with one click after a notification. Production verification is not planned.
- The validator stops invented meetings, times and refs, not every wrong statement:
  a small local model can still misjudge (e.g. claim a goal is finished). The list is
  always rendered from the data, and the text is marked as the assistant's summary.
  No eval set for briefing quality yet (Phase 7).
- The real-account check covered one event and no goals; larger calendars were
  covered only with synthetic data.
- Anthropic was not used in the manual check (cost); the automated tests cover the
  Anthropic route with a scripted provider.
- CI has not run on GitHub (no remote).

## Architecture decisions

ADR-0015. In short:
- OAuth in a reusable `integrations` module; tokens in the vault; state hashed and single use.
- A new `workflows` module on the same layer as `chat` and `proactive`. It is barred
  from Google internals by an import contract.
- The model writes only a headline, notes and a suggestion. Everything factual is
  rendered from data; a validator rejects unknown refs and times.
- Runs can set their own output cap and turn reasoning off; the gateway sends the
  Ollama extension only to models declared to support it.

## Security

- **Least privilege:** read-only calendar scope plus identity; minimal `fields=`;
  missing calendar scope → grant revoked immediately.
- **Untrusted data:** event titles are wrapped in `<untrusted_data>` with closing tags
  neutralised; the briefing run has **no tools** and is tainted; a prompt-injection
  title is tested.
- **CSRF/OAuth:** PKCE + hashed single-use state bound to the owner session; callback
  rejects replay, forgery and foreign sessions; the web app opens only
  `https://accounts.google.com` (or a localhost fake) as consent URL.
- **Secrets:** client secret only in `.env`; tokens encrypted at rest; tokens, e-mail
  and event titles absent from logs and the audit log; production refuses non-https
  Google endpoints. The downloaded `client_secret_*.json` was deleted by the owner.
- **Data flow:** the briefing is not sent to a model whose data-class ceiling is below
  `personal`; with local Ollama no calendar data leaves the machine.
- No new privilege paths: authorization stays in `ToolExecutor`; the workflow calls no tools.

## Technical debt

- Workflows are hand-written code; a general engine (sequential steps, conditions,
  approval steps) is Phase 6.
- `FakeGoogle` (test support) is fairly large because it also serves E2E over HTTP.
- `prompt=consent` on every connect (simplest way to always get a refresh token).
- The reasoning switch is a catalog flag per model; other local models need an entry.

## Resource use (measured, dev stack idle, `docker stats`)

| Service | Memory |
|---|---|
| postgres | 492 MiB |
| api | 125 MiB |
| worker | 112 MiB |
| web (Caddy) | 18 MiB |

LLM cost this phase: **$0** (local Ollama only; automated tests use fake providers).

## Verification commands

```bash
cd backend
uv run ruff check src tests && uv run pyright && PYTHONPATH=src uv run lint-imports
SIMAI_TEST_DATABASE_URL=postgresql+asyncpg://simai:<pw>@127.0.0.1:55432/simai_test uv run pytest -q
cd ../web && npm run lint && npm run typecheck && npm test
cd .. && ./scripts/e2e.sh
docker compose --env-file .env -f deploy/compose.yaml -f deploy/compose.dev.yaml up -d --build --wait
```

Google setup for a real account: [docs/integrations/google.md](integrations/google.md).

## Next phase

Phase 6 — MVP-β: Gmail read-only, quote follow-up workflow (drafts inside SimAI only),
basic workflow engine, Web Push, RSS, remote MCP. **Not started; needs owner approval.**
Note: `gmail.readonly` is a *restricted* scope; whether personal use with your own
client avoids a security assessment is not clear from Google's documentation (Phase 0
risk). An IMAP + app-password alternative should be weighed before starting.
