# Data Model (proposed)

PostgreSQL 17/18 with pgvector. IDs are UUIDv7. Every top-level aggregate has an
`owner_id` column. This keeps multi-user possible later without building tenancy
logic now. Timestamps are `timestamptz`.

## Identity and configuration

| Table | Key columns |
|---|---|
| `users` | id, email, password_hash (argon2id), locale, timezone, created_at |
| `sessions` | id (hash of token), user_id, created_at, expires_at, last_seen_at, ip, user_agent, revoked_at |
| `assistant_profiles` | owner_id, assistant_name, autonomy_level, quiet_hours, locale, timezone, memory_enabled |
| `secrets` | id, owner_id, kind, label, ciphertext, nonce, key_version, created_at, rotated_at |
| `model_endpoints` | id, provider, base_url, secret_id, enabled, max_data_class, health_state, last_health_at |
| `model_catalog` | id, endpoint_id, model_name, capabilities jsonb, context_window, price_in, price_out, price_source, price_updated_at |
| `routing_rules` | id, task_kind, primary_model_id, fallback_model_ids[], max_data_class |
| `budgets` | id, scope (daily/monthly/task/run), limit_amount, currency, action_on_exceed |

## Conversation and execution

| Table | Key columns |
|---|---|
| `conversations` | id, owner_id, title, created_at, archived_at |
| `messages` | id, conversation_id, role, content, data_class, run_id, created_at |
| `runs` | id, trace_id, kind, status, task_id, goal_id, trigger_event_id, budgets jsonb, usage jsonb, tainted bool, checkpoint jsonb, lease_owner, lease_expires_at, started_at, ended_at, error jsonb |
| `run_steps` | id, run_id, seq, type (model_call/tool_call/plan/verify), status, input_ref, output_ref, duration_ms |
| `tool_calls` | id, run_id, step_id, tool_name, tool_version, schema_hash, params jsonb (redacted), params_hash, **idempotency_key UNIQUE**, status, policy_decision_id, approval_id, result_ref, external_ref, started_at, ended_at |
| `policy_decisions` | id, tool_call_id, decision, rule_id, reason, evaluated_at |
| `approvals` | id, tool_call_id, task_id, action_hash, proposed_action jsonb, reason, target, risk_level, status, expires_at, decided_at, used_at |
| `context_snapshots` | id, run_id, step_id, endpoint_id, items jsonb (IDs only), total_tokens |
| `usage_ledger` | id, run_id, endpoint_id, model_name, input_tokens, output_tokens, cached_tokens, cost_estimated, cost_reported, created_at |

`tool_calls.status`: proposed → denied | awaiting_approval → approved → executing →
succeeded | failed | uncertain.

## Tasks, goals, workflows

| Table | Key columns |
|---|---|
| `tasks` | id, parent_id, goal_id, owner_id, trigger_source, title, state, plan jsonb, progress, budget, cost, result jsonb, error jsonb, created/started/completed_at |
| `task_dependencies` | task_id, depends_on_task_id |
| `goals` | id, owner_id, description, priority, success_criteria, monitoring_schedule, integrations[], state, progress, deadline, required_permissions, budget, notification_policy, completion_criteria, origin (user/proposed), approved_at |
| `workflows` | id, name, version, definition jsonb, status |
| `workflow_runs` | id, workflow_id, version, status, step_states jsonb |

## Queue, schedules, events

| Table | Key columns |
|---|---|
| `jobs` | id, queue, kind, payload jsonb, status, priority, run_after, attempts, max_attempts, lease_owner, lease_until, **dedupe_key UNIQUE (nullable)**, last_error |
| `schedules` | id, kind, cron, timezone, target_type, target_id, next_run_at, last_run_at, enabled |
| `events` | id, type, schema_version, source, occurred_at, received_at, **dedupe_key UNIQUE**, data_class, subject_ref, payload jsonb, processed_at |
| `rules` | id, version, event_filter jsonb, conditions jsonb, action jsonb, cooldown, rate_limit, priority, enabled, origin, approved_at |

## Memory

| Table | Key columns |
|---|---|
| `memory_items` | see MEMORY_DESIGN.md; plus `tsv tsvector GENERATED` |
| `memory_versions` | memory_id, version, content, changed_by, reason, created_at |
| `memory_embeddings` | memory_id, model_id, embedding vector(N), created_at (HNSW index per model) |
| `entities` | id, kind, name, aliases[] |
| `memory_entities` | memory_id, entity_id, relation |
| `memory_suppressions` | id, kind (entity/topic/pattern), value, created_at |

## Integrations, notifications, artifacts, audit, evals

| Table | Key columns |
|---|---|
| `integrations` | id, provider, account_label, scopes[], status, secret_id, last_health_at, revoked_at |
| `mcp_servers` | id, transport, url, auth_secret_id, enabled, status |
| `mcp_tools` | server_id, name, schema jsonb, schema_hash, approved_hash, status |
| `notifications` | id, kind, priority, title, body, link, dedupe_key, group_key, status, channel, attempts, delivered_at |
| `push_subscriptions` | id, endpoint, keys jsonb, created_at |
| `artifacts` | id, task_id, kind, mime, version, storage_key, size, sha256, provenance jsonb, created_at |
| `audit_log` | id, ts, actor, action, target, run_id, trace_id, details jsonb (redacted), prev_hash, hash |
| `eval_runs` / `eval_results` | suite, version, model, metrics jsonb, created_at |

`audit_log` is append-only: the application DB role has INSERT/SELECT but not
UPDATE/DELETE. A hash chain makes tampering evident. Retention is set by policy
(default 180 days).
