import { useSuspenseQuery } from "@tanstack/react-query";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import { api, usageReportUrl, type ReportRow } from "@/lib/api";

/** Bar heights in percent of the most expensive day (0 when nothing was spent). */
export function barHeights(rows: Pick<ReportRow, "cost">[]): number[] {
  const costs = rows.map((r) => Math.max(0, Number(r.cost) || 0));
  const max = Math.max(0, ...costs);
  return costs.map((c) => (max > 0 ? Math.round((c / max) * 100) : 0));
}

const KINDS = ["chat", "proactive", "briefing", "followup", "memory", "other"] as const;

export function kindKey(kind: string): MessageKey | null {
  return (KINDS as readonly string[]).includes(kind)
    ? (`activity.kind.${kind}` as MessageKey)
    : null;
}

export function money(value: string): string {
  const n = Number(value);
  return Number.isFinite(n) ? `$${n.toFixed(n !== 0 && n < 0.01 ? 4 : 2)}` : value;
}

/** The last 30 days as CSS bars (no chart library), the split by kind and a CSV link. */
export function CostChart() {
  const { t, locale } = useI18n();
  const { data: days } = useSuspenseQuery({
    queryKey: ["usage-report", "day"],
    queryFn: () => api.usageReport("day"),
  });
  const { data: kinds } = useSuspenseQuery({
    queryKey: ["usage-report", "kind"],
    queryFn: () => api.usageReport("kind"),
  });
  const heights = barHeights(days.rows);
  const dayFormat = new Intl.DateTimeFormat(locale, { day: "numeric", month: "short" });
  const kindLabel = (kind: string) => {
    const key = kindKey(kind);
    return key ? t(key) : kind;
  };
  const label = (iso: string) => dayFormat.format(new Date(`${iso}T12:00:00`));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-2xl font-semibold">{money(days.total.cost)}</p>
        <p className="text-sm text-muted" data-testid="cost-projection">
          {t("activity.projected", {
            amount: money(days.month.projected),
            spent: money(days.month.spent),
          })}
        </p>
      </div>
      <ul
        className="flex h-32 items-end gap-0.5 border-b border-border"
        aria-label={t("activity.chartLabel")}
        data-testid="cost-bars"
      >
        {days.rows.map((row, i) => {
          const text = t("activity.dayCost", { day: label(row.key), amount: money(row.cost) });
          return (
            <li key={row.key} className="flex h-full flex-1 items-end" title={text}>
              <span className="sr-only">{text}</span>
              <span
                aria-hidden="true"
                className="w-full rounded-t-sm bg-accent"
                style={{ height: `${heights[i] ?? 0}%`, minHeight: Number(row.cost) > 0 ? 2 : 0 }}
              />
            </li>
          );
        })}
      </ul>
      <div className="flex justify-between text-xs text-muted">
        <span>{days.rows[0] ? label(days.rows[0].key) : ""}</span>
        <span>{days.rows.at(-1) ? label(days.rows.at(-1)?.key ?? "") : ""}</span>
      </div>
      <div>
        <h3 className="mb-2 text-xs font-semibold uppercase text-muted">{t("activity.byKind")}</h3>
        {kinds.rows.length === 0 ? (
          <p className="text-sm text-muted">{t("activity.noUsage")}</p>
        ) : (
          <ul className="divide-y divide-border text-sm" data-testid="cost-kinds">
            {kinds.rows.map((row) => (
              <li key={row.key} className="flex justify-between py-1.5">
                <span>{kindLabel(row.key)}</span>
                <span>
                  {money(row.cost)}{" "}
                  <span className="text-xs text-muted">
                    ({row.calls} {t("activity.calls").toLowerCase()})
                  </span>
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
      <a
        className="inline-block text-sm text-accent underline"
        href={usageReportUrl("day", "csv")}
        download
      >
        {t("activity.downloadCsv")}
      </a>
    </div>
  );
}
