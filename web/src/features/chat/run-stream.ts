import type { ChatMessage, ContextItemRef, RunError, RunStatus } from "@/lib/api";

/** Live view of one agent run, built from the SSE events of /api/runs/{id}/events. */
export interface LiveTool {
  toolCallId: string;
  name: string;
  status: string;
  isError: boolean;
}

export interface LiveApproval {
  approvalId: string;
  toolName: string;
  category: string;
  display: { params?: Record<string, unknown>; preview?: Record<string, unknown> | null };
  expiresAt: string;
}

export interface RunView {
  runId: string;
  status: RunStatus;
  text: string;
  tools: LiveTool[];
  approvals: LiveApproval[];
  /** Memories the Context Engine added to this turn ("context.used"). */
  context: ContextItemRef[];
  error: RunError | null;
  message: ChatMessage | null;
  costUsd: string | null;
  lastSeq: number;
}

export interface RunEventIn {
  type: string;
  seq: number | null;
  data: Record<string, unknown>;
}

export const TERMINAL: ReadonlySet<RunStatus> = new Set(["completed", "failed", "cancelled"]);

/** The server closes the stream on these; the client must close too (or EventSource retries). */
export function streamEnds(status: RunStatus): boolean {
  return TERMINAL.has(status) || status === "awaiting_approval";
}

export function initialRun(runId: string, status: RunStatus = "queued"): RunView {
  return {
    runId,
    status,
    text: "",
    tools: [],
    approvals: [],
    context: [],
    error: null,
    message: null,
    costUsd: null,
    lastSeq: 0,
  };
}

const str = (v: unknown): string => (typeof v === "string" ? v : "");

export function applyEvent(view: RunView, event: RunEventIn): RunView {
  if (event.seq !== null && event.seq <= view.lastSeq) return view; // duplicate after resume
  const next: RunView = { ...view, lastSeq: event.seq ?? view.lastSeq };
  const d = event.data;
  switch (event.type) {
    case "run.status": {
      next.status = str(d.status) as RunStatus;
      if (d.error && typeof d.error === "object") next.error = d.error as RunError;
      if (next.status === "queued" || next.status === "executing") next.approvals = [];
      return next;
    }
    case "text.delta":
      next.text = view.text + str(d.text);
      return next;
    case "run.recovered":
      // A new worker resumed the run from its checkpoint; the interrupted model turn
      // is streamed again from the start, so drop the partial text.
      next.text = "";
      return next;
    case "tool.call": {
      const tool: LiveTool = {
        toolCallId: str(d.tool_call_id),
        name: str(d.name),
        status: str(d.status),
        isError: d.is_error === true,
      };
      const others = view.tools.filter((t) => t.toolCallId !== tool.toolCallId);
      next.tools = [...others, tool];
      return next;
    }
    case "approval.requested": {
      const approval: LiveApproval = {
        approvalId: str(d.approval_id),
        toolName: str(d.tool_name),
        category: str(d.category),
        display: (d.display ?? {}) as LiveApproval["display"],
        expiresAt: str(d.expires_at),
      };
      next.approvals = [
        ...view.approvals.filter((a) => a.approvalId !== approval.approvalId),
        approval,
      ];
      return next;
    }
    case "context.used":
      next.context = Array.isArray(d.items) ? (d.items as ContextItemRef[]) : [];
      return next;
    case "usage":
      next.costUsd = typeof d.cost_usd === "string" ? d.cost_usd : view.costUsd;
      return next;
    case "message.created":
      next.message = d as unknown as ChatMessage;
      return next;
    default:
      return next;
  }
}

export const EVENT_TYPES = [
  "run.status",
  "text.delta",
  "run.recovered",
  "tool.call",
  "approval.requested",
  "context.used",
  "usage",
  "message.created",
] as const;

/**
 * Subscribe to a run's events. Resumes after `after` (the last seen sequence number).
 * Returns a function that closes the stream.
 */
export function subscribeRun(
  runId: string,
  after: number,
  onEvent: (event: RunEventIn) => void,
  onError: () => void,
): () => void {
  const source = new EventSource(`/api/runs/${encodeURIComponent(runId)}/events?after=${after}`, {
    withCredentials: true,
  });
  const handler = (type: string) => (raw: Event) => {
    const msg = raw as MessageEvent<string>;
    let data: Record<string, unknown>;
    try {
      data = JSON.parse(msg.data) as Record<string, unknown>;
    } catch {
      return;
    }
    const seq = msg.lastEventId ? Number(msg.lastEventId) : null;
    onEvent({ type, seq: Number.isFinite(seq) ? seq : null, data });
    if (type === "run.status" && streamEnds(str(data.status) as RunStatus)) source.close();
  };
  for (const type of EVENT_TYPES) source.addEventListener(type, handler(type));
  source.onerror = () => {
    if (source.readyState === EventSource.CLOSED) onError();
  };
  return () => source.close();
}
