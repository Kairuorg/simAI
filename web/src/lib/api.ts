export type Locale = "tr" | "en";

export interface User {
  id: string;
  email: string;
  locale: Locale;
  timezone: string;
}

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

const json = (body: unknown): RequestInit => ({ body: JSON.stringify(body) });
const mem = (id: string, rest = "") => `/api/memory/${encodeURIComponent(id)}${rest}`;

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
    apiFetch<User>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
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
};
