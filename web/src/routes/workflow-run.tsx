import { useMutation, useQueryClient, useSuspenseQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { AppShell } from "@/components/app-shell";
import { Button } from "@/components/ui/button";
import { Card, ErrorText } from "@/components/ui/field";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import { api, ApiError, type WorkflowRunView } from "@/lib/api";

export const WORKFLOW_LABEL: Record<string, MessageKey> = {
  daily_briefing: "workflows.name.daily_briefing",
  quote_followup: "workflows.name.quote_followup",
};

const STATUS_LABEL: Record<WorkflowRunView["status"], MessageKey> = {
  running: "workflows.status.running",
  awaiting_model: "workflows.status.running",
  awaiting_approval: "workflows.status.awaiting_approval",
  completed: "workflows.status.completed",
  cancelled: "workflows.status.cancelled",
  expired: "workflows.status.expired",
  failed: "workflows.status.failed",
};

function Review({ run }: { run: WorkflowRunView }) {
  const { t, locale } = useI18n();
  const queryClient = useQueryClient();
  const items = run.approval?.items ?? [];
  const [selected, setSelected] = useState<string[]>(() => items.map((i) => i.ref));
  const decide = useMutation({
    mutationFn: (approve: boolean) => api.decideWorkflow(run.id, approve, approve ? selected : []),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["workflow-run"] }),
  });
  const toggle = (ref: string, on: boolean) =>
    setSelected((prev) => (on ? [...prev, ref] : prev.filter((r) => r !== ref)));
  const fmt = new Intl.DateTimeFormat(locale, { dateStyle: "short", timeStyle: "short" });
  const error =
    decide.error instanceof ApiError && decide.error.status === 409
      ? t("workflows.decisionConflict")
      : decide.error
        ? t("common.unexpectedError")
        : null;

  return (
    <div className="space-y-3">
      <p className="text-sm">{t("workflows.reviewHint")}</p>
      {run.expires_at ? (
        <p className="text-xs text-muted">
          {t("workflows.expiresAt", { time: fmt.format(new Date(run.expires_at)) })}
        </p>
      ) : null}
      <fieldset className="space-y-2" aria-label={t("workflows.items")}>
        {items.map((item) => (
          <label key={item.ref} className="flex items-start gap-2 text-sm">
            <input
              type="checkbox"
              className="mt-1"
              checked={selected.includes(item.ref)}
              onChange={(e) => toggle(item.ref, e.target.checked)}
            />
            <span>{item.label}</span>
          </label>
        ))}
      </fieldset>
      {error ? <ErrorText>{error}</ErrorText> : null}
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          disabled={decide.isPending || selected.length === 0}
          onClick={() => decide.mutate(true)}
        >
          {t("workflows.approve", { count: String(selected.length) })}
        </Button>
        <Button
          type="button"
          variant="outline"
          disabled={decide.isPending}
          onClick={() => decide.mutate(false)}
        >
          {t("workflows.reject")}
        </Button>
      </div>
    </div>
  );
}

export function WorkflowRunPage({ id }: { id: string }) {
  const { t, locale } = useI18n();
  const { data: run } = useSuspenseQuery({
    queryKey: ["workflow-run", id],
    queryFn: () => api.workflowRun(id),
    // Follow a running workflow without a manual reload.
    refetchInterval: (q) =>
      q.state.data && ["running", "awaiting_model"].includes(q.state.data.status) ? 2000 : false,
  });
  const fmt = new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" });
  const name = WORKFLOW_LABEL[run.workflow];

  return (
    <AppShell>
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-semibold">{name ? t(name) : run.workflow}</h1>
          <p className="text-sm text-muted">{fmt.format(new Date(run.created_at))}</p>
        </div>
        <Card>
          <div className="space-y-3" role="group" aria-label={t("workflows.review")}>
            <p className="text-sm font-medium" data-testid="workflow-status">
              {t(STATUS_LABEL[run.status])}
            </p>
            {run.status === "awaiting_approval" && run.approval ? (
              <Review run={run} />
            ) : run.approval?.approved ? (
              <p className="text-sm">
                {t("workflows.approvedCount", { count: String(run.approval.selected.length) })}
              </p>
            ) : null}
            {run.workflow === "quote_followup" ? (
              <Link to="/followups" className="text-sm text-accent underline">
                {t("workflows.openFollowups")}
              </Link>
            ) : null}
          </div>
        </Card>
      </div>
    </AppShell>
  );
}
