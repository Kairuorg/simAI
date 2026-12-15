# Privacy

Status: **Draft (Phase 0)**. Describes intended behaviour.

## Defaults

- No mandatory telemetry. No data is sent to any central SimAI service (none exists).
- Conversations are not sent to third-party analytics.
- Optional observability exporters (OTel, Langfuse) are off by default and need
  explicit opt-in.
- API keys and OAuth tokens are never logged.

## Self-hosted ≠ fully local

If you configure a cloud LLM provider, the context SimAI builds for a request
(which may include memory, email or calendar content) is sent to that provider and
is subject to its terms. SimAI will:

- show, per model endpoint, which data classes may be sent to it (`max_data_class`);
- record, per run, which sources were included (IDs only) and which endpoint was used;
- let you route `confidential`/`restricted` data only to local models (e.g. Ollama), or nowhere.

## Data classes

`public`, `internal`, `personal`, `confidential`, `restricted`.

## Retention (defaults, configurable)

| Data | Default retention |
|---|---|
| Account and assistant settings (email, password hash, language, time zone, assistant name, personality, character, memory and security settings) | until the account is deleted |
| Sign-in sessions (browser, IP address, times) | 30 days after they end (sign-out, expiry or idle timeout) |
| Setup codes (digest only) | deleted once used or expired |
| Second factors (TOTP secret encrypted in the vault, passkey public keys and counters, recovery-code digests) | until you remove them (or `reset-mfa`) |
| Sign-in steps and passkey challenges (digests, random challenges) | 1 day after they expire |
| Encrypted secrets (Google tokens, MCP bearer tokens, TOTP secrets, the push key) | until what they belong to is removed |
| Conversations | until deleted by the user |
| Notes | until deleted |
| Goals | until deleted |
| Memory | until deleted, or until `expires_at` (then hard-deleted by the maintenance job) |
| Agent run transcripts, tool parameters and results, approval previews (raw tool payloads) | 30 days after the run ends (`SIMAI_RUN_CONTENT_RETENTION_DAYS`); then only status, cost, errors and hashes remain |
| Agent run records (status, cost, errors, hashes, which memories were used, by id) | about 13 months (`SIMAI_RUN_RETENTION_DAYS`, 400) |
| Model usage ledger (model, tokens, cost) | about 13 months, for the cost report |
| Live run events (streamed text for SSE) | 10 minutes after the run ends (1 day at most) |
| Companion stream events (`client_events`: ids, kinds, statuses, short titles and links; no message text, mail, memory or tool output) | 7 days, at most 10,000 per owner |
| Notifications | read: 30 days; unread: 90 days; or until deleted |
| Background jobs (ids only) | 7 days after they finish |
| Events and rule firings (trigger data, e.g. goal titles) | 30 days after processing |
| Automations (rules and schedules) | until deleted |
| Daily briefings: calendar/goal snapshot and the briefing run's transcript | 30 days (the notification follows the notification rules) |
| Quote follow-ups (quote subject, recipient, draft text) | closed: 30 days; open drafts: 60 days |
| Quote follow-up runs (the found quotes with Gmail's snippet and, after approval, the selected quote texts) and the drafting run's transcript | 30 days |
| Web Push subscriptions (push service URL, browser keys, device label) | until you remove the device, or the browser unsubscribes |
| Web Push server key (VAPID; private key encrypted in the vault) | until the account is deleted |
| RSS feed subscriptions (URL, title, polling state) | until you remove the feed |
| RSS feed items (title, link, date, 500-char plain-text summary) | 30 days by item date; at most 500 per feed; deleted with the feed |
| MCP servers and tool definitions (URL, tool names, descriptions, schemas); bearer token encrypted in the vault | until you remove the server |
| Connections (provider, account label, scopes, status) and Google OAuth tokens (encrypted in the vault) | until you disconnect (then also revoked at Google) |
| Pending OAuth authorizations | 10 minutes |
| Audit log | 180 days (`SIMAI_AUDIT_RETENTION_DAYS`). Entries younger than 30 days can never be deleted (database trigger); a checkpoint keeps the remaining chain verifiable, and the chain is checked daily (a break notifies the owner) |
| Backups | 14 days rolling |

## Deletion

Memory deletion removes the record, its versions and its embeddings (for every
embedding model) in one transaction. The audit log records memory ids, never memory
text. Memory injected into a chat turn is kept in the run only until the run ends;
context snapshots store ids and scores only. Rejecting a suggestion deletes it.
What the assistant *said* using a memory stays in that conversation until you delete
the conversation; deleting a conversation also removes its content from the runs,
tool calls and approvals that remain for the activity view. Automation results are
delivered as notifications; the automation's run keeps its transcript like a chat run
does (there is no per-run deletion yet; deleting the account removes everything). **Copies in backups persist until those backups expire** (14 days by
default). Restoring an old backup can bring back deleted data; the restore
procedure will warn about this.

## Google Calendar

SimAI reads only today's events of your primary calendar, and only id, status, title,
location, start and end. Event descriptions, attendees and attachments are not
requested. Event titles are third-party text: they are passed to the model as untrusted
data. If your model is a cloud provider, the titles of today's events and your goal
titles are sent to it for the briefing (only if that provider's data-class limit allows
`personal` data); with a local model nothing leaves your machine. The audit log stores
counts and statuses, never titles or your Google e-mail. Setup and limits:
[docs/integrations/google.md](docs/integrations/google.md).

## Gmail (read-only)

Only when you grant the Gmail permission. SimAI holds `gmail.readonly` and cannot send,
change or delete mail. Quote follow-up reads the headers (from, to, subject, date,
labels, snippet) of mail **you sent** that matches your keywords or label, and of the
messages in those threads, to see whether they were answered. **Bodies of incoming mail
are not read.** The text of your own quote is read only after you select it on the
review screen; quoted earlier mail is cut off. With a cloud model, the selected quote
texts, subjects and recipients are sent to it to draft the follow-ups; with a local
model nothing leaves your machine. The `mail_search` chat tool sends what it finds
(headers and snippets) to the chat model. Drafts stay in SimAI until you send them
yourself. The audit log stores counts and statuses only. Setup and limits:
[docs/integrations/gmail.md](docs/integrations/gmail.md).

## Web Push

Off until you turn it on per browser. A push carries only the notification id, its title
and an in-app link, encrypted for that browser; bodies are never sent. The browser's
push service (Google, Mozilla, Apple or Microsoft, depending on the browser) learns that
a message of a certain size was sent at a certain time. Titles may appear on the lock
screen. Details: [docs/integrations/web-push.md](docs/integrations/web-push.md).

## RSS feeds

Feeds you add are fetched by your server with no cookies or credentials; the feed's
host sees your server's IP address and when it checks. Items are stored as plain text
(title, link, date, short summary). With a cloud model, items the assistant reads with
`feeds_recent` or that start an automation run are sent to that model. Details:
[docs/integrations/feeds.md](docs/integrations/feeds.md).

## Remote MCP tools

An MCP server you add receives the arguments of every call to its tools, which can
include content from your conversations, together with your server's IP address and
your token, if you set one. Tool output is stored like other tool results and, with a
cloud model, sent to that model. No tool is used until you turn it on, and once a run
has read third-party content, every remote call waits for your approval. Details:
[docs/integrations/mcp.md](docs/integrations/mcp.md).

## Export

Memory, conversations, goals and audit history can be exported as JSON (memory
also as Markdown).
