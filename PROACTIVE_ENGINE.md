# Proactive Engine Design

Status: **Proposed (Phase 0)**.

## Principle

Proactivity comes from **deterministic event processing**, not from an LLM running
continuously. The LLM is called only when a rule's action explicitly requires it
and the budget allows.

## Event lifecycle

```
Source (cron schedule | webhook | poller | deadline | goal monitor | user rule)
  → normalize into an EventEnvelope v1
  → INSERT INTO events ... ON CONFLICT (dedupe_key) DO NOTHING      -- dedupe
  → rule matching (deterministic):
        filter → conditions → cooldown → rate limit → quiet hours
        → autonomy level → budget
  → decision:
        ignore | deterministic action | notify | suggest task
        | start agent run (budgeted) | request approval
  → enqueue job (dedupe_key) → worker → notify (group / suppress) → audit
```

## Trigger types

Scheduled · recurring · deadline · incoming email (poll) · calendar · webhook ·
conditional (a query over SimAI state) · missing-response detection · goal
progress · external data change (RSS/HTTP diff) · user-defined monitoring rules.

## Rules

A rule is versioned data: `event_filter`, `conditions`, `action`, `cooldown`,
`rate_limit`, `priority`, `budget`, `enabled`. Rules are created by the user, or
proposed by the system and activated only after user approval.

## Autonomy levels

| Level | Allowed decisions |
|---|---|
| Passive | none. Only user-initiated runs. |
| Informative | notify |
| Suggestive | notify, suggest |
| Controlled autonomous | + agent runs with low-risk (read-only / reversible) tools |
| Advanced autonomous | + broader runs within the configured budget and permission envelope |

**No autonomy level bypasses the policy engine or mandatory approvals.** Autonomy
only narrows or widens the set of *decision types* the engine may take.

## Noise control

Event dedupe, per-rule cooldowns, rate limits, quiet hours (notifications are
deferred, not dropped), notification grouping, and suppression of repeats
(`notifications.dedupe_key`).

## Goals

Goals are user-created, or system-proposed and then user-approved. The agent cannot
create goals on its own. A goal links to monitoring rules and a budget. Its
progress is computed from its tasks and rules.
