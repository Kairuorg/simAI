# Event Schemas (proposed)

All inter-module events share a versioned envelope, defined as Pydantic models in
`simai/core/events/v1/`.

```json
{
  "event_id": "0193b1d2-...",            // UUIDv7
  "type": "simai.calendar.event_upcoming",
  "schema_version": 1,
  "occurred_at": "2026-12-14T07:30:00+03:00",
  "source": "integration:google_calendar",
  "dedupe_key": "gcal:<event-id>:<start>:upcoming",
  "data_class": "personal",
  "subject_ref": {"kind": "calendar_event", "id": "<opaque>"},
  "payload": { }
}
```

## Rules

- Names: `simai.<domain>.<name>`, past tense or state (`schedule.fired`,
  `run.completed`, `approval.requested`).
- A breaking payload change creates `schema_version + 1`. Consumers declare which
  versions they accept, and old versions remain readable for at least one minor release.
- Payloads hold references, not bulk content, where possible (data minimisation).
- The `dedupe_key` is required for all externally sourced events.

## Initial catalogue (MVP)

| Type | Producer | Consumers |
|---|---|---|
| `simai.schedule.fired` | scheduler | proactive |
| `simai.calendar.event_upcoming` | integrations.google | proactive |
| `simai.email.received` | integrations.google (MVP-β) | proactive |
| `simai.goal.check_due` | proactive | proactive |
| `simai.run.started` / `.completed` / `.failed` | harness | audit, notify, api (SSE) |
| `simai.tool.called` | tools | audit |
| `simai.approval.requested` / `.decided` / `.expired` | policy | notify, harness, api |
| `simai.memory.candidate_created` | memory | notify, api |
| `simai.notification.created` | notify | api (SSE) |
| `simai.integration.auth_expired` | integrations | notify |

Transport: the `events` table plus `LISTEN/NOTIFY` for low-latency wakeups. There
is no external broker.
