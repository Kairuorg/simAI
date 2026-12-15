import type { Snapshot } from "@simai/companion-protocol";

export type Locale = "tr" | "en";

export interface User {
  id: string;
  email: string;
  locale: Locale;
  timezone: string;
}

export type FactorMethod = "totp" | "passkey" | "recovery";

/** The password was right; a second factor is needed to finish signing in. */
export interface MfaRequired {
  mfa_required: true;
  mfa_token: string;
  methods: FactorMethod[];
}

export interface PasskeyInfo {
  id: string;
  name: string;
  created_at: string;
  last_used_at: string | null;
  backed_up: boolean;
}

export interface SecurityStatus {
  mfa_enabled: boolean;
  totp: boolean;
  passkeys: PasskeyInfo[];
  recovery_codes_left: number;
  passkey_for_risky_approvals: boolean;
  reauth_until: string | null;
  recommend_mfa: boolean;
  /** Present once, right after the first second factor is added. */
  recovery_codes?: string[] | null;
}

export interface SessionInfo {
  id: string;
  current: boolean;
  created_at: string;
  last_seen_at: string;
  ip: string | null;
  user_agent: string | null;
}

export interface WebAuthnChallenge {
  challenge_token: string;
  options: Record<string, unknown>;
}

export type WebAuthnProof = { challenge_token: string; credential: Record<string, unknown> };

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

const UNSAFE = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export function readCsrfToken(cookieString: string = document.cookie): string | null {
  for (const part of cookieString.split(";")) {
    const [rawName, ...rest] = part.trim().split("=");
    if (rawName === "simai_csrf" || rawName === "__Host-simai_csrf") {
      return decodeURIComponent(rest.join("="));
    }
  }
  return null;
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  if (init.body !== undefined) headers.set("Content-Type", "application/json");
  if (UNSAFE.has(method)) {
    const csrf = readCsrfToken();
    if (csrf) headers.set("X-CSRF-Token", csrf);
  }
  const response = await fetch(path, { ...init, method, headers, credentials: "same-origin" });
  if (response.status === 204) return undefined as T;
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const err = (body ?? {}) as { error?: string; message?: string };
    throw new ApiError(
      response.status,
      err.error ?? "http_error",
      err.message ?? response.statusText,
    );
  }
  return body as T;
}

export interface Profile {
  assistant_name: string;
  chat_model: string | null;
  effective_model: string;
  onboarding_completed: boolean;
}

/** Text style only; never read by the policy engine. Options are fixed server-side. */
export interface Personality {
  style: "professional" | "research" | "peer" | "everyday" | "minimal";
  formality: "sen" | "siz";
  length: "short" | "normal" | "detailed";
  humour: "none" | "light";
  greeting: boolean;
}

export interface Character {
  hair_style: "buns" | "braids" | "tails" | "bob";
  hair_color: "#5a3825" | "#2b1d14" | "#8a4b2a" | "#c9a063" | "#1f1f24";
  skin: "#e8b98f" | "#f3d2b3" | "#c68a5e" | "#8d5a3b";
  playfulness: "calm" | "playful";
  animation: "full" | "reduced" | "off";
  bubbles: boolean;
}

export const DEFAULT_CHARACTER: Character = {
  hair_style: "buns",
  hair_color: "#5a3825",
  skin: "#e8b98f",
  playfulness: "playful",
  animation: "full",
  bubbles: true,
};

export interface ModelInfo {
  id: string;
  label: string;
  provider: "anthropic" | "openai_compat";
  local: boolean;
  tools: boolean;
  known: boolean;
  available: boolean;
  reason: string | null;
  input_usd_per_mtok: string;
  output_usd_per_mtok: string;
  price_source: string;
}

export interface Models {
  default_model: string;
  fallback_models: string[];
  models: ModelInfo[];
}

export interface Conversation {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

export type MessageStatus = "ok" | "refusal" | "truncated" | "failed" | "cancelled";

export interface ChatMessage {
  id: string;
  conversation_id: string;
  role: "user" | "assistant";
  content: string;
  status: MessageStatus;
  run_id: string | null;
  created_at: string;
}

export type RunStatus =
  "queued" | "executing" | "awaiting_approval" | "completed" | "failed" | "cancelled";

export interface RunRef {
  id: string;
  status: RunStatus;
}

export interface RunError {
  kind: string;
  message: string;
}

export interface Approval {
  id: string;
  run_id: string;
  tool_call_id: string;
  tool_name: string;
  category: string;
  display: { params?: Record<string, unknown>; preview?: Record<string, unknown> | null };
  reason: string;
  status: "pending" | "approved" | "rejected" | "expired" | "used";
  created_at: string;
  expires_at: string;
  decided_at: string | null;
}

export interface ToolCallInfo {
  id: string;
  name: string;
  status: string;
  decision: string | null;
  rule: string | null;
  error: { kind?: string; message?: string } | null;
  approval_id: string | null;
}

export interface RunDetail {
  id: string;
  status: RunStatus;
  usage: { cost_usd?: string; model_calls?: number; last_model?: string | null };
  tainted: boolean;
  error: RunError | null;
  tool_calls: ToolCallInfo[];
  approvals: Approval[];
}

export interface AuditEntry {
  id: number;
  ts: string;
  actor: string;
  action: string;
  target: string | null;
  run_id: string | null;
  details: Record<string, unknown>;
}

export interface UsageRow {
  model: string;
  calls: number;
  errors: number;
  input_tokens: number;
  output_tokens: number;
  cost_estimated: string;
}

export interface UsageSummary {
  currency: "USD";
  estimated: boolean;
  today: { total: string; models: UsageRow[] };
  month: { total: string; models: UsageRow[] };
  limits: { daily_usd: string; run_usd: string; run_iterations: number };
}

export interface ReportRow {
  key: string;
  calls: number;
  errors: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  cost: string;
}

export type ReportGroup = "day" | "model" | "kind";

export interface UsageReport {
  currency: "USD";
  estimated: boolean;
  timezone: string;
  from: string;
  to: string;
  group: ReportGroup;
  total: Omit<ReportRow, "key">;
  rows: ReportRow[];
  month: { spent: string; projected: string; days_elapsed: number; days_in_month: number };
}

export function usageReportUrl(group: ReportGroup, format: "json" | "csv" = "json"): string {
  return `/api/activity/usage/report?${new URLSearchParams({ group, format }).toString()}`;
}

export type MemoryType = "preference" | "semantic" | "procedural" | "episodic";
export const MEMORY_TYPES: readonly MemoryType[] = [
  "preference",
  "semantic",
  "procedural",
  "episodic",
];
export type MemoryStatus = "pending" | "approved" | "superseded";
export type Sensitivity = "public" | "personal" | "confidential" | "restricted";

export interface MemoryConflict {
  id: string;
  kind: "possible_conflict" | "similar";
  score: number;
}

export interface MemoryItem {
  id: string;
  type: MemoryType;
  content: string;
  origin: "user_stated" | "inferred" | "imported";
  status: MemoryStatus;
  sensitivity: Sensitivity;
  confidence: number;
  source: Record<string, unknown>;
  tainted: boolean;
  version: number;
  superseded_by: string | null;
  conflicts: MemoryConflict[];
  expires_at: string | null;
  approved_at: string | null;
  last_used_at: string | null;
  created_at: string;
  updated_at: string;
  score?: number;
}

export interface MemoryVersion {
  version: number;
  type: MemoryType;
  content: string;
  sensitivity: Sensitivity;
  changed_by: string;
  created_at: string;
}

export interface MemorySettings {
  enabled: boolean;
  disabled_types: MemoryType[];
  embeddings: string | null;
  suppressions: { id: string; pattern: string; created_at: string }[];
}

export interface ContextItemRef {
  id: string;
  type: string;
  preview: string;
}

export type NotificationKind =
  "automation" | "automation.result" | "automation.failed" | "approval.needed" | string;
export type Priority = "low" | "normal" | "high";

export interface AppNotification {
  id: string;
  kind: NotificationKind;
  title: string;
  body: string;
  priority: Priority;
  count: number;
  source: Record<string, string | null>;
  link: string | null;
  read: boolean;
  created_at: string;
  delivered_at: string;
}

export type NotifyAction = { kind: "notify"; title: string; body?: string; priority?: Priority };
export type AgentRunAction = { kind: "agent_run"; prompt: string; title?: string | null };
export interface FollowupParams {
  keywords?: string[];
  label?: string;
  wait_days?: number;
  require_review?: boolean;
}
export type WorkflowAction = {
  kind: "workflow";
  workflow: "daily_briefing" | "quote_followup";
  title?: string | null;
  params?: FollowupParams;
};
export type AutomationAction = NotifyAction | AgentRunAction | WorkflowAction;

export type IntegrationStatus = "active" | "needs_reauth";
export type Capability = "calendar" | "gmail";

export interface IntegrationConnection {
  id: string;
  provider: string;
  account_label: string;
  scopes: string[];
  capabilities: Capability[];
  status: IntegrationStatus;
  last_health_at: string | null;
  last_error: string | null;
  created_at: string;
}

export interface IntegrationProvider {
  provider: "google";
  configured: boolean;
  connection: IntegrationConnection | null;
}

export interface Briefing {
  id: string;
  title: string;
  body: string;
  summary: "model" | "fallback" | null;
  created_at: string;
}

export type FollowupStatus = "drafted" | "replied" | "done" | "dismissed";

export interface Followup {
  id: string;
  recipient: string;
  subject: string;
  sent_at: string;
  thread_id: string;
  status: FollowupStatus;
  draft_subject: string | null;
  draft_body: string | null;
  draft_source: "model" | "template" | null;
  updated_at: string;
}

export type WorkflowName = "daily_briefing" | "quote_followup";

/** One item offered for review; quote follow-up adds the quote's details. */
export interface ApprovalItem {
  ref: string;
  label: string;
  subject?: string;
  recipient?: string;
  sent_at?: string;
  days?: string;
  snippet?: string;
}

export interface WorkflowRunView {
  id: string;
  workflow: WorkflowName | string;
  status:
    | "running"
    | "awaiting_model"
    | "awaiting_approval"
    | "completed"
    | "cancelled"
    | "expired"
    | "failed";
  created_at: string;
  finished_at: string | null;
  expires_at: string | null;
  summary?: { source: string | null; found: number | null; drafts: number | null };
  approval: {
    step: string;
    items: ApprovalItem[];
    approved: boolean | null;
    selected: string[];
  } | null;
}

export interface Automation {
  id: string;
  name: string;
  enabled: boolean;
  event_type: string;
  conditions: { path: string; op: string; value: unknown }[];
  action: AutomationAction;
  cooldown_seconds: number;
  max_per_day: number;
  goal_id: string | null;
  last_fired_at: string | null;
  schedule: {
    id: string;
    cron: string;
    timezone: string;
    enabled: boolean;
    next_run_at: string | null;
    last_fired_at: string | null;
  } | null;
  created_at: string;
}

export interface Firing {
  id: string;
  event_id: string;
  decision: "fired" | "skipped";
  reason: string;
  run_id: string | null;
  notification_id: string | null;
  created_at: string;
}

export type GoalStatus = "active" | "done" | "archived";

export interface Goal {
  id: string;
  title: string;
  description: string;
  status: GoalStatus;
  due_at: string | null;
  progress: number;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export type AutonomyLevel = "passive" | "informative" | "suggestive" | "controlled" | "advanced";
export const AUTONOMY_LEVELS: readonly AutonomyLevel[] = [
  "passive",
  "informative",
  "suggestive",
  "controlled",
  "advanced",
];

export interface ProactiveSettings {
  autonomy_level: AutonomyLevel;
  quiet_hours_start: string | null;
  quiet_hours_end: string | null;
}

const json = (body: unknown): RequestInit => ({ body: JSON.stringify(body) });
const mem = (id: string, rest = "") => `/api/memory/${encodeURIComponent(id)}${rest}`;
const auto = (id: string, rest = "") => `/api/automations/${encodeURIComponent(id)}${rest}`;
const goal = (id: string) => `/api/goals/${encodeURIComponent(id)}`;
const note = (id: string, rest = "") => `/api/notifications/${encodeURIComponent(id)}${rest}`;
const integ = (id: string, rest = "") => `/api/integrations/${encodeURIComponent(id)}${rest}`;
const feed = (id: string, rest = "") => `/api/feeds/${encodeURIComponent(id)}${rest}`;
const mcpServer = (id: string, rest = "") => `/api/mcp/servers/${encodeURIComponent(id)}${rest}`;
const mcpTool = (id: string, rest: string) => `/api/mcp/tools/${encodeURIComponent(id)}${rest}`;
const wfRun = (id: string, rest = "") => `/api/workflow-runs/${encodeURIComponent(id)}${rest}`;

export type FeedStatus = "active" | "error" | "paused";

export interface Feed {
  id: string;
  url: string;
  title: string;
  site_link: string | null;
  interval_minutes: number;
  status: FeedStatus;
  last_error: string | null;
  last_polled_at: string | null;
  items: number;
}

export interface FeedItem {
  id: string;
  feed_id: string;
  feed_title: string;
  title: string;
  link: string | null;
  summary: string;
  published_at: string | null;
}

export const FEED_ITEM_EVENT = "simai.feed.item";

/** Only absolute http(s) links are rendered (feed content is untrusted). */
export function safeHttpLink(link: string | null): string | null {
  if (!link) return null;
  try {
    const url = new URL(link);
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
  } catch {
    return null;
  }
}

export type McpToolStatus =
  "pending" | "enabled" | "disabled" | "changed" | "unsupported" | "removed";

export type McpCategory =
  "read_only" | "sensitive_read" | "reversible_write" | "external_comm" | "destructive";

export interface McpTool {
  id: string;
  name: string;
  local_name: string;
  title: string;
  description: string;
  input_schema: Record<string, unknown>;
  status: McpToolStatus;
  category: McpCategory | null;
  unsupported_reason: string | null;
}

export interface McpServer {
  id: string;
  name: string;
  url: string;
  auth: "none" | "bearer";
  protocol_version: string | null;
  status: "ok" | "error";
  last_error: string | null;
  last_checked_at: string | null;
  tools: McpTool[];
}

export interface PushDevice {
  id: string;
  label: string;
  service: string | null;
  created_at: string;
  last_success_at: string | null;
  failures: number;
}

export interface PushSubscriptionInput {
  endpoint: string;
  keys: { p256dh: string; auth: string };
  label: string;
}

export const api = {
  setupStatus: () => apiFetch<{ setup_required: boolean }>("/api/setup/status"),
  setup: (input: {
    setup_code: string;
    email: string;
    password: string;
    locale: Locale;
    timezone: string;
  }) => apiFetch<User>("/api/setup", { method: "POST", body: JSON.stringify(input) }),
  login: (email: string, password: string) =>
    apiFetch<User | MfaRequired>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  loginMfa: (mfa_token: string, method: "totp" | "recovery", code: string) =>
    apiFetch<User>("/api/auth/mfa", { method: "POST", ...json({ mfa_token, method, code }) }),
  passkeyLoginOptions: (mfa_token?: string) =>
    apiFetch<WebAuthnChallenge>("/api/auth/passkey/options", {
      method: "POST",
      ...json(mfa_token ? { mfa_token } : {}),
    }),
  passkeyLogin: (proof: WebAuthnProof) =>
    apiFetch<User>("/api/auth/passkey", { method: "POST", ...json(proof) }),
  security: () => apiFetch<SecurityStatus>("/api/security"),
  reauth: (input: { password?: string; code?: string }) =>
    apiFetch<SecurityStatus>("/api/security/reauth", { method: "POST", ...json(input) }),
  reauthPasskeyOptions: () =>
    apiFetch<WebAuthnChallenge>("/api/security/reauth/passkey/options", { method: "POST" }),
  reauthPasskey: (proof: WebAuthnProof) =>
    apiFetch<SecurityStatus>("/api/security/reauth/passkey", { method: "POST", ...json(proof) }),
  totpSetup: () =>
    apiFetch<{ secret: string; uri: string; qr: string }>("/api/security/totp/setup", {
      method: "POST",
    }),
  totpConfirm: (code: string) =>
    apiFetch<SecurityStatus>("/api/security/totp/confirm", { method: "POST", ...json({ code }) }),
  totpDisable: () => apiFetch<SecurityStatus>("/api/security/totp", { method: "DELETE" }),
  passkeyOptions: () =>
    apiFetch<WebAuthnChallenge>("/api/security/passkeys/options", { method: "POST" }),
  passkeyAdd: (proof: WebAuthnProof & { name: string }) =>
    apiFetch<SecurityStatus>("/api/security/passkeys", { method: "POST", ...json(proof) }),
  passkeyRemove: (id: string) =>
    apiFetch<SecurityStatus>(`/api/security/passkeys/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  recoveryCodes: () =>
    apiFetch<{ recovery_codes: string[] }>("/api/security/recovery-codes", { method: "POST" }),
  securitySettings: (passkey_for_risky_approvals: boolean) =>
    apiFetch<SecurityStatus>("/api/security/settings", {
      method: "PUT",
      ...json({ passkey_for_risky_approvals }),
    }),
  changePassword: (current_password: string, new_password: string) =>
    apiFetch<undefined>("/api/security/password", {
      method: "POST",
      ...json({ current_password, new_password }),
    }),
  sessions: () => apiFetch<SessionInfo[]>("/api/security/sessions"),
  revokeOtherSessions: () =>
    apiFetch<{ revoked: number }>("/api/security/sessions/revoke-others", { method: "POST" }),
  revokeSession: (id: string) =>
    apiFetch<undefined>(`/api/security/sessions/${encodeURIComponent(id)}`, { method: "DELETE" }),
  approvalPasskeyOptions: (id: string) =>
    apiFetch<WebAuthnChallenge>(`/api/approvals/${encodeURIComponent(id)}/passkey-options`, {
      method: "POST",
    }),
  approveWithPasskey: (id: string, proof: WebAuthnProof) =>
    apiFetch<Approval>(`/api/approvals/${encodeURIComponent(id)}/approve`, {
      method: "POST",
      ...json(proof),
    }),
  logout: () => apiFetch<undefined>("/api/auth/logout", { method: "POST" }),
  me: async (): Promise<User | null> => {
    try {
      return await apiFetch<User>("/api/auth/me");
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return null;
      throw e;
    }
  },
  profile: () => apiFetch<Profile>("/api/profile"),
  saveProfile: (input: { assistant_name: string; chat_model: string | null }) =>
    apiFetch<Profile>("/api/profile", { method: "PUT", ...json(input) }),
  models: () => apiFetch<Models>("/api/models"),
  conversations: () => apiFetch<Conversation[]>("/api/conversations"),
  createConversation: () =>
    apiFetch<Conversation>("/api/conversations", { method: "POST", ...json({}) }),
  conversation: (id: string) =>
    apiFetch<{ conversation: Conversation; messages: ChatMessage[]; active_run: RunRef | null }>(
      `/api/conversations/${encodeURIComponent(id)}`,
    ),
  deleteConversation: (id: string) =>
    apiFetch<undefined>(`/api/conversations/${encodeURIComponent(id)}`, { method: "DELETE" }),
  postMessage: (conversationId: string, content: string) =>
    apiFetch<{ message: ChatMessage; run: RunRef }>(
      `/api/conversations/${encodeURIComponent(conversationId)}/messages`,
      { method: "POST", ...json({ content }) },
    ),
  run: (id: string) => apiFetch<RunDetail>(`/api/runs/${encodeURIComponent(id)}`),
  cancelRun: (id: string) =>
    apiFetch<RunRef>(`/api/runs/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
  decideApproval: (id: string, verdict: "approve" | "reject") =>
    apiFetch<Approval>(`/api/approvals/${encodeURIComponent(id)}/${verdict}`, { method: "POST" }),
  audit: (limit = 100) => apiFetch<AuditEntry[]>(`/api/activity/audit?limit=${limit}`),
  verifyAudit: () =>
    apiFetch<{ ok: boolean; checked: number; first_bad_id: number | null }>(
      "/api/activity/audit/verify",
    ),
  usage: () => apiFetch<UsageSummary>("/api/activity/usage"),
  usageReport: (group: ReportGroup) => apiFetch<UsageReport>(usageReportUrl(group)),
  memories: (filter: { status?: MemoryStatus; type?: MemoryType; q?: string } = {}) => {
    const params = new URLSearchParams();
    for (const [k, v] of Object.entries(filter)) if (v) params.set(k, v);
    const qs = params.toString();
    return apiFetch<MemoryItem[]>(`/api/memory${qs ? `?${qs}` : ""}`);
  },
  memory: (id: string) => apiFetch<MemoryItem & { versions: MemoryVersion[] }>(mem(id)),
  createMemory: (input: { content: string; type: MemoryType; sensitivity: Sensitivity }) =>
    apiFetch<MemoryItem>("/api/memory", { method: "POST", ...json(input) }),
  updateMemory: (
    id: string,
    input: { content?: string; type?: MemoryType; sensitivity?: Sensitivity },
  ) => apiFetch<MemoryItem>(mem(id), { method: "PATCH", ...json(input) }),
  approveMemory: (id: string, supersede: string[] = []) =>
    apiFetch<MemoryItem>(mem(id, "/approve"), { method: "POST", ...json({ supersede }) }),
  rejectMemory: (id: string) => apiFetch<undefined>(mem(id, "/reject"), { method: "POST" }),
  deleteMemory: (id: string) => apiFetch<undefined>(mem(id), { method: "DELETE" }),
  memorySettings: () => apiFetch<MemorySettings>("/api/memory/settings"),
  saveMemorySettings: (input: { enabled: boolean; disabled_types: MemoryType[] }) =>
    apiFetch<MemorySettings>("/api/memory/settings", { method: "PUT", ...json(input) }),
  addSuppression: (pattern: string) =>
    apiFetch<{ id: string; pattern: string }>("/api/memory/suppressions", {
      method: "POST",
      ...json({ pattern }),
    }),
  deleteSuppression: (id: string) =>
    apiFetch<undefined>(`/api/memory/suppressions/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  companionSnapshot: () => apiFetch<Snapshot>("/api/companion/snapshot"),
  companionSeen: () => apiFetch<undefined>("/api/companion/seen", { method: "POST" }),
  personality: () => apiFetch<Personality>("/api/profile/personality"),
  savePersonality: (value: Personality) =>
    apiFetch<Personality>("/api/profile/personality", {
      method: "PUT",
      body: JSON.stringify(value),
    }),
  character: () => apiFetch<Character>("/api/profile/character"),
  saveCharacter: (value: Character) =>
    apiFetch<Character>("/api/profile/character", {
      method: "PUT",
      body: JSON.stringify(value),
    }),
  approvals: (status?: "pending") =>
    apiFetch<Approval[]>(`/api/approvals${status ? `?status=${status}` : ""}`),
  notifications: () =>
    apiFetch<{ unread: number; items: AppNotification[] }>("/api/notifications?limit=100"),
  unreadCount: () => apiFetch<{ unread: number }>("/api/notifications/unread-count"),
  readNotification: (id: string) => apiFetch<undefined>(note(id, "/read"), { method: "POST" }),
  readAllNotifications: () =>
    apiFetch<{ marked: number }>("/api/notifications/read-all", { method: "POST" }),
  deleteNotification: (id: string) => apiFetch<undefined>(note(id), { method: "DELETE" }),
  pushKey: () => apiFetch<{ public_key: string }>("/api/push/key"),
  pushDevices: () => apiFetch<{ subscriptions: PushDevice[] }>("/api/push/subscriptions"),
  pushSubscribe: (input: PushSubscriptionInput) =>
    apiFetch<PushDevice>("/api/push/subscriptions", {
      method: "POST",
      body: JSON.stringify(input),
    }),
  pushRemove: (endpoint: string) =>
    apiFetch<undefined>("/api/push/subscriptions/remove", {
      method: "POST",
      body: JSON.stringify({ endpoint }),
    }),
  pushRemoveDevice: (id: string) =>
    apiFetch<undefined>(`/api/push/subscriptions/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  pushTest: (endpoint?: string) =>
    apiFetch<{ sent: number; failed: number; removed: number }>("/api/push/test", {
      method: "POST",
      body: JSON.stringify(endpoint ? { endpoint } : {}),
    }),
  feeds: () => apiFetch<Feed[]>("/api/feeds"),
  addFeed: (url: string, interval_minutes: number) =>
    apiFetch<Feed>("/api/feeds", { method: "POST", ...json({ url, interval_minutes }) }),
  updateFeed: (id: string, input: { interval_minutes?: number; paused?: boolean }) =>
    apiFetch<Feed>(feed(id), { method: "PATCH", ...json(input) }),
  refreshFeed: (id: string) =>
    apiFetch<{ status: string }>(feed(id, "/refresh"), { method: "POST" }),
  deleteFeed: (id: string) => apiFetch<undefined>(feed(id), { method: "DELETE" }),
  feedItems: (filter: { feed_id?: string; q?: string } = {}) => {
    const params = new URLSearchParams({ limit: "50" });
    if (filter.feed_id) params.set("feed_id", filter.feed_id);
    if (filter.q) params.set("q", filter.q);
    return apiFetch<FeedItem[]>(`/api/feeds/items?${params.toString()}`);
  },
  mcpServers: () =>
    apiFetch<{ servers: McpServer[]; categories: McpCategory[] }>("/api/mcp/servers"),
  addMcpServer: (input: { name: string; url: string; token?: string }) =>
    apiFetch<McpServer>("/api/mcp/servers", { method: "POST", ...json(input) }),
  refreshMcpServer: (id: string) =>
    apiFetch<McpServer>(mcpServer(id, "/refresh"), { method: "POST" }),
  removeMcpServer: (id: string) => apiFetch<undefined>(mcpServer(id), { method: "DELETE" }),
  enableMcpTool: (id: string, category: McpCategory) =>
    apiFetch<McpTool>(mcpTool(id, "/enable"), { method: "POST", ...json({ category }) }),
  disableMcpTool: (id: string) => apiFetch<McpTool>(mcpTool(id, "/disable"), { method: "POST" }),
  automations: () => apiFetch<Automation[]>("/api/automations"),
  createAutomation: (input: {
    name: string;
    action: AutomationAction;
    cron?: string;
    timezone?: string;
    event_type?: string;
    conditions?: { path: string; op: string; value: unknown }[];
    max_per_day?: number;
    cooldown_seconds?: number;
  }) => apiFetch<Automation>("/api/automations", { method: "POST", ...json(input) }),
  updateAutomation: (
    id: string,
    input: Partial<{ name: string; enabled: boolean; cron: string; action: AutomationAction }>,
  ) => apiFetch<Automation>(auto(id), { method: "PATCH", ...json(input) }),
  deleteAutomation: (id: string) => apiFetch<undefined>(auto(id), { method: "DELETE" }),
  runAutomation: (id: string) =>
    apiFetch<{ event_id: string }>(auto(id, "/run"), { method: "POST" }),
  firings: (id: string) => apiFetch<Firing[]>(auto(id, "/firings")),
  goals: () => apiFetch<Goal[]>("/api/goals"),
  createGoal: (input: {
    title: string;
    description: string;
    due_at: string | null;
    remind: boolean;
  }) => apiFetch<Goal>("/api/goals", { method: "POST", ...json(input) }),
  updateGoal: (
    id: string,
    input: Partial<{
      title: string;
      progress: number;
      status: GoalStatus;
      due_at: string;
      clear_due: boolean;
    }>,
  ) => apiFetch<Goal>(goal(id), { method: "PATCH", ...json(input) }),
  deleteGoal: (id: string) => apiFetch<undefined>(goal(id), { method: "DELETE" }),
  proactiveSettings: () => apiFetch<ProactiveSettings>("/api/proactive/settings"),
  saveProactiveSettings: (input: ProactiveSettings) =>
    apiFetch<ProactiveSettings>("/api/proactive/settings", { method: "PUT", ...json(input) }),
  integrations: () => apiFetch<{ providers: IntegrationProvider[] }>("/api/integrations"),
  connectIntegration: (provider: "google", capabilities: Capability[]) =>
    apiFetch<{ url: string }>(integ(provider, "/connect"), {
      method: "POST",
      ...json({ capabilities }),
    }),
  checkIntegration: (id: string) =>
    apiFetch<IntegrationConnection>(integ(id, "/check"), { method: "POST" }),
  disconnectIntegration: (id: string) => apiFetch<undefined>(integ(id), { method: "DELETE" }),
  latestBriefing: () => apiFetch<{ briefing: Briefing | null }>("/api/briefings/latest"),
  waitingWorkflows: () => apiFetch<WorkflowRunView[]>("/api/workflow-runs/waiting"),
  workflowRun: (id: string) => apiFetch<WorkflowRunView>(wfRun(id)),
  decideWorkflow: (id: string, approve: boolean, selected: string[]) =>
    apiFetch<WorkflowRunView>(wfRun(id, "/decision"), {
      method: "POST",
      ...json({ approve, selected }),
    }),
  followups: (includeClosed = false) =>
    apiFetch<Followup[]>(`/api/followups${includeClosed ? "?include_closed=true" : ""}`),
  updateFollowup: (
    id: string,
    patch: Partial<{ status: "done" | "dismissed"; draft_subject: string; draft_body: string }>,
  ) =>
    apiFetch<Followup>(`/api/followups/${encodeURIComponent(id)}`, {
      method: "PATCH",
      ...json(patch),
    }),
  latestWorkflow: (workflow: WorkflowName) =>
    apiFetch<{ run: WorkflowRunView | null }>(
      `/api/workflow-runs/latest?workflow=${encodeURIComponent(workflow)}`,
    ),
};

const EMAIL_RE = /^[^\s@<>"']{1,64}@[^\s@<>"']{1,255}$/;

/** ``authuser`` picks the connected Google account when several are signed in. */
function gmailBase(account?: string | null): string {
  return account && EMAIL_RE.test(account)
    ? `https://mail.google.com/mail/?authuser=${encodeURIComponent(account)}`
    : "https://mail.google.com/mail/u/0/?";
}

/** Opens the quote's thread in Gmail; ids are checked so nothing else can be linked. */
export function gmailThreadUrl(threadId: string, account?: string | null): string | null {
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(threadId)) return null;
  return `${gmailBase(account).replace(/[?&]$/, "")}#all/${threadId}`;
}

/** Gmail's compose window with recipient, subject and body filled in. The owner sends it;
 * SimAI needs no send permission for this. */
export function gmailComposeUrl(
  draft: { to: string; subject: string; body: string },
  account?: string | null,
): string | null {
  if (!EMAIL_RE.test(draft.to)) return null;
  const base = gmailBase(account);
  const sep = base.endsWith("?") ? "" : "&";
  const q = [
    "view=cm",
    "fs=1",
    `to=${encodeURIComponent(draft.to)}`,
    `su=${encodeURIComponent(draft.subject)}`,
    `body=${encodeURIComponent(draft.body)}`,
  ].join("&");
  return `${base}${sep}${q}`;
}

/** Only an https Google consent page (or a local fake in dev/E2E) may be opened. */
export function isSafeConsentUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    if (parsed.protocol === "https:") return parsed.hostname === "accounts.google.com";
    return parsed.protocol === "http:" && ["localhost", "127.0.0.1"].includes(parsed.hostname);
  } catch {
    return false;
  }
}

/** Daily schedule as cron: minute hour * * (every day | Mon-Fri). */
export function dailyCron(time: string, weekdaysOnly: boolean): string {
  const match = /^([01]\d|2[0-3]):([0-5]\d)$/.exec(time);
  if (!match) throw new Error("invalid time");
  return `${Number(match[2])} ${Number(match[1])} * * ${weekdaysOnly ? "1-5" : "*"}`;
}

/** The reverse of dailyCron, for display; null for any other expression. */
export function parseDailyCron(cron: string): { time: string; weekdaysOnly: boolean } | null {
  const match = /^(\d{1,2}) (\d{1,2}) \* \* (\*|1-5)$/.exec(cron.trim());
  if (!match) return null;
  const [, minute = "", hour = "", days = ""] = match;
  const pad = (v: string) => v.padStart(2, "0");
  return { time: `${pad(hour)}:${pad(minute)}`, weekdaysOnly: days === "1-5" };
}

/** "teklif, fiyat teklifi" → ["teklif", "fiyat teklifi"] (validated again by the server). */
export function parseKeywords(text: string): string[] {
  const seen = new Set<string>();
  for (const part of text.split(",")) {
    const word = part.trim();
    if (word) seen.add(word);
  }
  return [...seen].slice(0, 10);
}
