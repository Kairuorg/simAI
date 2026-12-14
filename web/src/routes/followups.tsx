import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useEffect, useState, type FormEvent } from "react";
import { AppShell } from "@/components/app-shell";
import { Button } from "@/components/ui/button";
import { Card, ErrorText, Field, Input } from "@/components/ui/field";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import {
  api,
  ApiError,
  dailyCron,
  gmailComposeUrl,
  gmailThreadUrl,
  parseDailyCron,
  parseKeywords,
  type ApprovalItem,
  type Automation,
  type FollowupParams,
  type Followup,
  type WorkflowRunView,
} from "@/lib/api";
import { cn } from "@/lib/cn";

const WORKFLOW = "quote_followup";
const BUSY: WorkflowRunView["status"][] = ["running", "awaiting_model"];
const DEFAULTS = {
  keywords: "teklif, fiyat teklifi, quote, proposal",
  label: "Teklif",
  waitDays: 3,
  time: "09:00",
  review: true,
};

const STATUS: Record<Followup["status"], { key: MessageKey; tone: string }> = {
  drafted: { key: "followups.status.drafted", tone: "bg-accent/15 text-accent" },
  replied: { key: "followups.status.replied", tone: "bg-green-600/15 text-green-700" },
  done: { key: "followups.status.done", tone: "bg-border/60 text-muted" },
  dismissed: { key: "followups.status.dismissed", tone: "bg-border/60 text-muted" },
};

const SOURCE_PROBLEM: Record<string, MessageKey> = {
  not_connected: "followups.problem.not_connected",
  reauth: "followups.problem.reauth",
  unavailable: "followups.problem.unavailable",
};

function refreshAll(qc: QueryClient) {
  return Promise.all([
    qc.invalidateQueries({ queryKey: ["followups"] }),
    qc.invalidateQueries({ queryKey: ["workflow-run"] }),
  ]);
}

function Pill({ tone, children }: { tone: string; children: string }) {
  return (
    <span className={cn("rounded-full px-2.5 py-0.5 text-xs font-medium", tone)}>{children}</span>
  );
}

/** What is happening now: checking Gmail, drafting, or how the last check went. */
function StatusLine({ run, checking }: { run: WorkflowRunView | null; checking: boolean }) {
  const { t, locale } = useI18n();
  if (checking || (run && BUSY.includes(run.status))) {
    const drafting = run?.approval?.approved === true;
    return (
      <p role="status" className="flex items-center gap-2 text-sm" data-testid="followup-progress">
        <span className="size-2 animate-pulse rounded-full bg-accent" aria-hidden />
        {t(drafting ? "followups.progress.drafting" : "followups.progress.checking")}
      </p>
    );
  }
  if (!run || run.status === "awaiting_approval") return null;
  const when = new Intl.DateTimeFormat(locale, { dateStyle: "short", timeStyle: "short" }).format(
    new Date(run.finished_at ?? run.created_at),
  );
  const problem = run.summary?.source ? SOURCE_PROBLEM[run.summary.source] : undefined;
  if (problem) {
    return (
      <p className="text-sm text-danger" data-testid="followup-progress">
        {t(problem)}{" "}
        <Link to="/integrations" className="underline">
          {t("followups.problem.fix")}
        </Link>
      </p>
    );
  }
  const found = run.summary?.found ?? 0;
  return (
    <p className="text-sm text-muted" data-testid="followup-progress">
      {found === 0
        ? t("followups.last.none", { time: when })
        : t("followups.last.found", { time: when, count: String(found) })}
    </p>
  );
}

function ReviewItem({
  item,
  checked,
  onChange,
}: {
  item: ApprovalItem;
  checked: boolean;
  onChange: (on: boolean) => void;
}) {
  const { t, locale } = useI18n();
  const sent = item.sent_at
    ? new Intl.DateTimeFormat(locale, { dateStyle: "medium" }).format(new Date(item.sent_at))
    : null;
  return (
    <label
      className={cn(
        "flex cursor-pointer gap-3 rounded-lg border p-4 transition-colors",
        checked ? "border-accent bg-accent/5" : "border-border",
      )}
    >
      <input
        type="checkbox"
        className="mt-1 size-4 accent-[var(--color-accent)]"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
        aria-label={item.subject ?? item.label}
      />
      <span className="min-w-0 space-y-1">
        <span className="block font-medium">{item.subject ?? item.label}</span>
        {item.recipient ? (
          <span className="block text-sm text-muted">
            {item.recipient}
            {sent ? ` · ${sent}` : ""}
            {item.days ? ` · ${t("followups.review.waited", { days: item.days })}` : ""}
          </span>
        ) : null}
        {item.snippet ? (
          <span className="line-clamp-2 block text-sm text-muted italic">{item.snippet}</span>
        ) : null}
      </span>
    </label>
  );
}

function ReviewCard({ run }: { run: WorkflowRunView }) {
  const { t, locale } = useI18n();
  const qc = useQueryClient();
  const items = run.approval?.items ?? [];
  const [selected, setSelected] = useState<string[]>(() => items.map((i) => i.ref));
  const decide = useMutation({
    mutationFn: (approve: boolean) => api.decideWorkflow(run.id, approve, approve ? selected : []),
    onSettled: () => refreshAll(qc),
  });
  const expires = run.expires_at
    ? new Intl.DateTimeFormat(locale, { dateStyle: "short", timeStyle: "short" }).format(
        new Date(run.expires_at),
      )
    : null;
  const error =
    decide.error instanceof ApiError && decide.error.status === 409
      ? t("workflows.decisionConflict")
      : decide.error
        ? t("common.unexpectedError")
        : null;
  return (
    <Card className="border-accent/60">
      <section className="space-y-4" aria-labelledby={`review-${run.id}`}>
        <div className="space-y-1">
          <h2 id={`review-${run.id}`} className="text-lg font-semibold">
            {t("followups.review.title", { count: String(items.length) })}
          </h2>
          <p className="text-sm text-muted">
            {t("followups.review.hint")}
            {expires ? ` ${t("followups.review.expires", { time: expires })}` : ""}
          </p>
        </div>
        <fieldset className="space-y-2" aria-label={t("workflows.items")}>
          {items.map((item) => (
            <ReviewItem
              key={item.ref}
              item={item}
              checked={selected.includes(item.ref)}
              onChange={(on) =>
                setSelected((prev) =>
                  on ? [...prev, item.ref] : prev.filter((r) => r !== item.ref),
                )
              }
            />
          ))}
        </fieldset>
        {error ? <ErrorText>{error}</ErrorText> : null}
        <div className="flex flex-wrap gap-2">
          <Button
            disabled={decide.isPending || selected.length === 0}
            onClick={() => decide.mutate(true)}
          >
            {t("followups.review.approve", { count: String(selected.length) })}
          </Button>
          <Button variant="ghost" disabled={decide.isPending} onClick={() => decide.mutate(false)}>
            {t("followups.review.skipAll")}
          </Button>
        </div>
      </section>
    </Card>
  );
}

function DraftCard({ f, account }: { f: Followup; account: string | null }) {
  const { t, locale } = useI18n();
  const qc = useQueryClient();
  const [subject, setSubject] = useState(f.draft_subject ?? "");
  const [body, setBody] = useState(f.draft_body ?? "");
  const [opened, setOpened] = useState(false);
  const [copied, setCopied] = useState(false);
  const dirty = subject !== (f.draft_subject ?? "") || body !== (f.draft_body ?? "");
  const update = useMutation({
    mutationFn: (patch: Parameters<typeof api.updateFollowup>[1]) =>
      api.updateFollowup(f.id, patch),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["followups"] }),
  });
  const saveIfDirty = () => {
    if (dirty && subject.trim() && body.trim()) {
      update.mutate({ draft_subject: subject, draft_body: body });
    }
  };
  const compose = gmailComposeUrl({ to: f.recipient, subject, body }, account);
  const thread = gmailThreadUrl(f.thread_id, account);
  const sent = new Intl.DateTimeFormat(locale, { dateStyle: "medium" }).format(new Date(f.sent_at));
  const open = f.status === "drafted" || f.status === "replied";
  const status = STATUS[f.status];

  return (
    <li aria-label={f.subject}>
      <Card className="p-5 sm:p-6">
        <div className="space-y-4">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0">
              <p className="font-semibold">{f.subject}</p>
              <p className="text-sm text-muted">
                {t("followups.sentTo", { recipient: f.recipient, date: sent })}
              </p>
            </div>
            <span data-testid="followup-status">
              <Pill tone={status.tone}>{t(status.key)}</Pill>
            </span>
          </div>

          {f.status === "replied" ? (
            <p className="rounded-md bg-green-600/10 p-3 text-sm">{t("followups.repliedHint")}</p>
          ) : null}

          {open && f.draft_body !== null ? (
            <div className="space-y-2">
              <label className="sr-only" htmlFor={`subject-${f.id}`}>
                {t("followups.draftSubject")}
              </label>
              <Input
                id={`subject-${f.id}`}
                value={subject}
                maxLength={200}
                onChange={(e) => setSubject(e.target.value)}
                onBlur={saveIfDirty}
              />
              <label className="sr-only" htmlFor={`body-${f.id}`}>
                {t("followups.draftBody")}
              </label>
              <textarea
                id={`body-${f.id}`}
                data-testid="followup-draft"
                className="min-h-48 w-full rounded-md border border-border bg-surface p-3 text-sm leading-relaxed"
                value={body}
                maxLength={4000}
                onChange={(e) => setBody(e.target.value)}
                onBlur={saveIfDirty}
              />
              <p className="text-xs text-muted">
                {t(
                  f.draft_source === "model"
                    ? "followups.source.model"
                    : "followups.source.template",
                )}
                {update.isPending ? ` · ${t("followups.saving")}` : ""}
                {update.isSuccess && !dirty ? ` · ${t("followups.saved")}` : ""}
              </p>
            </div>
          ) : f.draft_body ? (
            <p className="whitespace-pre-wrap rounded-md border border-border p-3 text-sm text-muted">
              {f.draft_body}
            </p>
          ) : null}

          {open && opened ? (
            <div className="flex flex-wrap items-center gap-2 rounded-md bg-accent/10 p-3 text-sm">
              <span>{t("followups.didYouSend")}</span>
              <Button className="h-8 px-3" onClick={() => update.mutate({ status: "done" })}>
                {t("followups.yesSent")}
              </Button>
              <Button variant="ghost" className="h-8 px-3" onClick={() => setOpened(false)}>
                {t("followups.notYet")}
              </Button>
            </div>
          ) : null}

          {open ? (
            <div className="flex flex-wrap gap-2">
              {compose && f.draft_body !== null ? (
                <a
                  className="inline-flex h-10 items-center rounded-md bg-accent px-4 text-sm font-medium text-accent-contrast hover:opacity-90"
                  href={compose}
                  target="_blank"
                  rel="noopener noreferrer"
                  onClick={() => {
                    saveIfDirty();
                    setOpened(true);
                  }}
                >
                  {t("followups.sendInGmail")}
                </a>
              ) : null}
              {f.draft_body !== null ? (
                <Button
                  variant="outline"
                  onClick={() => {
                    void navigator.clipboard.writeText(body).then(() => setCopied(true));
                  }}
                >
                  {copied ? t("followups.copied") : t("followups.copy")}
                </Button>
              ) : null}
              {thread ? (
                <a
                  className="inline-flex h-10 items-center rounded-md px-4 text-sm text-muted hover:bg-border/40 hover:text-text"
                  href={thread}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {t("followups.openThread")}
                </a>
              ) : null}
              <Button
                variant="ghost"
                disabled={update.isPending}
                onClick={() =>
                  update.mutate({ status: f.status === "replied" ? "done" : "dismissed" })
                }
              >
                {t(f.status === "replied" ? "followups.close" : "followups.dismiss")}
              </Button>
            </div>
          ) : null}
          {update.error ? <ErrorText>{t("common.unexpectedError")}</ErrorText> : null}
        </div>
      </Card>
    </li>
  );
}

function SettingsPanel({ rule, onSaved }: { rule: Automation | null; onSaved: () => void }) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const params: FollowupParams = rule?.action.kind === "workflow" ? (rule.action.params ?? {}) : {};
  const daily = rule?.schedule ? parseDailyCron(rule.schedule.cron) : null;
  const [keywords, setKeywords] = useState(params.keywords?.join(", ") ?? DEFAULTS.keywords);
  const [label, setLabel] = useState(params.label ?? DEFAULTS.label);
  const [waitDays, setWaitDays] = useState(params.wait_days ?? DEFAULTS.waitDays);
  const [time, setTime] = useState(daily?.time ?? DEFAULTS.time);
  const [review, setReview] = useState(params.require_review ?? DEFAULTS.review);
  const save = useMutation({
    mutationFn: async () => {
      const action = {
        kind: "workflow" as const,
        workflow: "quote_followup" as const,
        title: t("followups.title"),
        params: {
          keywords: parseKeywords(keywords),
          label: label.trim(),
          wait_days: waitDays,
          require_review: review,
        },
      };
      const cron = dailyCron(time, true);
      return rule
        ? api.updateAutomation(rule.id, { action, cron })
        : api.createAutomation({ name: t("followups.title"), action, cron });
    },
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["automations"] });
      onSaved();
    },
  });
  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate();
  };
  return (
    <form className="space-y-4" onSubmit={onSubmit} aria-label={t("followups.settings.title")}>
      <Field
        label={t("automations.followup.keywords")}
        hint={t("automations.followup.keywordsHint")}
        htmlFor="fu-keywords"
      >
        <Input
          id="fu-keywords"
          value={keywords}
          maxLength={400}
          onChange={(e) => setKeywords(e.target.value)}
        />
      </Field>
      <div className="grid gap-4 sm:grid-cols-3">
        <Field
          label={t("automations.followup.label")}
          hint={t("automations.followup.labelHint")}
          htmlFor="fu-label"
        >
          <Input
            id="fu-label"
            value={label}
            maxLength={40}
            onChange={(e) => setLabel(e.target.value)}
          />
        </Field>
        <Field label={t("automations.followup.waitDays")} htmlFor="fu-wait">
          <Input
            id="fu-wait"
            type="number"
            min={0}
            max={30}
            value={waitDays}
            onChange={(e) => setWaitDays(Number(e.target.value))}
          />
        </Field>
        <Field
          label={t("followups.settings.time")}
          hint={t("followups.settings.timeHint")}
          htmlFor="fu-time"
        >
          <Input
            id="fu-time"
            type="time"
            value={time}
            required
            onChange={(e) => setTime(e.target.value)}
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
      {save.error ? (
        <ErrorText>
          {save.error instanceof ApiError ? save.error.message : t("common.unexpectedError")}
        </ErrorText>
      ) : null}
      <Button type="submit" disabled={save.isPending}>
        {rule ? t("followups.settings.save") : t("followups.settings.start")}
      </Button>
    </form>
  );
}

/** A started check is over once a run newer than the click is no longer busy. */
function isChecking(since: number | null, run: WorkflowRunView | null): boolean {
  if (since === null) return false;
  if (!run) return true;
  const newer = new Date(run.created_at).getTime() >= since - 5000;
  return !(newer && !BUSY.includes(run.status));
}

export function FollowupsPage() {
  const { t } = useI18n();
  const qc = useQueryClient();
  const [closed, setClosed] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [checkingSince, setCheckingSince] = useState<number | null>(null);

  const integrations = useQuery({ queryKey: ["integrations"], queryFn: api.integrations });
  const connection = integrations.data?.providers[0]?.connection ?? null;
  const gmailReady = connection?.status === "active" && connection.capabilities.includes("gmail");
  const automations = useQuery({ queryKey: ["automations"], queryFn: api.automations });
  const rule =
    automations.data?.find((a) => a.action.kind === "workflow" && a.action.workflow === WORKFLOW) ??
    null;

  const latest = useQuery({
    queryKey: ["workflow-run", "latest", WORKFLOW],
    queryFn: () => api.latestWorkflow(WORKFLOW),
    // Poll only while something is happening.
    refetchInterval: (q) => {
      const current = q.state.data?.run ?? null;
      return isChecking(checkingSince, current) || (current && BUSY.includes(current.status))
        ? 2000
        : false;
    },
  });
  const run: WorkflowRunView | null = latest.data?.run ?? null;
  const checking = isChecking(checkingSince, run);
  const checkDone = checkingSince !== null && !checking;
  const waiting = useQuery({
    queryKey: ["workflow-run", "waiting"],
    queryFn: api.waitingWorkflows,
    select: (runs) => runs.filter((r) => r.workflow === WORKFLOW),
  });
  const followups = useQuery({
    queryKey: ["followups", closed],
    queryFn: () => api.followups(closed),
    placeholderData: keepPreviousData,
  });

  useEffect(() => {
    if (checkDone) void refreshAll(qc);
  }, [checkDone, qc]);
  // Drafting finished: show the new drafts.
  const runStatus = run?.status;
  useEffect(() => {
    if (runStatus === "completed") void qc.invalidateQueries({ queryKey: ["followups"] });
  }, [runStatus, qc]);
  useEffect(() => {
    if (checkingSince === null) return;
    const timer = setTimeout(() => setCheckingSince(null), 60_000);
    return () => clearTimeout(timer);
  }, [checkingSince]);

  const check = useMutation({
    mutationFn: () => (rule ? api.runAutomation(rule.id) : Promise.reject(new Error("no rule"))),
    onSuccess: () => {
      setCheckingSince(Date.now());
      void qc.invalidateQueries({ queryKey: ["workflow-run"] });
    },
  });

  const drafts = followups.data ?? [];
  const reviews = waiting.data ?? [];
  const busy = checking || (run !== null && BUSY.includes(run.status));

  return (
    <AppShell>
      <div className="space-y-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1">
            <h1 className="text-2xl font-semibold">{t("followups.title")}</h1>
            <p className="max-w-prose text-sm text-muted">{t("followups.intro")}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            {rule ? (
              <Button
                onClick={() => check.mutate()}
                disabled={!gmailReady || busy || check.isPending || !rule.enabled}
              >
                {t("followups.checkNow")}
              </Button>
            ) : null}
            {rule ? (
              <Button variant="outline" onClick={() => setShowSettings((v) => !v)}>
                {t("followups.settings.title")}
              </Button>
            ) : null}
          </div>
        </div>

        {integrations.data && !gmailReady ? (
          <Card>
            <div className="space-y-2">
              <p className="font-medium">{t("followups.connectTitle")}</p>
              <p className="text-sm text-muted">{t("followups.connectHint")}</p>
              <Link to="/integrations" className="text-sm text-accent underline">
                {t("followups.connectLink")}
              </Link>
            </div>
          </Card>
        ) : null}

        {automations.data && !rule ? (
          <Card>
            <div className="space-y-4">
              <div className="space-y-1">
                <h2 className="text-lg font-semibold">{t("followups.setupTitle")}</h2>
                <p className="text-sm text-muted">{t("followups.setupHint")}</p>
              </div>
              <SettingsPanel rule={null} onSaved={() => undefined} />
            </div>
          </Card>
        ) : null}

        {rule && showSettings ? (
          <Card>
            <div className="space-y-4">
              <h2 className="text-lg font-semibold">{t("followups.settings.title")}</h2>
              <SettingsPanel rule={rule} onSaved={() => setShowSettings(false)} />
            </div>
          </Card>
        ) : null}

        {rule ? (
          <div className="space-y-1">
            <StatusLine run={run} checking={checking} />
            {rule.schedule?.next_run_at && rule.enabled ? (
              <p className="text-xs text-muted">
                {t("followups.schedule", {
                  time: parseDailyCron(rule.schedule.cron)?.time ?? rule.schedule.cron,
                })}
              </p>
            ) : null}
          </div>
        ) : null}

        {reviews.map((r) => (
          <ReviewCard key={r.id} run={r} />
        ))}

        <section className="space-y-3" aria-labelledby="drafts-title">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 id="drafts-title" className="text-lg font-semibold">
              {t("followups.drafts")}
            </h2>
            <label className="flex items-center gap-2 text-sm text-muted">
              <input
                type="checkbox"
                checked={closed}
                onChange={(e) => setClosed(e.target.checked)}
              />
              {t("followups.showClosed")}
            </label>
          </div>
          {followups.isError ? <ErrorText>{t("common.unexpectedError")}</ErrorText> : null}
          {!followups.data ? (
            <p className="text-sm text-muted">{t("common.loading")}</p>
          ) : drafts.length === 0 ? (
            <p className="rounded-xl border border-dashed border-border p-6 text-sm text-muted">
              {t("followups.empty")}
            </p>
          ) : (
            <ul className="space-y-4">
              {drafts.map((f) => (
                <DraftCard key={f.id} f={f} account={connection?.account_label ?? null} />
              ))}
            </ul>
          )}
        </section>
      </div>
    </AppShell>
  );
}
