import { useMutation, useQueryClient, useSuspenseQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { Preferences, Wordmark } from "@/components/preferences";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/field";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import { api } from "@/lib/api";

const STATUS: { label: MessageKey; ready: boolean }[] = [
  { label: "today.status.auth", ready: true },
  { label: "today.status.agent", ready: false },
  { label: "today.status.memory", ready: false },
];

export function TodayPage() {
  const { t } = useI18n();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { data: user } = useSuspenseQuery({ queryKey: ["me"], queryFn: api.me });
  const logout = useMutation({
    mutationFn: api.logout,
    onSettled: async () => {
      queryClient.setQueryData(["me"], null);
      await navigate({ to: "/login" });
    },
  });

  return (
    <div className="min-h-dvh">
      <header className="border-b border-border">
        <div className="mx-auto flex h-14 max-w-5xl items-center justify-between gap-4 px-4">
          <div className="flex items-center gap-6">
            <Wordmark />
            <nav aria-label="main">
              <span className="text-sm font-medium" aria-current="page">
                {t("nav.today")}
              </span>
            </nav>
          </div>
          <div className="flex items-center gap-2">
            <Preferences />
            <Button variant="ghost" onClick={() => logout.mutate()} disabled={logout.isPending}>
              {t("nav.logout")}
            </Button>
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-5xl space-y-6 px-4 py-8">
        <div>
          <h1 className="text-2xl font-semibold">{t("today.title")}</h1>
          <p className="text-sm text-muted">
            {t("today.signedInAs", { email: user?.email ?? "" })}
          </p>
        </div>
        <Card>
          <p className="text-sm">{t("today.phaseNotice")}</p>
        </Card>
        <Card>
          <h2 className="mb-4 text-sm font-semibold uppercase tracking-wide text-muted">
            {t("today.statusTitle")}
          </h2>
          <ul className="divide-y divide-border">
            {STATUS.map((s) => (
              <li key={s.label} className="flex items-center justify-between py-3 text-sm">
                <span>{t(s.label)}</span>
                <span className={s.ready ? "text-accent" : "text-muted"}>
                  {t(s.ready ? "today.status.ready" : "today.status.planned")}
                </span>
              </li>
            ))}
          </ul>
        </Card>
      </main>
    </div>
  );
}
