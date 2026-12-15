import { useSuspenseQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { AppShell } from "@/components/app-shell";
import { SimCharacter } from "@/components/sim/sim-character";
import { Card } from "@/components/ui/field";
import { useCompanion } from "@/features/companion/companion-provider";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import { api } from "@/lib/api";
import { WORKFLOW_LABEL } from "@/routes/workflow-run";

const STATUS: { label: MessageKey; ready: boolean }[] = [
  { label: "today.status.auth", ready: true },
  { label: "today.status.agent", ready: true },
  { label: "today.status.memory", ready: true },
  { label: "today.status.proactive", ready: true },
  { label: "today.status.integrations", ready: true },
];

/** The character large, with what it is doing and the latest message. */
function CompanionCard() {
  const { t } = useI18n();
  const companion = useCompanion();
  if (!companion?.enabled) return null;
  const bubble = companion.bubble;
  return (
    <Card>
      <div className="flex items-center gap-4" data-testid="today-companion">
        <SimCharacter
          state={companion.state}
          character={companion.character}
          still={companion.still}
          size={96}
        />
        <div className="min-w-0 space-y-1">
          <p className="text-xs uppercase tracking-wide text-muted">
            {t("companion.today.title", { name: companion.assistantName })}
          </p>
          <p className="text-lg font-medium" aria-live="polite">
            {companion.label}
          </p>
          {bubble ? (
            <button
              type="button"
              className="text-left text-sm text-accent underline"
              onClick={companion.openBubble}
            >
              {"raw" in bubble.text ? bubble.text.raw : t(bubble.text.key, bubble.text.vars)}
            </button>
          ) : null}
        </div>
      </div>
    </Card>
  );
}

export function TodayPage() {
  const { t } = useI18n();
  const { data: user } = useSuspenseQuery({ queryKey: ["me"], queryFn: api.me });
  const { data: profile } = useSuspenseQuery({ queryKey: ["profile"], queryFn: api.profile });
  const { data: latest } = useSuspenseQuery({
    queryKey: ["briefing", "latest"],
    queryFn: api.latestBriefing,
  });
  const briefing = latest.briefing;
  const { data: waiting } = useSuspenseQuery({
    queryKey: ["workflow-run", "waiting"],
    queryFn: api.waitingWorkflows,
  });

  return (
    <AppShell>
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-semibold">{t("today.title")}</h1>
          <p className="text-sm text-muted">
            {t("today.signedInAs", { email: user?.email ?? "" })}
          </p>
        </div>
        <CompanionCard />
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
        {waiting.length > 0 ? (
          <Card>
            <section aria-labelledby="waiting-title" className="space-y-2">
              <h2
                id="waiting-title"
                className="text-sm font-semibold uppercase tracking-wide text-muted"
              >
                {t("today.waiting")}
              </h2>
              <ul className="space-y-1 text-sm" data-testid="waiting-workflows">
                {waiting.map((run) => {
                  const name = WORKFLOW_LABEL[run.workflow];
                  return (
                    <li key={run.id}>
                      {run.workflow === "quote_followup" ? (
                        <Link to="/followups" className="text-accent underline">
                          {name ? t(name) : run.workflow}
                        </Link>
                      ) : (
                        <Link
                          to="/workflows/$id"
                          params={{ id: run.id }}
                          className="text-accent underline"
                        >
                          {name ? t(name) : run.workflow}
                        </Link>
                      )}{" "}
                      ·{" "}
                      {t("today.waitingItems", {
                        count: String(run.approval?.items.length ?? 0),
                      })}
                    </li>
                  );
                })}
              </ul>
            </section>
          </Card>
        ) : null}
        <Card>
          <section aria-labelledby="briefing-title" className="space-y-2">
            <h2
              id="briefing-title"
              className="text-sm font-semibold uppercase tracking-wide text-muted"
            >
              {t("today.briefing")}
            </h2>
            {briefing ? (
              <div data-testid="latest-briefing">
                <p className="font-medium">{briefing.title}</p>
                <p className="whitespace-pre-wrap text-sm">{briefing.body}</p>
              </div>
            ) : (
              <p className="text-sm">
                {t("today.noBriefing")}{" "}
                <Link to="/automations" className="text-accent underline">
                  {t("today.setUpBriefing")}
                </Link>
              </p>
            )}
          </section>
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
