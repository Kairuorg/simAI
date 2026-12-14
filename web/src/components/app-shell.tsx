import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { NotificationBell } from "@/components/notification-bell";
import { Preferences, Wordmark } from "@/components/preferences";
import { Button } from "@/components/ui/button";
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
  | "/activity"
  | "/assistant";

const NAV: { to: NavTarget; label: MessageKey }[] = [
  { to: "/", label: "nav.today" },
  { to: "/chat", label: "nav.chat" },
  { to: "/memory", label: "nav.memory" },
  { to: "/goals", label: "nav.goals" },
  { to: "/automations", label: "nav.automations" },
  { to: "/followups", label: "nav.followups" },
  { to: "/feeds", label: "nav.feeds" },
  { to: "/integrations", label: "nav.integrations" },
  { to: "/activity", label: "nav.activity" },
  { to: "/assistant", label: "nav.assistant" },
];

export function AppShell({ children, wide = false }: { children: ReactNode; wide?: boolean }) {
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
  const width = wide ? "max-w-6xl" : "max-w-5xl";
  return (
    <div className="flex min-h-dvh flex-col">
      <header className="border-b border-border">
        <div className={cn("mx-auto flex h-14 items-center justify-between gap-4 px-4", width)}>
          <div className="flex items-center gap-6">
            <Wordmark />
            <nav aria-label="main" className="flex flex-wrap items-center gap-x-4 gap-y-1">
              {NAV.map((item) => (
                <Link
                  key={item.to}
                  to={item.to}
                  className="text-sm text-muted hover:text-text"
                  activeOptions={{ exact: true, includeSearch: false }}
                  activeProps={{ className: "font-medium !text-text", "aria-current": "page" }}
                >
                  {t(item.label)}
                </Link>
              ))}
            </nav>
          </div>
          <div className="flex items-center gap-2">
            <NotificationBell />
            <Preferences />
            <Button variant="ghost" onClick={() => logout.mutate()} disabled={logout.isPending}>
              {t("nav.logout")}
            </Button>
          </div>
        </div>
      </header>
      <main className={cn("mx-auto w-full flex-1 px-4 py-8", width)}>{children}</main>
    </div>
  );
}
