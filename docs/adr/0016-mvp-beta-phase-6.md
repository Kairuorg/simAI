# ADR-0016: Workflow engine, Gmail, quote follow-up, Web Push, RSS and remote MCP (Phase 6)

Status: Accepted (2026-12-14; owner decisions recorded below). Complete with 6.1–6.5
(2026-12-15); results in docs/phase-6-report.md.

## Context
MVP-β adds the second real integration (Gmail, read-only), a second workflow (quote
follow-up, drafts only), delivery outside the app (Web Push), and two sources of
third-party content (RSS feeds, remote MCP tools). Every one of these brings untrusted
text into prompts, so the untrusted-data boundary has to be exact.

Owner decisions (2026-12-14):
1. Gmail through the **Gmail API** with the owner's own OAuth client in *Testing* mode.
   Google's restricted-scope page lists personal use and apps in Testing among the
   exceptions to verification, so no verification and no CASA assessment. IMAP with an
   app password was rejected (full mailbox access, including delete and send).
2. A sent e-mail counts as a quote when its subject contains a configured keyword **or**
   it carries the configured label (default "Teklif").
3. Remote MCP servers: no auth or a static bearer token (stored in the vault). MCP OAuth
   (discovery, client registration) is deferred.

## Decision

### Untrusted data boundary (security fix)
The tool executor wrapped untrusted tool output in `<untrusted_data>` without
neutralising `<`/`>`, so output containing `</untrusted_data>` could end the block.
`core/untrusted.py` now provides `neutralise` and `wrap_untrusted`. Every place that puts
third-party text into a prompt uses them (tool output after truncation, memory context,
automation trigger data, briefing calendar data). Regression tests cover a page that
tries to close the block and open a `<system>` tag.

### Workflow engine (`workflows/engine.py`)
- Workflows are **code-defined** `WorkflowDefinition`s: a name, a version, a pydantic
  params model and a fixed tuple of steps. There is no user-editable DSL (a
  natural-language workflow builder remains Phase 10).
- Step kinds:
  - `Collect` (network I/O, its own `workflow.step` job, outside transactions);
  - `Condition` (false ends the run or jumps forward only);
  - `Approval` (owner review with item selection; 48 h expiry);
  - `ModelStep` (a tool-less harness run; code validates the answer, a reason is
    stored either way);
  - `Act` (deterministic, inside the transaction).
- State lives in `workflow_runs`: `step`, `status`, `data` (collected data and step
  outcomes), `history` (capped) and `expires_at`. Statuses: `running`,
  `awaiting_model`, `awaiting_approval`, `completed`, `cancelled`, `expired`, `failed`.
- **Idempotency:** every transition happens with the record locked (`FOR UPDATE`) and
  checks that the record is still at the expected step and status. Retried start or
  step jobs, duplicate completion hooks and repeated decisions change nothing.
- Steps that need no network run **inline** in the same transaction as the step
  before them. This keeps the audit trail in causal order and saves job round trips.
- **Approval decisions:** `POST /api/workflow-runs/{id}/decision` (session + CSRF).
  - Single use. The selection must be a non-empty subset of the offered items.
  - After the deadline a decision is refused and the run expires; maintenance also
    closes unanswered approvals.
  - A definition may release reserved items when a run is cancelled or expires
    (`on_closed`).
- Audit actions: `workflow.started`, `workflow.approval_requested`,
  `workflow.approval_decided`, `workflow.approval_expired`, `workflow.completed`.
  Collect steps add their own entries (counts only).
- The daily briefing is now the definition `collect → summarize → deliver`. Behaviour
  and audit trail are unchanged. Migration 0006 maps Phase 5 records: `delivered` →
  `completed`, `summarizing` → `awaiting_model`.
- Automation rules carry workflow `params`. Their size is bounded in the rule; their
  content is validated by the workflow's own params model at the API.

### Gmail and quote follow-up (6.2)
- **One Google grant, capabilities chosen by the owner.** `connect` takes
  `capabilities: ["calendar", "gmail"]`; scopes are requested with
  `include_granted_scopes=true`. A grant with none of the requested capabilities is
  revoked (`scope_missing`); a partial grant is kept. Each adapter checks its own scope
  and raises `CapabilityMissingError` ("add permission", not "reconnect"). Refreshed
  scopes are written back, so a permission withdrawn at Google is noticed.
- **`gmail.readonly` only.** No send, modify, label or draft scope; no code path writes
  to Gmail (the fake fails any non-GET request in tests). Drafts live in
  `quote_followups` and the owner sends them personally. Gmail drafts were rejected: they
  need `gmail.compose`, which can also send.
- **Minimal reads.** Metadata (`fields=`) for search and threads; the body only of the
  owner's own selected quotes, after review, `text/plain` only, cut at the first quote
  header. Incoming bodies are never read for follow-up.
- **Review before the model.** `require_review` is on by default: no mail text reaches a
  model or the budget before the owner selects quotes. Rejected reviews dismiss the
  quotes; expired ones release them.
- **Code checks every draft.** The model's JSON is refused per draft when it contains
  a number, link or e-mail address (other than the recipient's) that is not in the
  quote, an unknown ref, or is too long. A refused draft gets a fixed template. Rule of
  thumb: the model may phrase, never add facts.
- **One follow-up per thread**, proposed once (`uq_quote_followups_owner_id_message_id`
  plus a thread check). A later message by anyone in the thread means "answered" or
  "already followed up". Auto-replies count as answers (known limit).
- Retention: closed 30 days, open 60 days. Audit details are counts and statuses.

### Web Push (6.3)
- Own implementation of RFC 8291 (aes128gcm) and RFC 8292 (VAPID ES256) on
  `cryptography` (`notify/webpush.py`), checked against the RFC 8291 Appendix A vector.
  pywebpush was not added (it pulls requests, http-ece and py-vapid).
- One VAPID key pair per owner, created on first use; the private key is in the vault.
- `push_subscriptions`: endpoint (unique), p256dh, auth, label, failures. Endpoints
  must be https and on an allow-list of push services (`SIMAI_WEBPUSH_ENDPOINT_HOSTS`):
  SimAI never posts to an arbitrary URL. Keys are validated (P-256 point, 16-byte auth).
- `notify.create` enqueues a `push.deliver` job in the same transaction for new
  normal/high notifications when the owner has a subscription, with `run_after` set to
  the end of quiet hours (no `pushed_at` column needed). The job skips notifications
  that were read or deleted meanwhile; it never pushes early (`RetryLater`).
- Payload: `{id, title, link}` only; links must be same-origin paths. 404/410 removes a
  subscription; 10 consecutive failures remove it. No retries per message (a repeated
  push would duplicate; the browser tag dedupes by id anyway).
- Web: a hand-written `public/sw.js` (push + notificationclick, same-origin links, no
  caching, no fetch handler); a per-device switch, test button and device list on the
  Notifications page.

### RSS and the outbound SSRF guard (6.4)
- `core/netguard.py` is the only way to reach an owner-chosen URL (RSS and MCP):
  resolve once, require every address to be global (IPv4 inside IPv6 unwrapped), pin the
  connection to that address (httpx2 `sni_hostname` keeps TLS verification on the name;
  checked against a real site: a wrong SNI fails verification), re-check every redirect
  (max 3), 2 MB / 10 s limits, `trust_env=False`, a fresh client per request so a pooled
  connection is never reused for another name. `SIMAI_OUTBOUND_ALLOW_HOSTS` is the only
  exception (operator choice; E2E uses it for `host.docker.internal`).
- New module `feeds` (same layer as `integrations`): `feeds` / `feed_items` tables
  (migration 0009), `defusedxml` parser for RSS 2.0, RSS 1.0 and Atom producing plain
  text only. The scheduler enqueues `feed.poll` jobs for due feeds; the worker fetches
  outside any transaction, then stores new items and emits `simai.feed.item` events
  (source `rss`, so triggered runs are tainted) in one transaction. The first fetch is a
  silent baseline. Backoff on failure, conditional GET, retention 30 days / 500 per feed.
- Title alerts are ordinary rules (`feed_id eq`, `title contains`). Rule `contains` now
  folds Turkish letters (`core/text.py`, moved from memory): "FİYAT" did not match
  "fiyat" with `casefold()`.
- Chat tool `feeds_recent`: read-only, untrusted output.

### Remote MCP (6.5)
- New module `mcp` (same layer as `feeds`): `mcp_servers` / `mcp_tools` tables
  (migration 0010), an own minimal client for Streamable HTTP (`tools/list`,
  `tools/call`). No SDK dependency: the official SDK pulls in a web server stack and
  supports features SimAI deliberately refuses.
- Protocol: revision 2026-07-28 first (stateless; `_meta` protocol version, client info
  and empty client capabilities; `MCP-Protocol-Version`, `Mcp-Method`, `Mcp-Name`
  headers; JSON or SSE answers; `resultType`). Fallback to 2025-11-25 (`initialize`,
  `Mcp-Session-Id`, one re-initialise on 404) when the server answers like an older
  server, following the spec's backward-compatibility rule. The era is cached per
  server. `input_required` with input requests fails, because SimAI declares no
  sampling, elicitation or roots.
- Transport: the SSRF guard with 1 MB / 30 s limits and **no redirects**. A bearer token
  lives in the vault (`mcp.bearer`) and is never returned.
- **Owner approval per tool.** Discovered tools are `pending`; the owner picks a
  category (default `external_comm`; financial and privileged cannot be chosen) and
  enables the tool. Annotations are ignored. Schemas outside a small JSON Schema subset
  make the tool `unsupported`; `pattern` is not evaluated (ReDoS). Arguments are
  validated against the approved schema before they leave SimAI.
- **Dynamic tools in the registry.** `ToolRegistry` gained providers (`load(db)`) and
  `sync(db)`. The harness syncs when it creates a run and at the start of every run
  segment, and proactive syncs before it picks tools, so API and worker processes see
  the same approved set. Built-in names always win. A remote tool's `version` is the
  prefix of its approved hash, so its `schema_hash` changes when the approved definition
  changes.
- **Rug-pull detection.** Definitions are pinned by hash (name, title, description,
  schema). Refresh happens on demand and daily in maintenance. A changed or removed
  approved tool becomes `changed` / `removed`, is not offered and is audited
  (`mcp.tools_changed`), and the owner gets a high-priority notification. A pending
  approval for it is denied by the executor's existing `schema_changed` check. The
  notification goes through a callback injected by `runtime`, because `mcp` must not
  import `notify`.
- **Policy: remote + tainted.** `Tool.remote` → `PolicyInput.remote`; `[remote] tainted =
  "require_approval"` in `policy/defaults.toml`. Whatever its category, a remote call in
  a tainted run needs approval, because its arguments go to a third party. Remote output
  is always untrusted, so after the first MCP call every later remote call in that run
  asks too.
- Web: an MCP page (linked from Connections) to add servers, review descriptions and
  schemas as plain text, choose a category, turn tools on or off and remove servers.

### Model gateway: small answers
Requests that asked for fewer than `MIN_OUTPUT_TOKENS` (1,024) output tokens were always
skipped as "over budget" on paid models. The minimum is now the smaller of the two.

## Consequences
- New workflows are code changes with tests, not configuration. That is deliberate
  for the MVP: deterministic logic stays in code and every step is reviewed.
- The engine has no parallel branches and no loops. Conditions jump forward only.
- Third-party text has one boundary (`core/untrusted.py`) and owner-chosen URLs one
  guard (`core/netguard.py`); new integrations must use both.
- The tool set is no longer static: remote tools come and go with owner decisions and
  remote changes. Approvals stay bound to the exact definition through `schema_hash`.
- SimAI never writes to Gmail. Sending stays a manual step for the owner, and a future
  "send" feature would need a new scope and a new ADR.
- MCP OAuth, stdio servers and non-tool MCP features are deferred.
