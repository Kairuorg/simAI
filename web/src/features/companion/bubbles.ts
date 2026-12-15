import type { Envelope, EventDataMap } from "@simai/companion-protocol";
import type { MessageKey } from "@/i18n/tr";

/**
 * Speech bubbles from stream events. Each links to the task, notification or approval it
 * is about. Pure functions: the provider decides timing and preferences.
 */

export const BUBBLE_MS = 8_000;

export interface Bubble {
  key: string;
  kind: "notification" | "approval" | "failed" | "done";
  /** Text from the server (a notification title) or a message key. */
  text: { raw: string } | { key: MessageKey; vars?: Record<string, string> };
  link: string;
  /** Bubbles that arrived while this one was showing (merged into it). */
  more: number;
  until: number;
}

const DONE_KINDS = new Set(["chat", "workflow"]);

/** The bubble for an event, or null if this event does not speak. */
export function bubbleFor(env: Envelope, now: number): Bubble | null {
  const base = { key: String(env.id ?? env.occurred_at), more: 0, until: now + BUBBLE_MS };
  switch (env.type) {
    case "notification.created": {
      const d = env.data as unknown as EventDataMap["notification.created"];
      if (d.priority === "low" || Date.parse(d.deliver_after) > now) return null;
      return {
        ...base,
        kind: "notification",
        text: { raw: d.title },
        link: d.link ?? "/notifications",
      };
    }
    case "approval.requested": {
      const d = env.data as unknown as EventDataMap["approval.requested"];
      return {
        ...base,
        kind: "approval",
        text: d.title ? { raw: d.title } : { key: "companion.bubble.approval" },
        link: d.link,
      };
    }
    case "task.failed": {
      const d = env.data as unknown as EventDataMap["task.failed"];
      if (d.status !== "failed") return null; // cancelled or expired by the owner's choice
      return {
        ...base,
        kind: "failed",
        text: { key: "companion.bubble.failed" },
        link: d.link ?? "/activity",
      };
    }
    case "task.completed": {
      const d = env.data as unknown as EventDataMap["task.completed"];
      if (!DONE_KINDS.has(d.kind)) return null;
      const key: MessageKey =
        d.kind === "chat" ? "companion.bubble.chatDone" : "companion.bubble.workflowDone";
      return { ...base, kind: "done", text: { key }, link: d.link ?? "/" };
    }
    default:
      return null;
  }
}

export interface BubbleGate {
  enabled: boolean;
  quiet: boolean;
  /** Where the user is now (pathname + search): no bubble about the page they look at. */
  here: string;
}

export function allowed(bubble: Bubble, gate: BubbleGate): boolean {
  if (!gate.enabled || gate.quiet) return false;
  return bubble.link !== gate.here;
}

/** Bubbles arriving close together merge: the newest shows, with a count of the rest. */
export function merge(current: Bubble | null, incoming: Bubble, now: number): Bubble {
  if (current === null || current.until <= now) return incoming;
  return { ...incoming, more: current.more + 1 };
}
