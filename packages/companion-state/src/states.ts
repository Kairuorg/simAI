/**
 * The 17 companion states and how each one looks (docs/companion/state-machine.md §2, §5).
 * Every skin reads the same expression primitives; the playful layer (mouth, brows,
 * cheeks, effects, livelier motion) only changes the expression, never the meaning.
 */

export const STATES = [
  "offline",
  "reconnecting",
  "listening",
  "waiting_approval",
  "error",
  "paused",
  "notification",
  "success",
  "writing",
  "reading",
  "researching",
  "thinking",
  "working",
  "waiting_event",
  "greeting",
  "idle",
  "sleeping",
] as const;

export type DisplayState = (typeof STATES)[number];

export type Eyes = "open" | "wide" | "up" | "down" | "scan" | "happy" | "flat" | "closed" | "look";
export type Indicator =
  | "orbit-slow"
  | "orbit-fast"
  | "orbit-search"
  | "trace"
  | "hold"
  | "pulse"
  | "ripple"
  | "dashed"
  | "dashed-spin"
  | "broken"
  | "off";
export type Tone = "accent" | "approval" | "ok" | "error" | "off";
export type Motion = "breathe" | "slow" | "nudge" | "hop" | "shake" | "still" | "tilt" | "dance";
export type Mouth = "smile" | "grin" | "o" | "side" | "tongue" | "wavy" | "flat" | "sleep";
export type Brows = "neutral" | "up" | "down" | "worried" | "quirk" | "hidden";
export type Fx = "none" | "dots" | "question" | "bang" | "sweat" | "z";

export interface Expression {
  eyes: Eyes;
  indicator: Indicator;
  tone: Tone;
  motion: Motion;
  mouth: Mouth;
  brows: Brows;
  cheeks: boolean;
  fx: Fx;
  /** Playful-mode overrides. */
  playfulEyes?: Eyes;
  playfulMotion?: Motion;
}

const E = (
  eyes: Eyes,
  indicator: Indicator,
  tone: Tone,
  motion: Motion,
  mouth: Mouth,
  brows: Brows,
  cheeks: boolean,
  fx: Fx,
  playful: { eyes?: Eyes; motion?: Motion } = {},
): Expression => ({
  eyes,
  indicator,
  tone,
  motion,
  mouth,
  brows,
  cheeks,
  fx,
  ...(playful.eyes ? { playfulEyes: playful.eyes } : {}),
  ...(playful.motion ? { playfulMotion: playful.motion } : {}),
});

export const EXPRESSIONS: Readonly<Record<DisplayState, Expression>> = {
  idle: E("open", "orbit-slow", "accent", "breathe", "smile", "neutral", false, "none", {
    eyes: "look",
  }),
  greeting: E("happy", "pulse", "accent", "hop", "grin", "up", true, "none"),
  listening: E("wide", "ripple", "accent", "still", "o", "up", false, "none", { motion: "tilt" }),
  thinking: E("up", "orbit-fast", "accent", "breathe", "side", "quirk", false, "dots"),
  researching: E("scan", "orbit-search", "accent", "still", "o", "up", false, "none"),
  reading: E("scan", "hold", "accent", "still", "flat", "down", false, "none"),
  writing: E("down", "trace", "accent", "still", "tongue", "down", false, "none"),
  working: E("open", "orbit-fast", "accent", "nudge", "smile", "down", false, "none"),
  waiting_approval: E("wide", "hold", "approval", "nudge", "smile", "worried", false, "question", {
    motion: "tilt",
  }),
  waiting_event: E("open", "dashed-spin", "accent", "slow", "flat", "neutral", false, "none", {
    eyes: "look",
  }),
  notification: E("wide", "pulse", "accent", "hop", "o", "up", false, "bang"),
  success: E("happy", "pulse", "ok", "hop", "grin", "up", true, "none", { motion: "dance" }),
  error: E("flat", "broken", "error", "shake", "wavy", "worried", false, "sweat"),
  sleeping: E("closed", "off", "off", "slow", "sleep", "hidden", false, "z"),
  offline: E("closed", "dashed", "off", "still", "flat", "worried", false, "none"),
  reconnecting: E("open", "dashed-spin", "off", "still", "side", "worried", false, "none", {
    eyes: "look",
  }),
  paused: E("flat", "hold", "off", "still", "flat", "neutral", false, "none"),
};

/** Status labels for screen readers and the status line: what is happening, not a feeling. */
export const LABELS: Readonly<Record<DisplayState, { tr: string; en: string }>> = {
  offline: { tr: "Çevrim dışı", en: "Offline" },
  reconnecting: { tr: "Yeniden bağlanıyor", en: "Reconnecting" },
  listening: { tr: "Dinliyor", en: "Listening" },
  waiting_approval: { tr: "Onay bekliyor", en: "Waiting for approval" },
  error: { tr: "Bir sorun var", en: "Something failed" },
  paused: { tr: "Duraklatıldı", en: "Paused" },
  notification: { tr: "Yeni bildirim", en: "New notification" },
  success: { tr: "Tamamlandı", en: "Done" },
  writing: { tr: "Yazıyor", en: "Writing" },
  reading: { tr: "Okuyor", en: "Reading" },
  researching: { tr: "Araştırıyor", en: "Researching" },
  thinking: { tr: "Düşünüyor", en: "Thinking" },
  working: { tr: "Çalışıyor", en: "Working" },
  waiting_event: { tr: "Bir olay bekliyor", en: "Waiting for an event" },
  greeting: { tr: "Merhaba", en: "Hello" },
  idle: { tr: "Hazır", en: "Ready" },
  sleeping: { tr: "Beklemede", en: "Resting" },
};

/** Animation stops in these states (no frame loop): rendering is still. */
export const STILL_STATES: ReadonlySet<DisplayState> = new Set(["sleeping", "offline"]);

/** Resolve the expression for a state in calm or playful mode. */
export function expressionFor(state: DisplayState, playful: boolean): Expression {
  const base = EXPRESSIONS[state];
  if (!playful) return base;
  return {
    ...base,
    eyes: base.playfulEyes ?? base.eyes,
    motion: base.playfulMotion ?? base.motion,
  };
}
