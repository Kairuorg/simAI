import type { Envelope } from "@simai/companion-protocol";
import { describe, expect, it } from "vitest";
import { BUBBLE_MS, allowed, bubbleFor, merge } from "./bubbles";

const NOW = Date.parse("2026-12-15T09:00:00Z");
const env = (id: number, type: string, data: Record<string, unknown>): Envelope => ({
  v: 1,
  id,
  type,
  occurred_at: "2026-12-15T09:00:00Z",
  data,
});

describe("bubbleFor", () => {
  it("links each bubble to what it is about", () => {
    const note = bubbleFor(
      env(1, "notification.created", {
        notification_id: "n1",
        kind: "feed",
        priority: "normal",
        title: "Yeni haber",
        link: "/feeds",
        deliver_after: "2026-12-15T08:59:00Z",
      }),
      NOW,
    );
    expect(note).toMatchObject({
      kind: "notification",
      text: { raw: "Yeni haber" },
      link: "/feeds",
    });
    expect(note?.until).toBe(NOW + BUBBLE_MS);

    const approval = bubbleFor(
      env(2, "approval.requested", { approval_id: "a", link: "/chat?c=1" }),
      NOW,
    );
    expect(approval).toMatchObject({ kind: "approval", link: "/chat?c=1" });
    expect(approval?.text).toEqual({ key: "companion.bubble.approval" });

    const review = bubbleFor(
      env(3, "approval.requested", {
        workflow_run_id: "w",
        title: "3 teklif",
        link: "/workflows/w",
      }),
      NOW,
    );
    expect(review?.text).toEqual({ raw: "3 teklif" });

    const failed = bubbleFor(
      env(4, "task.failed", { task_id: "t", kind: "chat", status: "failed", link: "/chat?c=1" }),
      NOW,
    );
    expect(failed).toMatchObject({ kind: "failed", link: "/chat?c=1" });

    const done = bubbleFor(
      env(5, "task.completed", {
        task_id: "w",
        kind: "workflow",
        status: "completed",
        link: "/workflows/w",
      }),
      NOW,
    );
    expect(done).toMatchObject({ kind: "done", text: { key: "companion.bubble.workflowDone" } });
  });

  it("stays silent for low priority, delayed, cancelled and background work", () => {
    const quietNote = {
      notification_id: "n",
      kind: "k",
      title: "x",
      deliver_after: "2026-12-15T08:00:00Z",
    };
    expect(
      bubbleFor(env(1, "notification.created", { ...quietNote, priority: "low" }), NOW),
    ).toBeNull();
    const later = { ...quietNote, priority: "normal", deliver_after: "2026-12-15T22:00:00Z" };
    expect(bubbleFor(env(2, "notification.created", later), NOW)).toBeNull();
    expect(
      bubbleFor(env(3, "task.failed", { task_id: "t", kind: "chat", status: "cancelled" }), NOW),
    ).toBeNull();
    expect(
      bubbleFor(
        env(4, "task.completed", { task_id: "t", kind: "briefing", status: "completed" }),
        NOW,
      ),
    ).toBeNull();
    expect(
      bubbleFor(env(5, "task.progress", { task_id: "t", kind: "chat", activity: "reading" }), NOW),
    ).toBeNull();
  });
});

describe("gate and merge", () => {
  const made = bubbleFor(
    env(2, "approval.requested", { approval_id: "a", link: "/chat?c=1" }),
    NOW,
  );
  if (!made) throw new Error("expected a bubble");
  const bubble = made;

  it("respects the setting, quiet hours and the page the user is on", () => {
    expect(allowed(bubble, { enabled: true, quiet: false, here: "/" })).toBe(true);
    expect(allowed(bubble, { enabled: false, quiet: false, here: "/" })).toBe(false);
    expect(allowed(bubble, { enabled: true, quiet: true, here: "/" })).toBe(false);
    expect(allowed(bubble, { enabled: true, quiet: false, here: "/chat?c=1" })).toBe(false);
  });

  it("merges bubbles that arrive while one is showing", () => {
    const second = { ...bubble, key: "3" };
    expect(merge(null, bubble, NOW).more).toBe(0);
    expect(merge(bubble, second, NOW + 1000)).toMatchObject({ key: "3", more: 1 });
    expect(merge(bubble, second, NOW + BUBBLE_MS).more).toBe(0); // the first one had ended
  });
});
