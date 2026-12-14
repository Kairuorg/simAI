import { useSuspenseQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { AppShell } from "@/components/app-shell";
import { Card } from "@/components/ui/field";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import { api } from "@/lib/api";

const STATUS: { label: MessageKey; ready: boolean }[] = [
  { label: "today.status.auth", ready: true },
  { label: "today.status.agent", ready: true },
  { label: "today.status.memory", ready: true },
  { label: "today.status.proactive", ready: true },
];

export function TodayPage() {
  const { t } = useI18n();
  const { data: user } = useSuspenseQuery({ queryKey: ["me"], queryFn: api.me });
  const { data: profile } = useSuspenseQuery({ queryKey: ["profile"], queryFn: api.profile });

  return (
    <AppShell>
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-semibold">{t("today.title")}</h1>
          <p className="text-sm text-muted">
            {t("today.signedInAs", { email: user?.email ?? "" })}
          </p>
        </div>
        <Card>
          {profile.onboarding_completed ? (
            <p className="text-sm">
              {t("today.readyToChat", { name: profile.assistant_name })}{" "}
              <Link to="/chat" className="text-accent underline">
                {t("today.openChat")}
              </Link>
            </p>
          ) : (
            <p className="text-sm">
              {t("today.onboardingNeeded")}{" "}
              <Link to="/assistant" className="text-accent underline">
                {t("today.openAssistant")}
              </Link>
            </p>
          )}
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
      </div>
    </AppShell>
  );
}
