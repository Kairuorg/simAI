import type { Envelope, Presence } from "@simai/companion-protocol";
import {
  DEFAULT_PREFS,
  LABELS,
  STILL_STATES,
  derive,
  nextChange,
  settle,
  type Connection,
  type DisplayState,
  type Shown,
} from "@simai/companion-state";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter, useRouterState } from "@tanstack/react-router";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useI18n } from "@/i18n/i18n";
import { api, DEFAULT_CHARACTER, type Character } from "@/lib/api";
import { allowed, bubbleFor, merge, type Bubble } from "./bubbles";
import { CompanionStream } from "./stream";

/** The character stops moving after this long in "idle" (no frame loop, state-machine §5). */
export const IDLE_STILL_MS = 30_000;
export const GREETING_MS = 2_000;
const INTERACTION_THROTTLE_MS = 5_000;
const GREETED_KEY = "simai.companion.greeted";

export interface CompanionValue {
  enabled: boolean;
  state: DisplayState;
  label: string;
  presence: Presence | null;
  connection: Connection;
  character: Character;
  still: boolean;
  bubble: Bubble | null;
  assistantName: string;
  dismissBubble: () => void;
  openBubble: () => void;
  open: (link: string) => void;
  markSeen: () => void;
}

const CompanionContext = createContext<CompanionValue | null>(null);

/** Server links are app paths only (never another origin). */
export function safeLink(link: string): string {
  return link.startsWith("/") && !link.startsWith("//") && !link.includes("\\") ? link : "/";
}

function today(): string {
  return new Date().toISOString().slice(0, 10);
}

const INVALIDATE: Record<string, string[][]> = {
  "notification.created": [["notifications"]],
  "notification.read": [["notifications"]],
  "approval.requested": [["approvals"], ["workflow-run"], ["run"]],
  "approval.resolved": [["approvals"], ["workflow-run"], ["run"]],
  "task.completed": [["workflow-run"], ["followups"]],
  "task.failed": [["workflow-run"], ["followups"]],
};

export function CompanionProvider({ children }: { children: ReactNode }) {
  const { data: me } = useQuery({ queryKey: ["me"], queryFn: api.me });
  const signedIn = Boolean(me);
  const { locale } = useI18n();
  const queryClient = useQueryClient();
  const router = useRouter();
  const here = useRouterState({ select: (s) => s.location.pathname + s.location.searchStr });

  const { data: character = DEFAULT_CHARACTER } = useQuery({
    queryKey: ["profile", "character"],
    queryFn: api.character,
    enabled: signedIn,
  });
  const { data: personality } = useQuery({
    queryKey: ["profile", "personality"],
    queryFn: api.personality,
    enabled: signedIn,
  });
  const { data: profile } = useQuery({
    queryKey: ["profile"],
    queryFn: api.profile,
    enabled: signedIn,
  });

  const [presence, setPresence] = useState<Presence | null>(null);
  const [connection, setConnection] = useState<Connection>("connecting");
  const [now, setNow] = useState(() => Date.now());
  const [shown, setShown] = useState<Shown | null>(null);
  const [greetingUntil, setGreetingUntil] = useState<number | null>(null);
  const [lastInteraction, setLastInteraction] = useState(() => Date.now());
  const [hidden, setHidden] = useState(() => document.visibilityState === "hidden");
  const [bubble, setBubble] = useState<Bubble | null>(null);

  // Latest values for the stream callbacks (they are created once per sign-in).
  const live = useRef({ character, personality, presence, here });
  useEffect(() => {
    live.current = { character, personality, presence, here };
  });

  useEffect(() => {
    if (!signedIn) return;
    let greeted = false;
    const stream = new CompanionStream({
      onConnection: (c) => {
        const at = Date.now();
        setConnection(c);
        setNow(at);
        if (c === "open" && !greeted) {
          greeted = true;
          const wants = live.current.personality?.greeting ?? true;
          if (wants && localStorage.getItem(GREETED_KEY) !== today()) {
            localStorage.setItem(GREETED_KEY, today());
            setGreetingUntil(at + GREETING_MS);
          }
        }
      },
      onPresence: (p) => {
        setPresence(p);
        setNow(Date.now());
      },
      onEvent: (env: Envelope) => {
        const at = Date.now();
        setNow(at);
        for (const key of INVALIDATE[env.type] ?? []) {
          void queryClient.invalidateQueries({ queryKey: key });
        }
        const candidate = bubbleFor(env, at);
        const { character: ch, presence: p, here: page } = live.current;
        if (
          candidate &&
          allowed(candidate, { enabled: ch.bubbles, quiet: p?.quiet ?? false, here: page })
        ) {
          setBubble((current) => merge(current, candidate, at));
        }
      },
      onResync: () => {
        void api.companionSnapshot().then((snap) => {
          stream.resetTo(snap.last_event_id);
          setPresence(snap.presence);
          setNow(Date.now());
          void queryClient.invalidateQueries({ queryKey: ["notifications"] });
        });
      },
    });
    stream.start();
    return () => {
      stream.stop();
      setPresence(null);
      setBubble(null);
    };
  }, [signedIn, queryClient]);

  useEffect(() => {
    const onVisibility = () => {
      setHidden(document.visibilityState === "hidden");
      setNow(Date.now());
    };
    let last = 0;
    const onInteraction = () => {
      const at = Date.now();
      if (at - last < INTERACTION_THROTTLE_MS) return;
      last = at;
      setLastInteraction(at);
      setNow(at);
    };
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("pointerdown", onInteraction, { passive: true });
    window.addEventListener("keydown", onInteraction);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("pointerdown", onInteraction);
      window.removeEventListener("keydown", onInteraction);
    };
  }, []);

  const local = { connection, listening: false, greetingUntil, lastInteraction };
  const next = derive(presence, local, DEFAULT_PREFS, now);
  const settled = settle(shown, next, now);
  if (settled.shown !== shown) setShown(settled.shown); // adjust state during render
  const current = settled.shown;
  const idleStillAt = current.state === "idle" ? current.since + IDLE_STILL_MS : null;
  const still =
    hidden || STILL_STATES.has(current.state) || (idleStillAt !== null && now >= idleStillAt);
  const visibleBubble = bubble !== null && bubble.until > now ? bubble : null;

  const wakeAt = [
    nextChange(presence, local, DEFAULT_PREFS, now),
    settled.recheckAt,
    visibleBubble?.until ?? null,
    idleStillAt !== null && idleStillAt > now ? idleStillAt : null,
  ]
    .filter((t): t is number => t !== null)
    .reduce<number | null>((a, b) => (a === null ? b : Math.min(a, b)), null);
  useEffect(() => {
    if (wakeAt === null) return;
    const id = window.setTimeout(() => setNow(Date.now()), Math.max(0, wakeAt - now) + 5);
    return () => window.clearTimeout(id);
  }, [wakeAt, now]);

  const markSeen = useCallback(() => void api.companionSeen().catch(() => undefined), []);
  const open = useCallback((link: string) => void router.history.push(safeLink(link)), [router]);
  const dismissBubble = useCallback(() => setBubble(null), []);
  const openBubble = useCallback(() => {
    if (!visibleBubble) return;
    if (visibleBubble.kind === "failed") markSeen();
    setBubble(null);
    open(visibleBubble.link);
  }, [visibleBubble, markSeen, open]);

  const value = useMemo<CompanionValue>(
    () => ({
      enabled: signedIn,
      state: current.state,
      label: LABELS[current.state][locale],
      presence,
      connection,
      character,
      still,
      bubble: visibleBubble,
      assistantName: profile?.assistant_name ?? "SimAI",
      dismissBubble,
      openBubble,
      open,
      markSeen,
    }),
    [
      signedIn,
      current.state,
      locale,
      presence,
      connection,
      character,
      still,
      visibleBubble,
      profile?.assistant_name,
      dismissBubble,
      openBubble,
      open,
      markSeen,
    ],
  );
  return <CompanionContext.Provider value={value}>{children}</CompanionContext.Provider>;
}

export function useCompanion(): CompanionValue | null {
  return useContext(CompanionContext);
}
