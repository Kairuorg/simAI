# Phase 6 Report — MVP-β

Date: 2026-12-15 · Status: complete locally; **CI has not run yet** (no remote exists).
Awaiting owner approval for the next step (agreed order: core 6 → Companion C1 → core 7).

Commits: 6.1 `8df18ca` · 6.2 `2ac8c1e`, fix `8fbce2e`, one-page follow-up UI `b56d9f4` ·
6.3 `2b796f2` (+ docs `0a57bc5`) · 6.4 `430eda3` · 6.5 `5d95cdc` · this report and the
closing changes in the commit that adds it.

## Acceptance criteria

| Criterion (ROADMAP) | Evidence |
|---|---|
| **E-mail prompt-injection tests pass** | `tests/integration/test_mail_injection.py`: a mail that tries to close `</untrusted_data>` and open `<system>` taints the run; the injected `test_read_inbox` call waits for approval; the injected payment is denied (`category:financial`) and never runs; a memory proposed from the mail is flagged tainted and stays pending; the block cannot be closed from inside. Same pattern for RSS (`test_feeds.py`) and MCP (`test_mcp.py`). |
| **Quote follow-up produces drafts only** | Scopes are `calendar.readonly` and `gmail.readonly` only; no code path writes to Gmail, and `FakeGoogle` fails the test on any non-GET Gmail request (`gmail_writes == []` asserted); drafts are stored in `quote_followups`; "Send in Gmail" only opens Gmail's compose window, and the owner sends the mail. `tests/integration/test_followup.py`, `tests/security/test_followup_drafts.py`, E2E `workflows.spec.ts`. |

## Delivered and verified

| Item | Evidence |
|---|---|
| **Security fix (6.1):** untrusted output could close its own `<untrusted_data>` block. `core/untrusted.py` (`neutralise`, `wrap_untrusted`) replaces three copies; truncation happens before wrapping | `tests/unit/test_untrusted.py`, injection tests above |
| **Workflow engine (6.1):** code-defined steps (collect, condition, approval, model, act), one job per network step, transitions under `FOR UPDATE` with step/status checks, single-use approval decisions with expiry, audit trail; daily briefing moved onto it with unchanged behaviour | `tests/integration/test_workflow_engine.py`, the 6 existing briefing tests |
| **Gmail read-only (6.2):** one Google grant with owner-chosen capabilities, partial grants kept, `CapabilityMissingError` per adapter, `fields=` metadata reads, body only of the owner's selected quotes (`text/plain`, cut at the first quote header) | `test_followup.py`, `test_integrations.py`; real account (below) |
| **Quote follow-up (6.2):** unanswered sent quotes (keyword or label, business days, one per thread) → owner review **before** any mail text reaches a model → tool-less tainted draft run → code validation (no new numbers, links or addresses; unknown refs; length) with a template fallback → drafts in SimAI; one-page UI with live progress and editable drafts | `test_followup.py`, `tests/security/test_followup_drafts.py`, E2E |
| `mail_search` chat tool (sensitive_read, untrusted output) | `test_mail_injection.py` |
| **Web Push (6.3):** own RFC 8291/8292 on `cryptography` (RFC 8291 Appendix A vector), VAPID key in the vault, allow-listed push services, payload id/title/link only, quiet hours, dead subscription cleanup, service worker, per-device switch | `tests/unit/test_webpush.py`, `tests/integration/test_push.py` (the fake push service decrypts every message), E2E `push.spec.ts`; real Chrome/FCM (below) |
| **Outbound SSRF guard (6.4):** `core/netguard.py`, which resolves once, accepts only global addresses (IPv4 inside IPv6 unwrapped), pins the connection to the IP with SNI, re-checks redirects, enforces size after decompression and an overall timeout, ignores proxy variables and uses a fresh client per request | `tests/unit/test_netguard.py` (address classes, DNS rebinding, redirects to private hosts, gzip bomb); SNI pinning checked against a real site |
| **RSS/Atom (6.4):** `defusedxml` parser (no DTD, entities or external references), plain text only, polling jobs, conditional GET, backoff, silent baseline, `simai.feed.item` events with untrusted source `rss`, title alerts (Turkish case folding), `feeds_recent` tool, retention | `tests/unit/test_feed_parser.py`, `tests/integration/test_feeds.py`, E2E `rss.spec.ts` |
| **Remote MCP (6.5):** own Streamable HTTP client (2026-07-28 with a 2025-11-25 fallback, JSON and SSE, no client capabilities), SSRF guard with no redirects, bearer token in the vault, per-tool owner approval with a category, JSON Schema subset validation of arguments, rug-pull detection (hash pinning, daily and on demand, notification, pending approvals denied), dynamic tools in the registry, policy "remote tool in a tainted run needs approval" | `tests/unit/test_mcp_units.py`, `tests/unit/test_policy.py`, `tests/integration/test_mcp.py`, E2E `mcp.spec.ts` |
| UI (tr/en): Follow-ups, Feeds, MCP (from Connections), push switch on Notifications, Gmail permission on Connections | vitest, Playwright |

### Manual checks with the owner's accounts

Throwaway Compose project `simai-manual` (port 18081). Only statuses, counts and audit
action names were read; mail content was seen only by the owner.

- **Gmail + quote follow-up (Claude Sonnet 5.5):**
  - The owner enabled the Gmail API and the `gmail.readonly` scope and sent a test quote
    to their second address. SimAI found **1 unanswered quote** and asked for review.
    No mail text was read before that.
  - **Bug found:** after approval the quote body came back empty. Gmail nests the
    plain part of a mail with an inline image and attachments one level deeper than the
    `fields=` mask allowed. Fixed in `8fbce2e`; the fake now serves that structure, so the
    test fails on the old mask. On the second try the body was read (657 characters
    after cutting at the quote header) and a draft was delivered (`followup.drafts`
    notification).
  - Cost: 1 model call, 447 output tokens, **≈ $0.006**.
  - The owner found the first UI unusable. It was replaced by the one-page Follow-ups
    UI (`b56d9f4`). **The owner's retry with the new UI has not been reported yet.**
- **Web Push (real Chrome, FCM):** subscription and test push worked once Chrome was
  allowed in macOS notification settings. The server side needed no change; the steps
  are in `docs/integrations/web-push.md`.
- **RSS (real feeds):** AA and BBC Türkçe feeds (2 feeds, 45 items now stored) with two
  title alerts; polling ran on the worker.
- **MCP:** checked only against the fake server (automated and E2E). No real MCP
  server was tried.

## Test results (this machine, 2026-12-15)

- **Backend:**
  - ruff and format clean (`src tests tools`), pyright strict 0 errors,
    import-linter **3/3** contracts kept (new modules `feeds` and `mcp` sit on the
    `integrations` layer and are barred from harness, chat and proactive);
  - **pytest 416 passed, 2 deselected** (eval); `pytest -m eval`: 2 passed.
- **Migrations 0006–0010:**
  - head → 0005 → head on the test DB (all five down and up);
  - applied to the dev DB (`0005 → 0010`);
  - `test_models_match_migrations` passes.
- **Web:** eslint, tsc and prettier clean; **vitest 28 passed**; production build OK
  (only the existing chunk-size warning).
- **E2E:** **22 passed** (`./scripts/e2e.sh`). One earlier run failed in the migrate
  container. Cause: the Docker VM disk was full. The owner approved a prune of dangling
  images and build cache, and the failure did not recur. `e2e.sh` now prints container
  logs when the stack fails to start.
- **Security:**
  - gitleaks, full history: **clean**. One finding was the public RFC 8291 Appendix A
    test vector in `tests/unit/test_webpush.py`. It is not a secret; it is now marked
    inline and in `.gitleaksignore`.
  - gitleaks, working tree: findings only in the gitignored `.env`. The real Anthropic
    key, Google client ID/secret and DB password match **no file in any commit**
    (prefix search).
  - pip-audit: no known vulnerabilities; npm audit: 0.
  - Licenses: 43 runtime Python distributions and 20 npm production packages, none
    denied. zizmor: no findings.
  - **One new dependency: `defusedxml`** (PSF-2.0). Web Push and MCP use only existing
    packages (`cryptography`, `httpx2`).

## Not done / deferred / known limitations

- **MCP:** no OAuth (static bearer only); no stdio servers (Phase 10, sandboxed); only
  tools (no resources, prompts, sampling, elicitation or roots); images and audio in
  results are dropped; schemas outside the supported subset (including the new
  `x-mcp-header`) make a tool unsupported; `pattern` is not enforced. Approved tools are
  loaded for every run (one owner per installation; the handler checks the owner).
  No real MCP server was tried.
- **Gmail:** SimAI never writes to Gmail (by design), so no Gmail drafts and no
  sending. Reply detection is simple: any later message in the thread counts, including
  auto-replies. The body is cut at the first quote header, so text below a forwarded
  block is not seen. Testing-mode Google grants expire every 7 days.
- **Workflows** are code; no natural-language builder (Phase 10). No parallel branches
  or loops.
- **Web Push on iOS** works only for an installed PWA; not verified (Phase 9).
- **RSS:** no feed autodiscovery from a web page; the owner pastes the feed URL.
- **SSRF guard:** `SIMAI_OUTBOUND_ALLOW_HOSTS` is an operator-level exception (E2E uses
  `host.docker.internal`); plain http is refused in production.
- The real-account retry of the new follow-up UI is pending (see above).
- CI has not run on GitHub (no remote).

## Architecture decisions

ADR-0016 (accepted). In short:
- Every piece of third-party text goes through one untrusted-data boundary, and every
  owner-chosen URL goes through one SSRF guard.
- Gmail is read-only with minimal fields. The owner reviews before any mail text
  reaches a model. Code validates drafts, and the model may phrase but never add facts.
- Workflows are code-defined steps with idempotent, locked transitions.
- Web Push is implemented on `cryptography` and carries no bodies.
- MCP uses its own small client. Tools are dynamic, owner-approved and pinned by hash.
  The policy has a new input, `remote`.

## Security

- **Least privilege:** `gmail.readonly` + `calendar.readonly`; no send/modify scope; a
  grant without the requested capability is revoked.
- **Untrusted data:** mail, RSS and MCP output are wrapped, neutralised and taint the
  run. Tainted runs escalate `sensitive_read`, and remote MCP calls in a tainted run
  always need approval. Financial tools stay denied, and memory candidates from tainted
  runs need review.
- **Tool poisoning / rug-pull:** remote descriptions are labelled and neutralised and
  annotations ignored. Definitions are pinned; a change disables the tool, notifies the
  owner and denies approvals given earlier (`schema_changed`).
- **SSRF:** global addresses only, IP pinning with TLS on the name, redirects
  re-checked (RSS) or refused (MCP), size and time limits; push endpoints allow-listed.
- **XML:** no DTD, entities or external references (billion laughs and XXE tested).
- **Secrets:** VAPID private key, Google tokens and MCP bearer tokens are encrypted in
  the vault and never returned by the API. Push payloads carry no bodies.
- Authorization stays in `ToolExecutor`. No permission decision is made by the model
  or the client.

## Technical debt

- `FakeGoogle`, `FakeMcp` and the other stubs are large because they also serve E2E
  over HTTP.
- The JSON Schema subset in `mcp/schema.py` is hand-written (no new dependency). It
  must grow if real servers need more keywords.
- The registry syncs dynamic tools at every run segment: one small query per segment.
  Fine for one owner; it may need caching later.
- Migrations 0004, 0006, 0007 and 0009 are not ruff-formatted (outside the checked paths).
- The follow-up and workflow pages poll while busy instead of using SSE.

## Resource use (measured, dev stack idle, `docker stats`)

| Service | Memory | vs Phase 5 |
|---|---|---|
| postgres | 693 MiB | 492 MiB (up 26 h; mostly shared buffers and page cache) |
| api | 126 MiB | 125 MiB |
| worker | 116 MiB | 112 MiB |
| web (Caddy) | 14 MiB | 18 MiB |

LLM cost this phase: **≈ $0.006** (one Claude Sonnet 5.5 draft call in the manual Gmail
check). Automated tests use fake providers.

## Verification commands

```bash
cd backend
uv run ruff check src tests && uv run pyright && PYTHONPATH=src uv run lint-imports
SIMAI_TEST_DATABASE_URL=postgresql+asyncpg://simai:<pw>@127.0.0.1:55432/simai_test uv run pytest -q
cd ../web && npm run lint && npm run typecheck && npm test && npm run build
cd .. && ./scripts/e2e.sh
docker run --rm -v "$PWD:/repo:ro" ghcr.io/gitleaks/gitleaks:v8.30.1 git /repo --no-banner --log-opts=--all
```

Setup guides: [gmail](integrations/gmail.md), [web-push](integrations/web-push.md),
[feeds](integrations/feeds.md), [mcp](integrations/mcp.md).

## Next

By the agreed order the next step is **Companion C1**, then core Phase 7 (hardening and
evaluation: red-team suite, exfiltration tests, TOTP/passkeys, load and cost report).
**Neither is started; both need owner approval.**
