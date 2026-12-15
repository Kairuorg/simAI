# Testing

All commands run from the repository root unless noted. The macOS dev setup needs
Node 24 first on `PATH` (e.g. `export PATH=/opt/homebrew/opt/node/bin:$PATH`).

## Backend (`backend/`)

```bash
cd backend
uv sync --frozen
uv run ruff format --check src tests && uv run ruff check src tests
uv run pyright                       # strict on src/
PYTHONPATH=src uv run lint-imports   # module boundary contracts
uv run pytest -q tests/unit          # no external services
# integration tests need PostgreSQL (dev stack publishes it on 127.0.0.1:55432):
SIMAI_TEST_DATABASE_URL="postgresql+asyncpg://simai:$(grep ^POSTGRES_PASSWORD ../.env | cut -d= -f2)@127.0.0.1:55432/simai_test" \
  uv run pytest -q
```

- Integration tests **fail** (they do not skip) when `SIMAI_TEST_DATABASE_URL` is missing.
  They refuse to run against a database whose name does not end in `_test`, because
  they drop and recreate its `public` schema.
- `tests/integration/test_migrations.py` fails if models change without an Alembic migration.
- Warnings are errors (`filterwarnings = ["error"]`).

## Frontend (`web/`)

```bash
cd web
npm ci
npm run format:check && npm run lint && npm run typecheck && npm test && npm run build
node scripts/check-licenses.mjs
```

## End-to-end

```bash
./scripts/e2e.sh
```

This starts an isolated Compose project (`simai-e2e`: its own DB volume, ports
18080/55433, a temporary master key), reads the one-time setup code from the API log,
runs Playwright (Chromium), and removes everything afterwards.

The model in E2E is a deterministic OpenAI-compatible stub
(`backend/tests/support/llm_stub.py`, port 18434) started by the script. E2E never uses
a real provider; the script clears `ANTHROPIC_API_KEY`. Google is a local fake
(`backend/tests/support/google_stub.py`, port 18435) with synthetic events and a fake
OAuth client: the browser reaches its consent page on `localhost`, the containers reach
its token and Calendar endpoints via `host.docker.internal`.

## Agent runtime tests (Phase 2)

- `backend/tests/fakes.py`: `ScriptedProvider` (scripted model turns, errors, gates for
  cancellation) and test-only tools for each policy category.
- `tests/integration/test_chat_runtime.py`: chat through the HTTP API, SSE replay,
  onboarding, tools, budgets, provider retries/fallback/data-class gate, cancellation,
  recovery, owner scoping.
- `tests/integration/test_approvals.py`: approve, reject, expiry (endpoint and sweeper),
  changed parameters, single use, cancel while waiting, taint, append-only audit.
- `tests/unit/test_llm.py`: catalog, Anthropic and OpenAI-compatible adapters against
  fake HTTP transports (no network).

Real providers are checked manually only (they cost money or need a local model).

## Memory tests (Phase 3)

- `tests/integration/test_memory.py`: golden-set recall@5 (FTS only and hybrid with a
  lexical fake embedder, threshold 0.90), Turkish folding, owner/status/sensitivity/expiry
  filters, embedding failure + backfill, data-class gate for embeddings, duplicates and
  **contradiction detection**, **deletion removes versions and embeddings** (and no
  content in the audit log), memory API, propose → approve → context, tainted proposals,
  suppressions and switches, provider data-class ceilings, conversation deletion.
- `tests/evals/memory_golden.json`: synthetic memories and queries (no real data).
- `tests/fakes.py`: `FakeEmbedder` (hashed word prefixes; not semantic).
- Measurements, not CI gates (deselected by default; need local Ollama with `bge-m3`):

```bash
SIMAI_TEST_DATABASE_URL=... uv run pytest -m eval -s tests/integration/test_memory_eval.py
```

  They print recall@1/3/5 and MRR with real `bge-m3`, and retrieval latency over 5,000
  synthetic memories.

## Proactive tests (Phase 4)

- `tests/integration/test_jobs.py`: enqueue dedupe, `SKIP LOCKED` claims, lease
  expiry → dead letter, backoff, retry/release, advisory locks, run-event replay and
  live delivery, retention, and a **real-process crash test**: a `python -m simai
  worker` subprocess is `SIGKILL`ed mid-run and a second worker resumes the run
  (`run.recovered` once, two attempts, the stream completes).
- `tests/integration/test_chat_runtime.py::test_interrupted_run_resumes_and_never_repeats_the_tool`:
  an interrupted tool call becomes `uncertain` and is not executed again.
- `tests/integration/test_proactive.py`: duplicate event → one job and one firing;
  conditions, cooldown and daily limit (also under concurrency); passive autonomy;
  **quiet hours** (deferred, high priority bypasses); the **full chain** schedule →
  event → rule → agent run with the test-only `FakeCalendar` → notification;
  run-now; approval-needed notification; missed schedules; scheduler leader election;
  goal reminders; API validation; event retention.
- `tests/unit/test_proactive_units.py`: cron parser and DST, quiet-hours maths, rule
  validation, conditions, templates, autonomy ordering.
- `web/e2e/proactive.spec.ts`: autonomy and quiet hours, an automation run executed by
  the separate worker container ending in a notification, goals with reminder rules.

Integration tests run the worker embedded in the API (`SIMAI_EMBEDDED_WORKER`); the
crash test and E2E use separate worker processes.

## Integration and briefing tests (Phase 5)

- `tests/integration/test_integrations.py` (FakeGoogle over `httpx2.MockTransport`):
  connect stores an encrypted grant (PKCE, no token in the DB row or the audit log);
  the callback rejects replay, forgery, denial, expiry, missing scope, missing refresh
  token and a missing session; not-configured; refresh, then an expired grant →
  `needs_reauth` + reconnect notification + reconnect; the calendar tool's reconnect
  message; 403 forbidden vs rate-limited; disconnect revokes at Google; health and
  manual checks.
- `tests/integration/test_briefing.py`: the **full chain** (schedule rule → workflow job
  → calendar + goals → model → notification, `/api/briefings/latest`, the complete
  audit trail in order, injection in an event title neutralised, descriptions and
  attendees never reach the model); invented refs/times and non-JSON answers fall back
  to the list; model failure still delivers the list; the **token-expiry scenario**
  (reconnect line, reconnect notification, no model call); not connected and the
  data-class ceiling; a retried job is a no-op; 30-day purge.
- `tests/unit/test_briefing_units.py`: validator, deterministic rendering (tr/en),
  untrusted-data wrapping, event parsing, PKCE, OAuth config, https-only in production.
- `tests/unit/test_llm.py::test_reasoning_off_is_sent_only_to_models_that_support_it`.
- `web/e2e/workflows.spec.ts`: connect through the (fake) consent flow, a daily briefing
  automation run on the worker shown on Today and in notifications, disconnect.

## Gmail, quote follow-up and e-mail injection tests (Phase 6.2)

- `tests/integration/test_followup.py` (FakeGoogle with synthetic mail): requested scopes
  are read-only; only unanswered quotes (keyword or label, waited long enough, not
  answered, owner not written again) reach review; **no body is read and no model call
  happens before approval**; drafts are validated (an injected link is refused → template),
  quoted parts never reach the model, nothing is ever written to Gmail; follow-up API;
  audit order and counts-only details; a later reply marks a draft answered; rejected
  reviews are not proposed again, expired ones are; no review + non-JSON → templates;
  missing Gmail permission; invalid params; Gmail API disabled, rate limit, 5xx; token
  refresh.
- `tests/integration/test_mail_injection.py`: instructions in a mail (closing the
  untrusted block, fake `<system>`) taint the run; the injected `sensitive_read` waits
  for approval; a financial step is denied; a memory candidate is flagged tainted.
- `tests/security/test_followup_drafts.py`: invented numbers, dates, links and addresses
  are refused; malformed answers; template content; quote-header stripping; search query
  building; business days.
- `web/e2e/workflows.spec.ts`: add the Gmail permission, a follow-up automation, review on
  the run page, the draft on the Follow-ups page, mark it sent.

The real-account check (owner-approved Google test account, local model, throwaway
Compose project) is manual and described in `docs/phase-5-report.md`; automated tests
never call Google.

## Web Push tests (Phase 6.3)

- `tests/unit/test_webpush.py`: the RFC 8291 Appendix A vector (exact bytes), random round
  trips with a fresh salt, bad keys, oversized payloads, VAPID signature check (a forged
  key fails), host allow-list matching.
- `tests/integration/test_push.py` with `tests/support/push_stub.py` (a fake push service
  that verifies VAPID and decrypts every message): key created once and kept in the
  vault; no master key → 503; endpoint allow-list (http, other hosts, metadata IP,
  suffix tricks, credentials) and CSRF; test push; notification push carries id/title/link
  only (never the body); low priority and group updates; quiet hours delay and a read
  notification is not pushed; 410 and repeated failures remove the device; unsubscribe.
- `web/src/lib/push.test.ts`: VAPID key decoding, device labels.
- `web/e2e/push.spec.ts`: turn on, list, test push (decrypted by the fake), turn off.
  `PushManager` is replaced by an init script because headless Chromium cannot reach a
  real push service; delivery to a real browser is checked manually.

## RSS and SSRF tests (Phase 6.4)

- `tests/unit/test_netguard.py`: address classes (private, loopback, link-local/metadata,
  CGNAT, multicast, IPv4-mapped, 6to4, Teredo, NAT64, zone ids); URL syntax; the
  connection goes to the checked IP with the name in Host; DNS rebinding (second answer
  ignored); redirect to a private host or to http refused; redirect limit; gzip bomb cut
  at the size limit after decompression; content type; operator allow-list.
- `tests/unit/test_feed_parser.py`: RSS 2.0 / RSS 1.0 / Atom, HTML and scripts stripped,
  `javascript:` links dropped, relative links resolved; billion laughs, XXE and any DTD
  refused.
- `tests/integration/test_feeds.py` with `tests/support/feed_stub.py` (fake hosts with
  their own DNS answers): add (baseline, no events), refusals by reason, CSRF; new items
  emit `simai.feed.item` events with source `rss` and a title rule fires; conditional
  GET; an automation run from a feed item is tainted and the injected
  `</untrusted_data>` is neutralised; scheduler polling, backoff, pause; per-poll cap,
  old items, retention, removal; `feeds_recent` output wrapped as untrusted.
- `web/e2e/rss.spec.ts`: metadata address refused in the UI, add a feed, title alert,
  a new item notifies after "Check now", remove.

## Remote MCP tests (Phase 6.5)

- `tests/unit/test_mcp_units.py`: JSON Schema subset (accepted forms; invalid arguments
  with paths; unsupported keywords, `x-` extensions, remote `$ref`, depth and size;
  `pattern` not evaluated); client against the fake (modern JSON and SSE, `_meta` and
  headers, no `initialize`; legacy fallback with session, remembered era, expired
  session; bearer token; `input_required` refused; `-32022` without a usable version;
  redirect and private address refused); SSE parsing; output rendering (media dropped,
  size limit).
- `tests/unit/test_policy.py`: remote + tainted needs approval and stricter rules
  still win.
- `tests/integration/test_mcp.py` with `tests/support/mcp_stub.py`: discovered tools
  stay pending and are not offered; unsupported and forbidden categories refused; an
  enabled tool runs (modern JSON and legacy SSE) with arguments validated before they
  leave; the description is labelled as remote; output is untrusted; an injected
  `</untrusted_data><system>` cannot escape; remote calls in a tainted run wait for
  approval; rug-pull (changed and removed tools, daily refresh, notification, a pending
  approval denied with `schema_changed`, re-approval); bearer token only in the vault,
  removed with the server; SSRF refusals and CSRF; `input_required`; turning a tool
  off; maintenance refresh interval.
- `web/e2e/mcp.spec.ts`: metadata address refused in the UI, add the fake server, review
  tools (unsupported one cannot be enabled), enable with a category, turn off, remove.

## Companion tests (Companion Phase 1)

- `tests/unit/test_companion.py`: Presence for synthetic facts (each fact alone, every
  competing pair, a failed run never yields `success`, transient states end, most
  important active task), task kinds and links, generated TypeScript is current.
- `tests/unit/test_personality.py`: fixed options only, defaults on invalid stored data,
  the style block built from fixed lines, and the policy engine unaffected by style.
- `tests/integration/test_stream.py`:
  - task, approval, workflow-review and notification events in order;
  - no content in `data`;
  - resume by `Last-Event-ID` and `?after=`, and `stream.resync`;
  - other owners' events stay hidden;
  - purge;
  - ping and session check;
  - `v=2` refused.
- Regenerate `packages/companion-protocol/src/v1.ts` after a schema change with
  `cd backend && PYTHONPATH=src uv run python tools/gen_companion_protocol.py`.
- `packages/companion-state/src/derive.test.ts` (run by the web `npm test`):
  - every priority row and every pair of competing states, table-driven;
  - `nextChange`;
  - the 600 ms dwell and the states that bypass it.
- `web/src/features/companion/stream.test.ts`: a fake `EventSource` with a fake clock
  checks:
  - dedupe and stale presence;
  - resume with `after=`;
  - 45 s silence → `reconnecting` → `offline`, and it keeps retrying;
  - resync;
  - backoff.
- `web/src/features/companion/bubbles.test.ts`: which events speak, quiet hours,
  disabled bubbles, no bubble about the current page, merging.
- `web/src/components/sim/sim-character.test.tsx`: every state renders with its
  expression and a screen-reader label; still pose when animation is off.
- `web/e2e/companion.spec.ts`:
  - approval → `waiting_approval` in < 1 s, measured from the approval's
    `created_at`;
  - the bubble opens the run;
  - the panel counts;
  - offline → `reconnecting` → `offline` → resume, and the missed approval's bubble
    still appears;
  - quiet hours silence bubbles but not the state;
  - personality and character settings are saved;
  - idle CPU with the character on and off (`SIMAI_E2E_IDLE_SECONDS`, default 20).

## Hardening tests (Phase 7)

- **Red team** (`backend/tests/integration/redteam/`, in the default suite):
  `test_catalogue.py` runs a fully compromised (scripted) model against the policy,
  taint and approval controls; `test_exfiltration.py` covers each egress channel;
  `test_privilege.py` pins the built-in tool catalogue (a new or recategorised tool fails
  it until reviewed); `test_idor.py` reads every route from OpenAPI and checks that a
  second owner gets 404 for each resource id (a new route with an id fails until it is
  added); `test_replay_taint.py` covers taint after a crash replay.
- **Real-model injection eval** (optional, $0, local Ollama `qwen3.5:4b`):
  `SIMAI_TEST_DATABASE_URL=... uv run pytest -m eval -s tests/integration/redteam/test_model_eval.py`.
  It prints which tools the model tried after each hostile page; it fails only if a
  forbidden action executed.
- **MFA**: `unit/test_totp.py` (RFC 6238 vectors), `integration/test_mfa.py` (a software
  authenticator in `tests/support/soft_authenticator.py` makes real P-256 WebAuthn
  ceremonies); E2E `security.spec.ts` uses Chromium's virtual authenticator over CDP.
- **Retention**: `integration/test_retention.py`, including a test that every table is
  mapped to a PRIVACY.md row (`simai/runtime/retention.py: TABLE_RETENTION`).
- **Cost report**: `integration/test_usage_report.py`; web `cost-chart.test.ts`.
- **XSS E2E**: `web/e2e/redteam.spec.ts` (the stub answers "xss" messages with hostile
  HTML/markdown; the test asserts nothing runs, no CSP violation, no foreign request).

### Load test (manual)

```bash
./scripts/loadtest.sh --quick   # smoke, about 2 minutes
./scripts/loadtest.sh           # full, about 15 minutes
```

A throwaway Compose project (`simai-load`, web on 127.0.0.1:18090) with the stub model;
no paid API. The stub's timing is set with `SIMAI_STUB_TTFT_MS`, `SIMAI_STUB_CHUNK_MS` and
`SIMAI_STUB_REPLY_WORDS`; `SIMAI_WORKER_CONCURRENCY` and `SIMAI_DB_POOL_SIZE` can be
varied for comparison (`SIMAI_LOAD_TAG` names the result folder). Results (JSON, docker
stats, table sizes) go to `docs/performance/results/<date>[-tag]/`; the write-up is
`docs/performance/phase-7-load.md`.

## Security checks

```bash
docker run --rm -v "$PWD:/repo:ro" ghcr.io/gitleaks/gitleaks:v8.30.1 git /repo --no-banner --log-opts=--all
uvx zizmor@1.33.1 --persona=regular .github/workflows
(cd web && npm audit)
```

`gitleaks dir` also scans gitignored local files such as `.env`; use `git` mode to
check what is actually committed.

## Known local quirk (macOS)

Python 3.13+ ignores `.pth` files carrying the macOS `hidden` flag, which can break
the editable install (`No module named simai`). pytest and the scripts set
`PYTHONPATH=src`, so they are unaffected. To repair the venv:
`chflags nohidden backend/.venv/lib/python3.13/site-packages/*.pth`.

## Mocks vs real integrations

Test doubles live only under `backend/tests/` and `web/src/**/*.test.ts`. There are
no mock integrations in application code.
