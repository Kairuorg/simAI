import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useRouterState } from "@tanstack/react-router";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { NavIcon, type IconName } from "@/components/nav-icons";
import { NotificationBell } from "@/components/notification-bell";
import { CompanionStatus } from "@/components/sim/companion-status";
import { Preferences, Wordmark } from "@/components/preferences";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";

type NavTarget =
  | "/"
  | "/chat"
  | "/memory"
  | "/goals"
  | "/automations"
  | "/followups"
  | "/feeds"
  | "/integrations"
  | "/mcp"
  | "/activity"
  | "/assistant"
  | "/security";

interface NavItem {
  to: NavTarget;
  label: MessageKey;
  icon: IconName;
}

interface NavGroup {
  label?: MessageKey;
  items: NavItem[];
}

const GROUPS: NavGroup[] = [
  {
    items: [
      { to: "/", label: "nav.today", icon: "today" },
      { to: "/chat", label: "nav.chat", icon: "chat" },
    ],
  },
  {
    label: "nav.group.assistant",
    items: [
      { to: "/memory", label: "nav.memory", icon: "memory" },
      { to: "/goals", label: "nav.goals", icon: "goals" },
      { to: "/automations", label: "nav.automations", icon: "automations" },
    ],
  },
  {
    label: "nav.group.work",
    items: [{ to: "/followups", label: "nav.followups", icon: "followups" }],
  },
  {
    label: "nav.group.connected",
    items: [
      { to: "/integrations", label: "nav.integrations", icon: "integrations" },
      { to: "/feeds", label: "nav.feeds", icon: "feeds" },
      { to: "/mcp", label: "nav.mcp", icon: "mcp" },
    ],
  },
];

const FOOTER: NavItem[] = [
  { to: "/activity", label: "nav.activity", icon: "activity" },
  { to: "/assistant", label: "nav.assistant", icon: "assistant" },
  { to: "/security", label: "nav.security", icon: "security" },
];

function NavLink({ item }: { item: NavItem }) {
  const { t } = useI18n();
  return (
    <Link
      to={item.to}
      className="flex items-center gap-3 rounded-md px-3 py-2 text-sm text-muted hover:bg-border/40 hover:text-text"
      activeOptions={{ exact: item.to === "/", includeSearch: false }}
      activeProps={{ className: "bg-border/50 font-medium !text-text", "aria-current": "page" }}
    >
      <NavIcon name={item.icon} />
      {t(item.label)}
    </Link>
  );
}

function SidebarContent() {
  const { t } = useI18n();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const logout = useMutation({
    mutationFn: api.logout,
    onSettled: async () => {
      queryClient.clear();
      queryClient.setQueryData(["me"], null);
      await navigate({ to: "/login" });
    },
  });
  return (
    <div className="flex h-full flex-col gap-4 px-3 py-4">
      <nav aria-label="main" className="flex-1 space-y-5 overflow-y-auto">
        {GROUPS.map((group, i) => (
          <div key={group.label ?? i} className="space-y-1">
            {group.label ? (
              <p className="px-3 pb-1 text-xs font-medium uppercase tracking-wide text-muted">
                {t(group.label)}
              </p>
            ) : null}
            {group.items.map((item) => (
              <NavLink key={item.to} item={item} />
            ))}
          </div>
        ))}
      </nav>
      <div className="space-y-1 border-t border-border pt-3">
        {FOOTER.map((item) => (
          <NavLink key={item.to} item={item} />
        ))}
        <div className="px-3 py-2">
          <Preferences />
        </div>
        <button
          type="button"
          className="flex w-full items-center gap-3 rounded-md px-3 py-2 text-left text-sm text-muted hover:bg-border/40 hover:text-text disabled:opacity-50"
          onClick={() => logout.mutate()}
          disabled={logout.isPending}
        >
          <NavIcon name="logout" />
          {t("nav.logout")}
        </button>
      </div>
    </div>
  );
}

/** On an internet-facing (https) server, nag until the account has a second factor. */
function MfaBanner() {
  const { t } = useI18n();
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const security = useQuery({ queryKey: ["security"], queryFn: api.security, staleTime: 60_000 });
  if (!security.data?.recommend_mfa || pathname === "/security") return null;
  return (
    <p role="alert" className="mb-6 rounded-md border border-danger p-3 text-sm">
      {t("security.recommend")}{" "}
      <Link to="/security" className="text-accent underline">
        {t("security.recommend.link")}
      </Link>
    </p>
  );
}

/** Mobile navigation: a modal drawer; closes on navigation, Escape and backdrop. */
function MobileDrawer({ onClose }: { onClose: () => void }) {
  const { t } = useI18n();
  const panel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    panel.current?.querySelector<HTMLElement>("a, button")?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = overflow;
    };
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-40 lg:hidden">
      <div className="absolute inset-0 bg-black/40" aria-hidden="true" onClick={onClose} />
      <div
        ref={panel}
        id="mobile-nav"
        role="dialog"
        aria-modal="true"
        aria-label={t("nav.menu")}
        className="absolute inset-y-0 left-0 flex w-72 max-w-[85vw] flex-col border-r border-border bg-surface shadow-lg"
      >
        <div className="flex h-14 items-center justify-between border-b border-border px-4">
          <Wordmark />
          <button
            type="button"
            aria-label={t("nav.closeMenu")}
            className="inline-flex h-10 w-10 items-center justify-center rounded-md text-muted hover:bg-border/40 hover:text-text"
            onClick={onClose}
          >
            <NavIcon name="close" className="h-5 w-5" />
          </button>
        </div>
        <div className="min-h-0 flex-1">
          <SidebarContent />
        </div>
      </div>
    </div>
  );
}

export function AppShell({ children, wide = false }: { children: ReactNode; wide?: boolean }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const [shownFor, setShownFor] = useState(pathname);
  if (shownFor !== pathname) {
    // Navigated: close the drawer (state adjustment during render, no effect needed).
    setShownFor(pathname);
    setOpen(false);
  }
  const width = wide ? "max-w-6xl" : "max-w-5xl";
  return (
    <div className="min-h-dvh lg:flex">
      <aside className="hidden lg:sticky lg:top-0 lg:flex lg:h-dvh lg:w-60 lg:shrink-0 lg:flex-col lg:border-r lg:border-border">
        <div className="flex h-14 items-center px-6">
          <Link to="/" aria-label="SimAI">
            <Wordmark />
          </Link>
        </div>
        <div className="min-h-0 flex-1">
          <SidebarContent />
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 border-b border-border bg-bg/90 backdrop-blur">
          <div className={cn("mx-auto flex h-14 items-center justify-between gap-3 px-4", width)}>
            <div className="flex items-center gap-2 lg:hidden">
              <button
                type="button"
                aria-label={t("nav.openMenu")}
                aria-expanded={open}
                aria-controls="mobile-nav"
                className="inline-flex h-10 w-10 items-center justify-center rounded-md text-muted hover:bg-border/40 hover:text-text"
                onClick={() => setOpen(true)}
              >
                <NavIcon name="menu" className="h-5 w-5" />
              </button>
              <Link to="/" aria-label="SimAI">
                <Wordmark />
              </Link>
            </div>
            <div className="ml-auto flex items-center gap-2">
              <CompanionStatus />
              <NotificationBell />
            </div>
          </div>
        </header>
        <main className={cn("mx-auto w-full flex-1 px-4 py-8", width)}>
          <MfaBanner />
          {children}
        </main>
      </div>
      {open ? <MobileDrawer onClose={() => setOpen(false)} /> : null}
    </div>
  );
}
