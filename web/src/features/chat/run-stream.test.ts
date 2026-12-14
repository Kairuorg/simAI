import { afterEach, describe, expect, it, vi } from "vitest";
import { applyEvent, initialRun, streamEnds, subscribeRun, type RunEventIn } from "./run-stream";

const ev = (type: string, seq: number | null, data: Record<string, unknown>): RunEventIn => ({
  type,
  seq,
  data,
});

describe("applyEvent", () => {
  it("records the memories used as context", () => {
    const items = [{ id: "m1", type: "preference", preview: "Vejetaryenim." }];
    let v = applyEvent(initialRun("r1"), ev("context.used", 2, { items }));
    expect(v.context).toEqual(items);
    v = applyEvent(v, ev("context.used", 3, { items: "bogus" }));
    expect(v.context).toEqual([]);
  });

  it("accumulates text, tools, usage and the final message", () => {
    let v = initialRun("r1");
    v = applyEvent(v, ev("run.status", 1, { status: "executing" }));
    v = applyEvent(v, ev("text.delta", 2, { text: "Mer" }));
    v = applyEvent(v, ev("text.delta", 3, { text: "haba" }));
    v = applyEvent(
      v,
      ev("tool.call", 4, {
        tool_call_id: "t1",
        name: "time_now",
        status: "succeeded",
        is_error: false,
      }),
    );
    v = applyEvent(v, ev("usage", 5, { cost_usd: "0.0008" }));
    v = applyEvent(
      v,
      ev("message.created", 6, { id: "m1", role: "assistant", content: "Merhaba" }),
    );
    v = applyEvent(v, ev("run.status", 7, { status: "completed", error: null }));
    expect(v.text).toBe("Merhaba");
    expect(v.tools).toEqual([
      { toolCallId: "t1", name: "time_now", status: "succeeded", isError: false },
    ]);
    expect(v.costUsd).toBe("0.0008");
    expect(v.message?.id).toBe("m1");
    expect(v.status).toBe("completed");
    expect(v.lastSeq).toBe(7);
  });

  it("drops partial text when a crashed run is resumed by another worker", () => {
    let v = applyEvent(initialRun("r1"), ev("text.delta", 2, { text: "Yarım" }));
    v = applyEvent(v, ev("run.recovered", 3, {}));
    v = applyEvent(v, ev("text.delta", 4, { text: "Tam cevap" }));
    expect(v.text).toBe("Tam cevap");
  });

  it("ignores replayed events after a resume", () => {
    let v = applyEvent(initialRun("r1"), ev("text.delta", 1, { text: "a" }));
    v = applyEvent(v, ev("text.delta", 1, { text: "a" }));
    expect(v.text).toBe("a");
  });

  it("updates a tool chip in place and records errors", () => {
    let v = applyEvent(
      initialRun("r1"),
      ev("tool.call", 1, { tool_call_id: "t1", name: "notes_delete", status: "awaiting_approval" }),
    );
    v = applyEvent(
      v,
      ev("tool.call", 2, {
        tool_call_id: "t1",
        name: "notes_delete",
        status: "denied",
        is_error: true,
      }),
    );
    expect(v.tools).toHaveLength(1);
    expect(v.tools[0]?.isError).toBe(true);
    v = applyEvent(
      v,
      ev("run.status", 3, { status: "failed", error: { kind: "budget_exceeded", message: "x" } }),
    );
    expect(v.error?.kind).toBe("budget_exceeded");
  });

  it("clears approvals once the run resumes", () => {
    let v = applyEvent(
      initialRun("r1"),
      ev("approval.requested", 1, { approval_id: "a1", tool_name: "notes_delete" }),
    );
    expect(v.approvals).toHaveLength(1);
    v = applyEvent(v, ev("run.status", 2, { status: "queued" }));
    expect(v.approvals).toEqual([]);
  });

  it("knows when the server ends the stream", () => {
    expect(streamEnds("awaiting_approval")).toBe(true);
    expect(streamEnds("completed")).toBe(true);
    expect(streamEnds("executing")).toBe(false);
  });
});

class FakeEventSource {
  static CLOSED = 2;
  static last: FakeEventSource | null = null;
  readyState = 1;
  listeners = new Map<string, (e: Event) => void>();
  onerror: (() => void) | null = null;
  constructor(
    readonly url: string,
    readonly init: EventSourceInit,
  ) {
    FakeEventSource.last = this;
  }
  addEventListener(type: string, fn: (e: Event) => void) {
    this.listeners.set(type, fn);
  }
  close() {
    this.readyState = FakeEventSource.CLOSED;
  }
  emit(type: string, data: string, id = "") {
    this.listeners.get(type)?.(new MessageEvent(type, { data, lastEventId: id }));
  }
}

describe("subscribeRun", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("resumes after the last seen event and closes on awaiting approval", () => {
    vi.stubGlobal("EventSource", FakeEventSource);
    const seen: RunEventIn[] = [];
    subscribeRun(
      "run/1",
      5,
      (e) => seen.push(e),
      () => undefined,
    );
    const es = FakeEventSource.last as FakeEventSource;
    expect(es.url).toBe("/api/runs/run%2F1/events?after=5");
    expect(es.init.withCredentials).toBe(true);
    es.emit("text.delta", '{"text":"x"}', "6");
    es.emit("text.delta", "not json", "7");
    expect(es.readyState).toBe(1);
    es.emit("run.status", '{"status":"awaiting_approval"}', "8");
    expect(seen.map((e) => [e.type, e.seq])).toEqual([
      ["text.delta", 6],
      ["run.status", 8],
    ]);
    expect(es.readyState).toBe(FakeEventSource.CLOSED);
  });

  it("reports a lost stream only when the browser gives up", () => {
    vi.stubGlobal("EventSource", FakeEventSource);
    const lost = vi.fn();
    subscribeRun("r", 0, () => undefined, lost);
    const es = FakeEventSource.last as FakeEventSource;
    es.onerror?.();
    expect(lost).not.toHaveBeenCalled();
    es.readyState = FakeEventSource.CLOSED;
    es.onerror?.();
    expect(lost).toHaveBeenCalledOnce();
  });
});
