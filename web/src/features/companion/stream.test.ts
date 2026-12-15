import type { Presence } from "@simai/companion-protocol";
import type { Connection } from "@simai/companion-state";
import { describe, expect, it } from "vitest";
import { CompanionStream, OFFLINE_AFTER, SILENCE_MS, backoff, type StreamDeps } from "./stream";

class FakeSource {
  static all: FakeSource[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((e: MessageEvent) => void) | null = null;
  onerror: (() => void) | null = null;
  listeners = new Map<string, () => void>();
  closed = false;
  constructor(
    readonly url: string,
    readonly init: EventSourceInit,
  ) {
    FakeSource.all.push(this);
  }
  addEventListener(type: string, fn: () => void) {
    this.listeners.set(type, fn);
  }
  close() {
    this.closed = true;
  }
  send(env: { id?: number | null; type: string; data: unknown }) {
    const full = { v: 1, id: null, occurred_at: "2026-12-15T09:00:00Z", ...env };
    this.onmessage?.(new MessageEvent("message", { data: JSON.stringify(full) }));
  }
}

function clock() {
  let now = 0;
  let next = 1;
  const timers = new Map<number, { at: number; fn: () => void }>();
  const deps: StreamDeps = {
    EventSource: FakeSource as unknown as typeof EventSource,
    setTimeout: (fn, ms) => {
      const id = next++;
      timers.set(id, { at: now + ms, fn });
      return id;
    },
    clearTimeout: (id) => void timers.delete(id),
    random: () => 0.5,
  };
  const advance = (ms: number) => {
    const end = now + ms;
    for (;;) {
      const due = [...timers.entries()]
        .filter(([, t]) => t.at <= end)
        .sort((a, b) => a[1].at - b[1].at)[0];
      if (!due) break;
      timers.delete(due[0]);
      now = due[1].at;
      due[1].fn();
    }
    now = end;
  };
  return { deps, advance };
}

const presence = (seq: number, state: Presence["state"] = "idle"): Presence => ({
  state,
  seq,
  computed_at: "2026-12-15T09:00:00Z",
  active: 0,
  approvals: state === "waiting_approval" ? 1 : 0,
  failed: 0,
  paused: false,
  quiet: false,
});

function setup(network?: EventTarget) {
  FakeSource.all = [];
  const { deps, advance } = clock();
  if (network) deps.network = network;
  const log = {
    connection: [] as Connection[],
    presence: [] as number[],
    events: [] as number[],
    resyncs: 0,
  };
  const stream = new CompanionStream(
    {
      onConnection: (c) => log.connection.push(c),
      onPresence: (p) => log.presence.push(p.seq),
      onEvent: (e) => log.events.push(e.id ?? -1),
      onResync: () => (log.resyncs += 1),
    },
    deps,
  );
  const latest = (): FakeSource => {
    const source = FakeSource.all.at(-1);
    if (!source) throw new Error("no EventSource opened");
    return source;
  };
  return { stream, log, advance, latest };
}

describe("CompanionStream", () => {
  it("dedupes events, ignores stale presence and resumes from the last id", () => {
    const { stream, log, latest, advance } = setup();
    stream.start();
    expect(latest().url).toBe("/api/stream?v=1");
    expect(latest().init.withCredentials).toBe(true);
    latest().onopen?.();
    latest().send({ type: "agent.state_changed", data: presence(4) });
    latest().send({ id: 5, type: "task.started", data: {} });
    latest().send({ id: 5, type: "task.started", data: {} });
    latest().send({ id: 6, type: "task.progress", data: {} });
    latest().send({ type: "agent.state_changed", data: presence(3) });
    latest().send({ type: "agent.state_changed", data: presence(6) });
    expect(log.events).toEqual([5, 6]);
    expect(log.presence).toEqual([4, 6]);

    latest().onerror?.();
    expect(log.connection).toEqual(["connecting", "open", "reconnecting"]);
    advance(backoff(1, () => 0.5));
    expect(latest().url).toBe("/api/stream?v=1&after=6");
    latest().onopen?.();
    latest().send({ id: 6, type: "task.progress", data: {} }); // replayed duplicate
    latest().send({ id: 7, type: "task.completed", data: {} });
    expect(log.events).toEqual([5, 6, 7]);
    expect(log.connection.at(-1)).toBe("open");
  });

  it("treats 45 s of silence as a drop and goes offline after 3 failed attempts", () => {
    const { stream, log, latest, advance } = setup();
    stream.start();
    latest().onopen?.();
    advance(SILENCE_MS - 1000);
    latest().listeners.get("ping")?.(); // a ping keeps it alive
    advance(SILENCE_MS - 1000);
    expect(log.connection).toEqual(["connecting", "open"]);
    advance(2000);
    expect(log.connection.at(-1)).toBe("reconnecting");
    expect(FakeSource.all[0]?.closed).toBe(true);
    for (let attempt = 1; attempt <= OFFLINE_AFTER; attempt += 1) {
      advance(backoff(attempt, () => 0.5));
      latest().onerror?.();
    }
    expect(log.connection.at(-1)).toBe("offline");
    const opened = FakeSource.all.length;
    advance(30_000);
    expect(FakeSource.all.length).toBe(opened + 1); // still retrying
    latest().onopen?.();
    expect(log.connection.at(-1)).toBe("open");
  });

  it("drops at once when the browser goes offline and retries when it is back", () => {
    const network = new EventTarget();
    const { stream, log, latest, advance } = setup(network);
    stream.start();
    latest().onopen?.();
    network.dispatchEvent(new Event("offline"));
    expect(log.connection.at(-1)).toBe("reconnecting");
    expect(FakeSource.all[0]?.closed).toBe(true);
    const opened = FakeSource.all.length;
    network.dispatchEvent(new Event("online"));
    expect(FakeSource.all.length).toBe(opened + 1); // no backoff wait
    latest().onopen?.();
    expect(log.connection.at(-1)).toBe("open");
    advance(10_000); // past the cancelled 1 s backoff, before the 45 s watchdog
    expect(FakeSource.all.length).toBe(opened + 1); // the cancelled retry never fires
    stream.stop();
    network.dispatchEvent(new Event("online"));
    expect(FakeSource.all.length).toBe(opened + 1);
  });

  it("asks for a snapshot on resync and continues from its position", () => {
    const { stream, log, latest } = setup();
    stream.start();
    latest().onopen?.();
    latest().send({ type: "stream.resync", data: { last_event_id: 90 } });
    expect(log.resyncs).toBe(1);
    expect(stream.lastEventId).toBe(90);
    latest().send({ id: 80, type: "task.started", data: {} });
    latest().send({ id: 91, type: "task.started", data: {} });
    expect(log.events).toEqual([91]);
  });

  it("stops cleanly", () => {
    const { stream, latest, advance } = setup();
    stream.start();
    stream.stop();
    expect(latest().closed).toBe(true);
    advance(SILENCE_MS * 2);
    expect(FakeSource.all.length).toBe(1);
  });

  it("backs off from 1 s to 30 s", () => {
    expect([1, 2, 3, 4, 5, 6, 9].map((n) => backoff(n, () => 0.5))).toEqual([
      1000, 2000, 4000, 8000, 16000, 30000, 30000,
    ]);
  });
});
