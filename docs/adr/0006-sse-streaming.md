# ADR-0006: Server-Sent Events for streaming

Status: Accepted (2026-12-14)

## Decision
SSE from the API to the browser for token streaming, run progress, notifications and
approval requests, with `Last-Event-ID` resume. User actions are normal POST requests
with CSRF protection.

## Rationale
The data flows one way; SSE passes through proxies easily, reconnects automatically,
and is simpler to secure than WebSockets. WebSockets can be added later if
bidirectional low-latency becomes necessary.
