import { useMutation, useQuery, useQueryClient, useSuspenseQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { AppShell } from "@/components/app-shell";
import { Button } from "@/components/ui/button";
import { Card, ErrorText, Field, Input, Select } from "@/components/ui/field";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import {
  api,
  ApiError,
  dailyCron,
  parseDailyCron,
  parseKeywords,
  type Automation,
} from "@/lib/api";

type Choice = "agent_run" | "workflow" | "followup" | "notify";

const KIND_LABEL: Record<Choice, MessageKey> = {
  agent_run: "automations.kind.agent_run",
  workflow: "automations.kind.workflow",
  followup: "automations.kind.followup",
  notify: "automations.kind.notify",
};

function choiceOf(action: Automation["action"]): Choice {
  if (action.kind === "workflow" && action.workflow === "quote_followup") return "followup";
  return action.kind;
}

const REASONS: Record<string, MessageKey> = {
  ok: "automations.reason.ok",
  cooldown: "automations.reason.cooldown",
  rate_limited: "automations.reason.rate_limited",
  autonomy: "automations.reason.autonomy",
  budget: "automations.reason.budget",
  emergency_stop: "automations.reason.emergency_stop",
  invalid_action: "automations.reason.invalid_action",
};

function Firings({ id }: { id: string }) {
  const { t, locale } = useI18n();
  const { data } = useQuery({
    queryKey: ["automations", id, "firings"],
    queryFn: () => api.firings(id),
  });
  if (!data) return <p className="text-xs text-muted">{t("common.loading")}</p>;
  if (data.length === 0) return <p className="text-xs text-muted">{t("automations.noFirings")}</p>;
  const fmt = new Intl.DateTimeFormat(locale, { dateStyle: "short", timeStyle: "short" });
  return (
    <ul className="space-y-1 text-xs">
      {data.map((f) => (
        <li key={f.id} className="flex gap-2">
          <time dateTime={f.created_at} className="text-muted">
            {fmt.format(new Date(f.created_at))}
          </time>
          <span className={f.decision === "fired" ? "text-accent" : "text-muted"}>
            {t(REASONS[f.reason] ?? "automations.reason.other")}
          </span>
        </li>
      ))}
    </ul>
  );
}

function AutomationRow({ a }: { a: Automation }) {
  const { t, locale } = useI18n();
  const queryClient = useQueryClient();
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["automations"] });
  const toggle = useMutation({
    mutationFn: () => api.updateAutomation(a.id, { enabled: !a.enabled }),
    onSettled: refresh,
  });
  const remove = useMutation({ mutationFn: () => api.deleteAutomation(a.id), onSettled: refresh });
  const run = useMutation({ mutationFn: () => api.runAutomation(a.id), onSettled: refresh });
  const daily = a.schedule ? parseDailyCron(a.schedule.cron) : null;
  const when = a.schedule
    ? daily
      ? t(daily.weekdaysOnly ? "automations.weekdaysAt" : "automations.dailyAt", {
          time: daily.time,
        })
      : a.schedule.cron
    : t("automations.onEvent", { type: a.event_type });
  const next = a.schedule?.next_run_at
    ? new Intl.DateTimeFormat(locale, { dateStyle: "short", timeStyle: "short" }).format(
        new Date(a.schedule.next_run_at),
      )
    : null;
  const what = t(KIND_LABEL[choiceOf(a.action)]);
  return (
    <li className="space-y-2 py-4" aria-label={a.name}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="font-medium">{a.name}</p>
          <p className="text-xs text-muted">
            {what} · {when}
            {next && a.enabled ? ` · ${t("automations.next", { time: next })}` : ""}
            {!a.enabled ? ` · ${t("automations.paused")}` : ""}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {a.schedule ? (
            <Button
              variant="outline"
              className="h-8 px-3"
              onClick={() => run.mutate()}
              disabled={!a.enabled || run.isPending}
            >
              {t("automations.runNow")}
            </Button>
          ) : null}
          <Button variant="outline" className="h-8 px-3" onClick={() => toggle.mutate()}>
            {a.enabled ? t("automations.pause") : t("automations.resume")}
          </Button>
          <Button variant="ghost" className="h-8 px-3" onClick={() => remove.mutate()}>
            {t("automations.delete")}
          </Button>
        </div>
      </div>
      {run.isSuccess ? (
        <p role="status" className="text-xs text-accent">
          {t("automations.started")}
        </p>
      ) : null}
      <details className="text-sm">
        <summary className="cursor-pointer text-xs text-muted">{t("automations.history")}</summary>
        <div className="mt-2 space-y-2">
          {a.action.kind === "agent_run" ? (
            <p className="whitespace-pre-wrap text-xs">{a.action.prompt}</p>
          ) : null}
          <Firings id={a.id} />
        </div>
      </details>
    </li>
  );
}

function NewAutomation() {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [time, setTime] = useState("07:30");
  const [weekdays, setWeekdays] = useState(false);
  const [kind, setKind] = useState<Choice>("agent_run");
  const [text, setText] = useState("");
  const [keywords, setKeywords] = useState("teklif, fiyat teklifi, quote, proposal");
  const [label, setLabel] = useState("Teklif");
  const [waitDays, setWaitDays] = useState(3);
  const [review, setReview] = useState(true);
  const create = useMutation({
    mutationFn: api.createAutomation,
    onSuccess: async () => {
      setName("");
      setText("");
      await queryClient.invalidateQueries({ queryKey: ["automations"] });
    },
  });
  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate({
      name,
      cron: dailyCron(time, weekdays),
      action:
        kind === "agent_run"
          ? { kind: "agent_run", prompt: text, title: name }
          : kind === "workflow"
            ? { kind: "workflow", workflow: "daily_briefing", title: name }
            : kind === "followup"
              ? {
                  kind: "workflow",
                  workflow: "quote_followup",
                  title: name,
                  params: {
                    keywords: parseKeywords(keywords),
                    label: label.trim(),
                    wait_days: waitDays,
                    require_review: review,
                  },
                }
              : { kind: "notify", title: name, body: text },
    });
  };
  const error =
    create.error instanceof ApiError
      ? create.error.message
      : create.error
        ? t("common.unexpectedError")
        : null;
  return (
    <Card>
      <h2 className="mb-4 font-semibold">{t("automations.new")}</h2>
      <form className="space-y-4" onSubmit={onSubmit}>
        <Field label={t("automations.name")} htmlFor="auto-name">
          <Input
            id="auto-name"
            value={name}
            maxLength={120}
            required
            onChange={(e) => setName(e.target.value)}
          />
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={t("automations.time")} hint={t("automations.timeHint")} htmlFor="auto-time">
            <Input
              id="auto-time"
              type="time"
              value={time}
              required
              onChange={(e) => setTime(e.target.value)}
            />
          </Field>
          <Field label={t("automations.days")} htmlFor="auto-days">
            <Select
              id="auto-days"
              value={weekdays ? "weekdays" : "daily"}
              onChange={(e) => setWeekdays(e.target.value === "weekdays")}
            >
              <option value="daily">{t("automations.everyDay")}</option>
              <option value="weekdays">{t("automations.weekdays")}</option>
            </Select>
          </Field>
        </div>
        <Field label={t("automations.action")} htmlFor="auto-kind">
          <Select
            id="auto-kind"
            value={kind}
            onChange={(e) => {
              const next = e.target.value as Choice;
              setKind(next);
              if (next === "followup") setWeekdays(true);
            }}
          >
            <option value="agent_run">{t("automations.kind.agent_run")}</option>
            <option value="workflow">{t("automations.kind.workflow")}</option>
            <option value="followup">{t("automations.kind.followup")}</option>
            <option value="notify">{t("automations.kind.notify")}</option>
          </Select>
        </Field>
        {kind === "workflow" ? (
          <p className="text-xs text-muted">{t("automations.workflowHint")}</p>
        ) : kind === "followup" ? (
          <div className="space-y-4">
            <p className="text-xs text-muted">{t("automations.followupHint")}</p>
            <Field
              label={t("automations.followup.keywords")}
              hint={t("automations.followup.keywordsHint")}
              htmlFor="auto-keywords"
            >
              <Input
                id="auto-keywords"
                value={keywords}
                maxLength={400}
                onChange={(e) => setKeywords(e.target.value)}
              />
            </Field>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field
                label={t("automations.followup.label")}
                hint={t("automations.followup.labelHint")}
                htmlFor="auto-label"
              >
                <Input
                  id="auto-label"
                  value={label}
                  maxLength={40}
                  onChange={(e) => setLabel(e.target.value)}
                />
              </Field>
              <Field label={t("automations.followup.waitDays")} htmlFor="auto-wait">
                <Input
                  id="auto-wait"
                  type="number"
                  min={0}
                  max={30}
                  value={waitDays}
                  onChange={(e) => setWaitDays(Number(e.target.value))}
                />
              </Field>
            </div>
            <label className="flex items-start gap-2 text-sm">
              <input
                type="checkbox"
                className="mt-1"
                checked={review}
                onChange={(e) => setReview(e.target.checked)}
              />
              <span>{t("automations.followup.review")}</span>
            </label>
          </div>
        ) : (
          <Field
            label={kind === "agent_run" ? t("automations.prompt") : t("automations.message")}
            {...(kind === "agent_run" ? { hint: t("automations.promptHint") } : {})}
            htmlFor="auto-text"
          >
            <textarea
              id="auto-text"
              className="min-h-24 w-full rounded-md border border-border bg-surface p-3 text-sm"
              value={text}
              maxLength={kind === "agent_run" ? 4000 : 2000}
              required={kind === "agent_run"}
              onChange={(e) => setText(e.target.value)}
            />
          </Field>
        )}
        {error ? <ErrorText>{error}</ErrorText> : null}
        <Button type="submit" disabled={create.isPending}>
          {t("automations.create")}
        </Button>
      </form>
    </Card>
  );
}

export function AutomationsPage() {
  const { t } = useI18n();
  const { data } = useSuspenseQuery({ queryKey: ["automations"], queryFn: api.automations });
  return (
    <AppShell>
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-semibold">{t("automations.title")}</h1>
          <p className="text-sm text-muted">{t("automations.intro")}</p>
        </div>
        <Card>
          {data.length === 0 ? (
            <p className="text-sm text-muted">{t("automations.empty")}</p>
          ) : (
            <ul className="divide-y divide-border">
              {data.map((a) => (
                <AutomationRow key={a.id} a={a} />
              ))}
            </ul>
          )}
        </Card>
        <NewAutomation />
      </div>
    </AppShell>
  );
}
