import { useMutation, useSuspenseQuery } from "@tanstack/react-query";
import { AppShell } from "@/components/app-shell";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/field";
import { CostChart, money } from "@/components/usage/cost-chart";
import { useI18n } from "@/i18n/i18n";
import { api, type UsageRow } from "@/lib/api";

function UsageTable({ rows }: { rows: UsageRow[] }) {
  const { t } = useI18n();
  if (rows.length === 0) return <p className="text-sm text-muted">{t("activity.noUsage")}</p>;
  return (
    <table className="w-full text-left text-sm">
      <thead className="text-xs uppercase text-muted">
        <tr>
          <th className="py-2 font-medium">{t("activity.model")}</th>
          <th className="py-2 font-medium">{t("activity.calls")}</th>
          <th className="py-2 font-medium">{t("activity.tokens")}</th>
          <th className="py-2 text-right font-medium">{t("activity.cost")}</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-border">
        {rows.map((r) => (
          <tr key={r.model}>
            <td className="py-2 font-mono text-xs">{r.model}</td>
            <td className="py-2">
              {r.calls}
              {r.errors ? ` (${t("activity.errors", { n: String(r.errors) })})` : ""}
            </td>
            <td className="py-2">
              {r.input_tokens.toLocaleString()} / {r.output_tokens.toLocaleString()}
            </td>
            <td className="py-2 text-right">{money(r.cost_estimated)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function ActivityPage() {
  const { t, locale } = useI18n();
  const { data: usage } = useSuspenseQuery({ queryKey: ["usage"], queryFn: api.usage });
  const { data: audit } = useSuspenseQuery({ queryKey: ["audit"], queryFn: () => api.audit(200) });
  const verify = useMutation({ mutationFn: api.verifyAudit });
  const time = new Intl.DateTimeFormat(locale, { dateStyle: "short", timeStyle: "medium" });

  return (
    <AppShell>
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-semibold">{t("activity.title")}</h1>
          <p className="text-sm text-muted">{t("activity.intro")}</p>
        </div>
        <div className="grid gap-6 md:grid-cols-2">
          <Card>
            <h2 className="mb-1 text-sm font-semibold">{t("activity.today")}</h2>
            <p className="mb-4 text-2xl font-semibold">
              {money(usage.today.total)}{" "}
              <span className="text-sm font-normal text-muted">
                / {money(usage.limits.daily_usd)} {t("activity.dailyLimit")}
              </span>
            </p>
            <UsageTable rows={usage.today.models} />
          </Card>
          <Card>
            <h2 className="mb-1 text-sm font-semibold">{t("activity.month")}</h2>
            <p className="mb-4 text-2xl font-semibold">{money(usage.month.total)}</p>
            <UsageTable rows={usage.month.models} />
          </Card>
        </div>
        <Card>
          <h2 className="mb-3 text-sm font-semibold">{t("activity.last30")}</h2>
          <CostChart />
        </Card>
        <p className="text-xs text-muted">
          {t("activity.estimateNote", {
            run: money(usage.limits.run_usd),
            steps: String(usage.limits.run_iterations),
          })}
        </p>
        <Card>
          <div className="mb-4 flex items-center justify-between gap-4">
            <h2 className="text-sm font-semibold">{t("activity.audit")}</h2>
            <div className="flex items-center gap-3">
              {verify.data ? (
                <span
                  role="status"
                  className={verify.data.ok ? "text-sm text-accent" : "text-sm text-danger"}
                >
                  {verify.data.ok
                    ? t("activity.chainOk", { n: String(verify.data.checked) })
                    : t("activity.chainBroken", { id: String(verify.data.first_bad_id) })}
                </span>
              ) : null}
              <Button variant="outline" onClick={() => verify.mutate()} disabled={verify.isPending}>
                {t("activity.verify")}
              </Button>
            </div>
          </div>
          {audit.length === 0 ? (
            <p className="text-sm text-muted">{t("activity.noAudit")}</p>
          ) : (
            <ul className="divide-y divide-border text-sm">
              {audit.map((e) => (
                <li key={e.id} className="grid grid-cols-[10rem_12rem_1fr] gap-3 py-2">
                  <span className="text-xs text-muted">{time.format(new Date(e.ts))}</span>
                  <span className="font-mono text-xs">{e.action}</span>
                  <span className="truncate text-xs text-muted" title={JSON.stringify(e.details)}>
                    {e.actor}
                    {e.target ? ` · ${e.target}` : ""} · {JSON.stringify(e.details)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </AppShell>
  );
}
