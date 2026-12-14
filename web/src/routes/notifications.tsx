import { useMutation, useQueryClient, useSuspenseQuery } from "@tanstack/react-query";
import { AppShell } from "@/components/app-shell";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/field";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import { api, type AppNotification } from "@/lib/api";
import { cn } from "@/lib/cn";
import { ApprovalCard } from "@/routes/chat";

const KIND: Record<string, MessageKey> = {
  automation: "notifications.kind.automation",
  "automation.result": "notifications.kind.result",
  "automation.failed": "notifications.kind.failed",
  "approval.needed": "notifications.kind.approval",
  briefing: "notifications.kind.briefing",
  "integration.reauth": "notifications.kind.reauth",
  "workflow.approval": "notifications.kind.workflowApproval",
  "followup.drafts": "notifications.kind.followupDrafts",
};

function NotificationItem({ n }: { n: AppNotification }) {
  const { t, locale } = useI18n();
  const queryClient = useQueryClient();
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["notifications"] });
  const read = useMutation({ mutationFn: () => api.readNotification(n.id), onSettled: refresh });
  const remove = useMutation({
    mutationFn: () => api.deleteNotification(n.id),
    onSettled: refresh,
  });
  const when = new Intl.DateTimeFormat(locale, { dateStyle: "short", timeStyle: "short" }).format(
    new Date(n.delivered_at),
  );
  const body =
    n.kind === "approval.needed" ? t("notifications.approvalBody", { count: n.body }) : n.body;
  return (
    <li
      className={cn("space-y-1 py-4", !n.read && "border-l-2 border-accent pl-3")}
      aria-label={n.title}
    >
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
        <span>{t(KIND[n.kind] ?? "notifications.kind.other")}</span>
        <span>·</span>
        <time dateTime={n.delivered_at}>{when}</time>
        {n.count > 1 ? <span>· ×{n.count}</span> : null}
        {n.priority === "high" ? (
          <span className="font-semibold text-danger">{t("notifications.high")}</span>
        ) : null}
      </div>
      <p className="font-medium">{n.title}</p>
      {body ? <p className="whitespace-pre-wrap text-sm">{body}</p> : null}
      <div className="flex gap-2 pt-1">
        {!n.read ? (
          <Button variant="outline" className="h-8 px-3" onClick={() => read.mutate()}>
            {t("notifications.markRead")}
          </Button>
        ) : null}
        <Button variant="ghost" className="h-8 px-3" onClick={() => remove.mutate()}>
          {t("notifications.delete")}
        </Button>
      </div>
    </li>
  );
}

export function NotificationsPage() {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const { data } = useSuspenseQuery({
    queryKey: ["notifications", "list"],
    queryFn: api.notifications,
  });
  const { data: pending } = useSuspenseQuery({
    queryKey: ["approvals", "pending"],
    queryFn: () => api.approvals("pending"),
  });
  const readAll = useMutation({
    mutationFn: api.readAllNotifications,
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["notifications"] }),
  });
  const refreshApprovals = () => {
    void queryClient.invalidateQueries({ queryKey: ["approvals"] });
    void queryClient.invalidateQueries({ queryKey: ["notifications"] });
  };
  return (
    <AppShell>
      <div className="space-y-6">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-2xl font-semibold">{t("notifications.title")}</h1>
            <p className="text-sm text-muted">{t("notifications.intro")}</p>
          </div>
          <Button
            variant="outline"
            onClick={() => readAll.mutate()}
            disabled={data.unread === 0 || readAll.isPending}
          >
            {t("notifications.readAll")}
          </Button>
        </div>
        {pending.length > 0 ? (
          <section aria-labelledby="pending-approvals" className="space-y-3">
            <h2
              id="pending-approvals"
              className="text-sm font-semibold uppercase tracking-wide text-muted"
            >
              {t("notifications.pendingApprovals")}
            </h2>
            {pending.map((a) => (
              <ApprovalCard key={a.id} approval={a} onDecided={refreshApprovals} />
            ))}
          </section>
        ) : null}
        <Card>
          {data.items.length === 0 ? (
            <p className="text-sm text-muted">{t("notifications.empty")}</p>
          ) : (
            <ul className="divide-y divide-border">
              {data.items.map((n) => (
                <NotificationItem key={n.id} n={n} />
              ))}
            </ul>
          )}
        </Card>
      </div>
    </AppShell>
  );
}
