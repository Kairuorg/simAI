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
| Conversations | until deleted by the user |
| Memory | until deleted, or until `expires_at` (then hard-deleted by the maintenance job) |
| Live run events (streamed text for SSE) | 10 minutes after the run ends (1 day at most) |
| Notifications | read: 30 days; unread: 90 days; or until deleted |
| Background jobs (ids only) | 7 days after they finish |
| Events and rule firings (trigger data, e.g. goal titles) | 30 days after processing |
| Audit log | 180 days |
| Raw tool payloads | 30 days |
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

## Export

Memory, conversations, goals and audit history can be exported as JSON (memory
also as Markdown).
