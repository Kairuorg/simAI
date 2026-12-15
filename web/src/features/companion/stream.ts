import type { Envelope, Presence } from "@simai/companion-protocol";
import type { Connection } from "@simai/companion-state";

/**
 * Client of the account stream (GET /api/stream, docs/companion/protocol.md §4).
 *
 * - Resumes after the last seen event id (`after=`, since a new EventSource cannot send
 *   Last-Event-ID) and handles each id once.
 * - Never moves back to an older presence (`seq`).
 * - 45 s without any message or ping counts as a drop → "reconnecting" (backoff
 *   1 s → 30 s with jitter) → "offline" after 3 failed attempts (still retrying).
 * - `stream.resync`: the server no longer has our position; the caller reloads the
 *   snapshot.
 * - The browser's `offline` event drops the stream at once (an open response may stay
 *   silent instead of failing); `online` retries without waiting for the backoff.
 */

export const SILENCE_MS = 45_000;
export const MAX_BACKOFF_MS = 30_000;
export const OFFLINE_AFTER = 3;

export interface StreamHandlers {
  onConnection: (state: Connection) => void;
  onPresence: (presence: Presence) => void;
  onEvent: (event: Envelope) => void;
  onResync: () => void;
}

export interface StreamDeps {
  EventSource: typeof EventSource;
  setTimeout: (fn: () => void, ms: number) => number;
  clearTimeout: (id: number) => void;
  random: () => number;
  /** Where `online`/`offline` events come from (window in the browser). */
  network?: Pick<EventTarget, "addEventListener" | "removeEventListener">;
}

const browserDeps = (): StreamDeps => ({
  EventSource: window.EventSource,
  setTimeout: (fn, ms) => window.setTimeout(fn, ms),
  clearTimeout: (id) => window.clearTimeout(id),
  random: Math.random,
  network: window,
});

export function backoff(attempt: number, random: () => number): number {
  const base = Math.min(MAX_BACKOFF_MS, 1000 * 2 ** Math.max(0, attempt - 1));
  return Math.round(base * (0.8 + random() * 0.4));
}

function parse(raw: unknown): Envelope | null {
  if (typeof raw !== "string") return null;
  try {
    const value: unknown = JSON.parse(raw);
    if (!value || typeof value !== "object") return null;
    const env = value as Envelope;
    if (env.v !== 1 || typeof env.type !== "string" || !env.data) return null;
    return env;
  } catch {
    return null;
  }
}

export class CompanionStream {
  private source: EventSource | null = null;
  private watchdog: number | null = null;
  private retry: number | null = null;
  private failures = 0;
  private stopped = false;
  lastEventId = 0;
  presenceSeq = -1;

  constructor(
    private readonly handlers: StreamHandlers,
    private readonly deps: StreamDeps = browserDeps(),
  ) {}

  private readonly wentOffline = () => this.drop();
  private readonly cameOnline = () => {
    if (this.stopped || this.retry === null) return;
    this.deps.clearTimeout(this.retry);
    this.retry = null;
    this.open();
  };

  start(): void {
    this.stopped = false;
    this.deps.network?.addEventListener("offline", this.wentOffline);
    this.deps.network?.addEventListener("online", this.cameOnline);
    this.handlers.onConnection("connecting");
    this.open();
  }

  stop(): void {
    this.stopped = true;
    this.deps.network?.removeEventListener("offline", this.wentOffline);
    this.deps.network?.removeEventListener("online", this.cameOnline);
    this.closeSource();
    if (this.retry !== null) this.deps.clearTimeout(this.retry);
    this.retry = null;
  }

  /** After a snapshot reload: continue from the snapshot's position. */
  resetTo(lastEventId: number): void {
    this.lastEventId = lastEventId;
    this.presenceSeq = -1;
  }

  private open(): void {
    const url = `/api/stream?v=1${this.lastEventId > 0 ? `&after=${this.lastEventId}` : ""}`;
    const source = new this.deps.EventSource(url, { withCredentials: true });
    this.source = source;
    source.onopen = () => {
      this.failures = 0;
      this.handlers.onConnection("open");
      this.arm();
    };
    source.onmessage = (e: MessageEvent) => {
      this.arm();
      this.receive(parse(e.data));
    };
    source.addEventListener("ping", () => this.arm());
    // The browser would retry on its own without our position or backoff: take over.
    source.onerror = () => this.drop();
    this.arm();
  }

  private receive(env: Envelope | null): void {
    if (!env) return;
    if (env.type === "agent.state_changed") {
      const presence = env.data as unknown as Presence;
      if (presence.seq < this.presenceSeq) return; // never move back
      this.presenceSeq = presence.seq;
      this.handlers.onPresence(presence);
      return;
    }
    if (env.type === "stream.resync") {
      const last = Number((env.data as { last_event_id?: number }).last_event_id ?? 0);
      this.resetTo(last);
      this.handlers.onResync();
      return;
    }
    if (env.id === null) return;
    if (env.id <= this.lastEventId) return; // duplicate after a resume
    this.lastEventId = env.id;
    this.handlers.onEvent(env);
  }

  private arm(): void {
    if (this.watchdog !== null) this.deps.clearTimeout(this.watchdog);
    this.watchdog = this.deps.setTimeout(() => this.drop(), SILENCE_MS);
  }

  private closeSource(): void {
    if (this.watchdog !== null) this.deps.clearTimeout(this.watchdog);
    this.watchdog = null;
    if (this.source) {
      this.source.onopen = null;
      this.source.onmessage = null;
      this.source.onerror = null;
      this.source.close();
    }
    this.source = null;
  }

  private drop(): void {
    if (this.stopped || this.retry !== null) return;
    this.closeSource();
    this.failures += 1;
    this.handlers.onConnection(this.failures > OFFLINE_AFTER ? "offline" : "reconnecting");
    this.retry = this.deps.setTimeout(
      () => {
        this.retry = null;
        if (!this.stopped) this.open();
      },
      backoff(this.failures, this.deps.random),
    );
  }
}
