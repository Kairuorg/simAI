import { useMutation, useQuery, useQueryClient, useSuspenseQuery } from "@tanstack/react-query";
import { useState } from "react";
import { AppShell } from "@/components/app-shell";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/field";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import { ApiError, api, type AppNotification } from "@/lib/api";
import { disablePush, enablePush, PushPermissionError, pushState } from "@/lib/push";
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

const PUSH_HINT: Record<string, MessageKey> = {
  unsupported: "push.unsupported",
  denied: "push.denied",
};

function PushCard() {
  const { t, locale } = useI18n();
  const queryClient = useQueryClient();
  const [message, setMessage] = useState<string | null>(null);
  const state = useQuery({ queryKey: ["push", "state"], queryFn: pushState });
  const devices = useQuery({ queryKey: ["push", "devices"], queryFn: api.pushDevices });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["push"] });
  const fail = (err: unknown) => {
    if (err instanceof PushPermissionError) setMessage(t("push.denied"));
    else if (err instanceof ApiError && err.code === "invalid_subscription")
      setMessage(t("push.rejected"));
    else setMessage(t("push.failed"));
  };
  const toggle = useMutation({
    mutationFn: async (on: boolean) => {
      setMessage(null);
      if (on) await enablePush();
      else await disablePush();
    },
    onError: fail,
    onSettled: refresh,
  });
  const test = useMutation({
    mutationFn: () => api.pushTest(state.data?.endpoint ?? undefined),
    onSuccess: (r) => setMessage(r.sent > 0 ? t("push.testSent") : t("push.testFailed")),
    onError: fail,
    onSettled: refresh,
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.pushRemoveDevice(id),
    onSettled: refresh,
  });
  if (devices.error instanceof ApiError && devices.error.status === 503) {
    return (
      <Card>
        <h2 className="font-semibold">{t("push.title")}</h2>
        <p className="text-sm text-muted">{t("push.unavailable")}</p>
      </Card>
    );
  }
  const current = state.data?.state;
  const on = current === "on";
  const hint = current ? PUSH_HINT[current] : undefined;
  const fmt = new Intl.DateTimeFormat(locale, { dateStyle: "short", timeStyle: "short" });
  const list = devices.data?.subscriptions ?? [];
  return (
    <Card>
      <section aria-labelledby="push-title" className="space-y-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <h2 id="push-title" className="font-semibold">
              {t("push.title")}
            </h2>
            <p className="text-sm text-muted">{t("push.intro")}</p>
          </div>
          <div className="flex gap-2">
            {on ? (
              <Button variant="outline" onClick={() => test.mutate()} disabled={test.isPending}>
                {t("push.test")}
              </Button>
            ) : null}
            <Button
              variant={on ? "ghost" : "primary"}
              onClick={() => toggle.mutate(!on)}
              disabled={toggle.isPending || current === undefined || hint !== undefined}
            >
              {on ? t("push.turnOff") : t("push.turnOn")}
            </Button>
          </div>
        </div>
        {hint ? <p className="text-sm text-muted">{t(hint)}</p> : null}
        {message ? (
          <p role="status" className="text-sm">
            {message}
          </p>
        ) : null}
        {list.length > 0 ? (
          <ul className="divide-y divide-border text-sm" aria-label={t("push.devices")}>
            {list.map((d) => (
              <li key={d.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span>
                  <span className="font-medium">{d.label}</span>
                  <span className="text-muted">
                    {" · "}
                    {d.last_success_at
                      ? t("push.lastSent", { when: fmt.format(new Date(d.last_success_at)) })
                      : t("push.neverSent")}
                  </span>
                </span>
                <Button
                  variant="ghost"
                  className="h-8 px-3"
                  onClick={() => remove.mutate(d.id)}
                  aria-label={t("push.removeDevice", { name: d.label })}
                >
                  {t("notifications.delete")}
                </Button>
              </li>
            ))}
          </ul>
        ) : null}
      </section>
    </Card>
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
        <PushCard />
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
