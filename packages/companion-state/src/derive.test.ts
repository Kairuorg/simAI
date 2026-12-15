import { describe, expect, it } from "vitest";
import type { Presence } from "../../companion-protocol/src/v1";
import {
  DEFAULT_PREFS,
  MIN_DWELL_MS,
  PRIORITY,
  derive,
  nextChange,
  settle,
  type LocalFacts,
} from "./derive";
import { EXPRESSIONS, LABELS, STATES, expressionFor, type DisplayState } from "./states";

const NOW = Date.parse("2026-12-15T09:00:00Z");
const SOON = new Date(NOW + 3000).toISOString();
const PAST = new Date(NOW - 1000).toISOString();

const quiet: Presence = {
  state: "idle",
  seq: 1,
  computed_at: new Date(NOW).toISOString(),
  active: 0,
  approvals: 0,
  failed: 0,
  paused: false,
  quiet: false,
};
const here: LocalFacts = {
  connection: "open",
  listening: false,
  greetingUntil: null,
  lastInteraction: NOW,
};

interface Case {
  presence?: Partial<Presence> | null;
  local?: Partial<LocalFacts>;
}

/** One minimal set of facts per state that has a trigger. */
const TRIGGERS: Partial<Record<DisplayState, Case>> = {
  offline: { local: { connection: "offline" } },
  reconnecting: { local: { connection: "reconnecting" } },
  listening: { local: { listening: true } },
  waiting_approval: { presence: { approvals: 1 } },
  error: { presence: { failed: 2 } },
  paused: { presence: { paused: true } },
  notification: { presence: { notification_until: SOON } },
  success: { presence: { success_until: SOON } },
  writing: { presence: { activity: "writing", active: 1 } },
  reading: { presence: { activity: "reading", active: 1 } },
  researching: { presence: { activity: "researching", active: 1 } },
  thinking: { presence: { activity: "thinking", active: 1 } },
  working: { presence: { activity: "working", active: 1 } },
  greeting: { local: { greetingUntil: NOW + 2000 } },
  sleeping: { local: { lastInteraction: NOW - DEFAULT_PREFS.sleepAfterMs } },
  idle: {},
};

function run(c: Case): DisplayState {
  const presence = c.presence === null ? null : { ...quiet, ...c.presence };
  return derive(presence, { ...here, ...c.local }, DEFAULT_PREFS, NOW);
}

function merge(a: Case, b: Case): Case {
  return {
    presence: a.presence === null || b.presence === null ? null : { ...b.presence, ...a.presence },
    local: { ...b.local, ...a.local },
  };
}

const ordered = PRIORITY.map((r) => r.state).filter((s) => s in TRIGGERS);
const ACTIVITIES = new Set<DisplayState>([
  "writing",
  "reading",
  "researching",
  "thinking",
  "working",
]);

describe("derive", () => {
  it.each(ordered)("shows %s for its own trigger", (state) => {
    expect(run(TRIGGERS[state]!)).toBe(state);
  });

  const pairs = ordered.flatMap((high, i) =>
    ordered
      .slice(i + 1)
      .filter((low) => low !== "idle" && !(ACTIVITIES.has(high) && ACTIVITIES.has(low)))
      .map((low) => [high, low] as const),
  );
  it.each(pairs)("%s wins over %s", (high, low) => {
    expect(run(merge(TRIGGERS[high]!, TRIGGERS[low]!))).toBe(high);
  });

  it("never shows success after a failure", () => {
    expect(run({ presence: { failed: 1, success_until: SOON, activity: "thinking" } })).toBe(
      "error",
    );
  });

  it("cannot vouch for anything before the first presence", () => {
    expect(run({ presence: null })).toBe("reconnecting");
    expect(run({ presence: { approvals: 3 }, local: { connection: "connecting" } })).toBe(
      "reconnecting",
    );
  });

  it("ends transient states on time and never sleeps while work runs", () => {
    expect(run({ presence: { notification_until: PAST, success_until: PAST } })).toBe("idle");
    const idleLong = { lastInteraction: NOW - DEFAULT_PREFS.sleepAfterMs * 2 };
    expect(run({ presence: { activity: "reading" }, local: idleLong })).toBe("reading");
  });

  it("covers every state in the table", () => {
    const missing = STATES.filter((s) => !PRIORITY.some((r) => r.state === s));
    expect(missing).toEqual(["waiting_event"]); // no server fact yet (documented)
  });
});

describe("nextChange", () => {
  it("is the earliest future deadline", () => {
    const p = { ...quiet, notification_until: SOON, success_until: PAST };
    const l = { ...here, greetingUntil: NOW + 2000 };
    expect(nextChange(p, l, DEFAULT_PREFS, NOW)).toBe(NOW + 2000);
    expect(nextChange(quiet, here, DEFAULT_PREFS, NOW)).toBe(NOW + DEFAULT_PREFS.sleepAfterMs);
    const asleep = { ...here, lastInteraction: NOW - DEFAULT_PREFS.sleepAfterMs };
    expect(nextChange(quiet, asleep, DEFAULT_PREFS, NOW)).toBeNull();
  });
});

describe("settle (minimum dwell)", () => {
  it("holds a quick change, then lets it through", () => {
    const first = settle(null, "thinking", NOW);
    expect(first.shown).toEqual({ state: "thinking", since: NOW });
    const quick = settle(first.shown, "reading", NOW + 100);
    expect(quick.shown.state).toBe("thinking");
    expect(quick.recheckAt).toBe(NOW + MIN_DWELL_MS);
    const later = settle(first.shown, "reading", NOW + MIN_DWELL_MS);
    expect(later.shown).toEqual({ state: "reading", since: NOW + MIN_DWELL_MS });
  });

  it.each(["error", "waiting_approval", "listening"] as const)("%s bypasses the dwell", (s) => {
    const first = settle(null, "thinking", NOW);
    expect(settle(first.shown, s, NOW + 10).shown.state).toBe(s);
  });
});

describe("state table", () => {
  it("has an expression and both labels for every state", () => {
    for (const s of STATES) {
      expect(EXPRESSIONS[s]).toBeDefined();
      expect(LABELS[s].tr.length).toBeGreaterThan(0);
      expect(LABELS[s].en.length).toBeGreaterThan(0);
    }
  });

  it("changes only the expression in playful mode", () => {
    expect(expressionFor("success", true).motion).toBe("dance");
    expect(expressionFor("success", false).motion).toBe("hop");
    expect(expressionFor("success", true).tone).toBe("ok");
    expect(expressionFor("error", true).tone).toBe("error");
  });
});
