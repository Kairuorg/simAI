/**
 * derive(): the one function every client uses to pick the displayed state
 * (docs/companion/state-machine.md §1, §3). The priority order is data: the first row
 * whose condition holds wins. Server facts come from Presence; local facts from the
 * client (connection, microphone, greeting, inactivity).
 */
import type { Presence } from "../../companion-protocol/src/v1";
import type { DisplayState } from "./states";

export type Connection = "connecting" | "open" | "reconnecting" | "offline";

export interface LocalFacts {
  connection: Connection;
  listening: boolean;
  /** Epoch ms until which the greeting shows, or null. */
  greetingUntil: number | null;
  /** Epoch ms of the user's last interaction with the client. */
  lastInteraction: number;
}

export interface CompanionPrefs {
  sleepAfterMs: number;
}

export const DEFAULT_PREFS: CompanionPrefs = { sleepAfterMs: 10 * 60_000 };

export interface Facts {
  presence: Presence | null;
  local: LocalFacts;
  prefs: CompanionPrefs;
  now: number;
}

export interface PriorityRow {
  state: DisplayState;
  when: (f: Facts) => boolean;
}

const at = (iso: string | null | undefined): number => (iso ? Date.parse(iso) : Number.NaN);
const activity =
  (name: NonNullable<Presence["activity"]>) =>
  (f: Facts): boolean =>
    f.presence?.activity === name;

/**
 * Highest priority first. `waiting_event` has no server fact yet (it stays in the state
 * table for the skins); a goal/workflow waiting for a reply will add one.
 */
export const PRIORITY: readonly PriorityRow[] = [
  { state: "offline", when: (f) => f.local.connection === "offline" },
  {
    state: "reconnecting",
    // The client cannot vouch for anything before it has the server's presence.
    when: (f) => f.local.connection !== "open" || f.presence === null,
  },
  { state: "listening", when: (f) => f.local.listening },
  { state: "waiting_approval", when: (f) => (f.presence?.approvals ?? 0) > 0 },
  { state: "error", when: (f) => (f.presence?.failed ?? 0) > 0 },
  { state: "paused", when: (f) => f.presence?.paused === true },
  { state: "notification", when: (f) => at(f.presence?.notification_until) > f.now },
  { state: "success", when: (f) => at(f.presence?.success_until) > f.now },
  { state: "writing", when: activity("writing") },
  { state: "reading", when: activity("reading") },
  { state: "researching", when: activity("researching") },
  { state: "thinking", when: activity("thinking") },
  { state: "working", when: activity("working") },
  {
    state: "greeting",
    when: (f) => f.local.greetingUntil !== null && f.local.greetingUntil > f.now,
  },
  { state: "sleeping", when: (f) => f.now - f.local.lastInteraction >= f.prefs.sleepAfterMs },
  { state: "idle", when: () => true },
];

export function derive(
  presence: Presence | null,
  local: LocalFacts,
  prefs: CompanionPrefs,
  now: number,
): DisplayState {
  const facts: Facts = { presence, local, prefs, now };
  for (const row of PRIORITY) if (row.when(facts)) return row.state;
  return "idle";
}

/**
 * The next moment the derived state can change without a new event (a transient state
 * ends, the greeting ends, the sleep threshold passes), or null. Clients set one timer
 * for it instead of polling.
 */
export function nextChange(
  presence: Presence | null,
  local: LocalFacts,
  prefs: CompanionPrefs,
  now: number,
): number | null {
  const candidates = [
    at(presence?.notification_until),
    at(presence?.success_until),
    local.greetingUntil ?? Number.NaN,
    local.lastInteraction + prefs.sleepAfterMs,
  ].filter((t) => Number.isFinite(t) && t > now);
  return candidates.length ? Math.min(...candidates) : null;
}

/** Minimum time a displayed state stays, so quick changes do not flicker. */
export const MIN_DWELL_MS = 600;
/** These are shown at once: the user must see them. */
export const BYPASS_DWELL: ReadonlySet<DisplayState> = new Set([
  "error",
  "waiting_approval",
  "listening",
]);

export interface Shown {
  state: DisplayState;
  since: number;
}

/** Apply the dwell rule. `recheckAt` says when to call again if the change was held. */
export function settle(
  shown: Shown | null,
  next: DisplayState,
  now: number,
): { shown: Shown; recheckAt: number | null } {
  if (shown === null) return { shown: { state: next, since: now }, recheckAt: null };
  if (shown.state === next) return { shown, recheckAt: null };
  if (BYPASS_DWELL.has(next) || now - shown.since >= MIN_DWELL_MS) {
    return { shown: { state: next, since: now }, recheckAt: null };
  }
  return { shown, recheckAt: shown.since + MIN_DWELL_MS };
}
