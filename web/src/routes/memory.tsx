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
  MEMORY_TYPES,
  type MemoryItem,
  type MemoryType,
  type Sensitivity,
} from "@/lib/api";
import { cn } from "@/lib/cn";

type T = (key: MessageKey, vars?: Record<string, string>) => string;

const SENSITIVITIES: readonly Sensitivity[] = ["personal", "confidential", "restricted", "public"];

function errorText(t: T, error: unknown): string | null {
  if (!error) return null;
  if (error instanceof ApiError) {
    if (error.code === "duplicate") return t("memory.error.duplicate");
    if (error.code === "invalid_input") return t("memory.error.invalid_input");
    if (error.code === "memory_limit") return t("memory.error.memory_limit");
    return t("memory.error.generic", { message: error.message });
  }
  return t("common.unexpectedError");
}

function useRefresh() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: ["memory"] });
}

function Meta({ item }: { item: MemoryItem }) {
  const { t } = useI18n();
  return (
    <p className="mt-1 flex flex-wrap gap-x-2 text-xs text-muted">
      <span>{t(`memory.type.${item.type}`)}</span>
      <span>· {t(`memory.sensitivity.${item.sensitivity}`)}</span>
      <span>· {t(`memory.origin.${item.origin}`)}</span>
      {item.version > 1 ? <span>· {t("memory.version", { n: String(item.version) })}</span> : null}
    </p>
  );
}

function PendingCard({ item, byId }: { item: MemoryItem; byId: Map<string, MemoryItem> }) {
  const { t } = useI18n();
  const refresh = useRefresh();
  const [supersede, setSupersede] = useState<string[]>([]);
  const approve = useMutation({
    mutationFn: () => api.approveMemory(item.id, supersede),
    onSuccess: refresh,
  });
  const reject = useMutation({ mutationFn: () => api.rejectMemory(item.id), onSuccess: refresh });
  const conflicts = item.conflicts.filter((c) => byId.has(c.id));
  return (
    <li className="space-y-2 py-3" data-testid="pending-memory">
      <p className="text-sm">{item.content}</p>
      <Meta item={item} />
      {item.tainted ? <p className="text-xs text-danger">{t("memory.tainted")}</p> : null}
      {conflicts.length > 0 ? (
        <div className="rounded-md border border-border p-2 text-xs">
          <p className="mb-1 text-muted">{t("memory.conflictWith")}</p>
          {conflicts.map((c) => (
            <label key={c.id} className="flex items-start gap-2">
              <input
                type="checkbox"
                className="mt-0.5"
                checked={supersede.includes(c.id)}
                onChange={(e) =>
                  setSupersede((s) =>
                    e.target.checked ? [...s, c.id] : s.filter((x) => x !== c.id),
                  )
                }
              />
              <span>
                “{byId.get(c.id)?.content}” — {t("memory.supersede")}
              </span>
            </label>
          ))}
        </div>
      ) : null}
      <div className="flex gap-2">
        <Button onClick={() => approve.mutate()} disabled={approve.isPending || reject.isPending}>
          {t("memory.approve")}
        </Button>
        <Button
          variant="outline"
          onClick={() => reject.mutate()}
          disabled={approve.isPending || reject.isPending}
        >
          {t("memory.reject")}
        </Button>
      </div>
      {errorText(t, approve.error ?? reject.error) ? (
        <ErrorText>{errorText(t, approve.error ?? reject.error)}</ErrorText>
      ) : null}
    </li>
  );
}

function History({ id }: { id: string }) {
  const { t, locale } = useI18n();
  const detail = useQuery({ queryKey: ["memory", "detail", id], queryFn: () => api.memory(id) });
  const time = new Intl.DateTimeFormat(locale, { dateStyle: "short", timeStyle: "short" });
  if (!detail.data) return <p className="text-xs text-muted">{t("common.loading")}</p>;
  if (detail.data.versions.length === 0)
    return <p className="text-xs text-muted">{t("memory.noHistory")}</p>;
  return (
    <ul className="space-y-1 text-xs text-muted">
      {detail.data.versions.map((v) => (
        <li key={v.version}>
          {t("memory.version", { n: String(v.version) })} · {time.format(new Date(v.created_at))}:{" "}
          {v.content}
        </li>
      ))}
    </ul>
  );
}

function MemoryRow({ item }: { item: MemoryItem }) {
  const { t } = useI18n();
  const refresh = useRefresh();
  const [editing, setEditing] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [content, setContent] = useState(item.content);
  const [sensitivity, setSensitivity] = useState<Sensitivity>(item.sensitivity);
  const update = useMutation({
    mutationFn: () => api.updateMemory(item.id, { content, sensitivity }),
    onSuccess: async () => {
      setEditing(false);
      await refresh();
    },
  });
  const remove = useMutation({ mutationFn: () => api.deleteMemory(item.id), onSuccess: refresh });
  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    update.mutate();
  };
  return (
    <li className="py-3" data-testid="memory-item">
      {editing ? (
        <form className="space-y-2" onSubmit={onSubmit}>
          <textarea
            aria-label={t("memory.content")}
            className="w-full rounded-md border border-border bg-surface p-2 text-sm"
            value={content}
            maxLength={1000}
            rows={2}
            onChange={(e) => setContent(e.target.value)}
          />
          <Select
            aria-label={t("memory.sensitivity")}
            value={sensitivity}
            onChange={(e) => setSensitivity(e.target.value as Sensitivity)}
          >
            {SENSITIVITIES.map((s) => (
              <option key={s} value={s}>
                {t(`memory.sensitivity.${s}`)}
              </option>
            ))}
          </Select>
          <div className="flex gap-2">
            <Button type="submit" disabled={update.isPending}>
              {t("memory.save")}
            </Button>
            <Button type="button" variant="ghost" onClick={() => setEditing(false)}>
              {t("memory.cancel")}
            </Button>
          </div>
          {errorText(t, update.error) ? <ErrorText>{errorText(t, update.error)}</ErrorText> : null}
        </form>
      ) : (
        <div className="flex items-start justify-between gap-4">
          <div className="min-w-0">
            <p className="text-sm">{item.content}</p>
            <Meta item={item} />
          </div>
          {item.status === "approved" ? (
            <div className="flex shrink-0 gap-1">
              <Button variant="ghost" className="h-8 px-2" onClick={() => setEditing(true)}>
                {t("memory.edit")}
              </Button>
              <Button
                variant="ghost"
                className="h-8 px-2"
                onClick={() => setShowHistory((v) => !v)}
                aria-expanded={showHistory}
              >
                {t("memory.history")}
              </Button>
              <Button
                variant="ghost"
                className="h-8 px-2 text-danger"
                disabled={remove.isPending}
                onClick={() => {
                  if (window.confirm(t("memory.deleteConfirm"))) remove.mutate();
                }}
              >
                {t("memory.delete")}
              </Button>
            </div>
          ) : (
            <Button
              variant="ghost"
              className="h-8 shrink-0 px-2 text-danger"
              disabled={remove.isPending}
              onClick={() => {
                if (window.confirm(t("memory.deleteConfirm"))) remove.mutate();
              }}
            >
              {t("memory.delete")}
            </Button>
          )}
        </div>
      )}
      {showHistory && !editing ? (
        <div className="mt-2">
          <History id={item.id} />
        </div>
      ) : null}
    </li>
  );
}

function AddMemory() {
  const { t } = useI18n();
  const refresh = useRefresh();
  const [content, setContent] = useState("");
  const [type, setType] = useState<MemoryType>("preference");
  const [sensitivity, setSensitivity] = useState<Sensitivity>("personal");
  const create = useMutation({
    mutationFn: () => api.createMemory({ content, type, sensitivity }),
    onSuccess: async () => {
      setContent("");
      await refresh();
    },
  });
  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (content.trim()) create.mutate();
  };
  return (
    <Card>
      <h2 className="mb-4 text-sm font-semibold">{t("memory.add")}</h2>
      <form className="space-y-4" onSubmit={onSubmit}>
        <Field label={t("memory.content")} hint={t("memory.contentHint")} htmlFor="memory-content">
          <Input
            id="memory-content"
            value={content}
            maxLength={1000}
            required
            onChange={(e) => setContent(e.target.value)}
          />
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={t("memory.type")} htmlFor="memory-type">
            <Select
              id="memory-type"
              value={type}
              onChange={(e) => setType(e.target.value as MemoryType)}
            >
              {MEMORY_TYPES.map((m) => (
                <option key={m} value={m}>
                  {t(`memory.type.${m}`)}
                </option>
              ))}
            </Select>
          </Field>
          <Field
            label={t("memory.sensitivity")}
            hint={t("memory.sensitivityHint")}
            htmlFor="memory-sensitivity"
          >
            <Select
              id="memory-sensitivity"
              value={sensitivity}
              onChange={(e) => setSensitivity(e.target.value as Sensitivity)}
            >
              {SENSITIVITIES.map((s) => (
                <option key={s} value={s}>
                  {t(`memory.sensitivity.${s}`)}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        {errorText(t, create.error) ? <ErrorText>{errorText(t, create.error)}</ErrorText> : null}
        <Button type="submit" disabled={create.isPending}>
          {t("memory.save")}
        </Button>
      </form>
    </Card>
  );
}

function SettingsCard() {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const { data: settings } = useSuspenseQuery({
    queryKey: ["memory", "settings"],
    queryFn: api.memorySettings,
  });
  const [pattern, setPattern] = useState("");
  const onSaved = (s: unknown) => queryClient.setQueryData(["memory", "settings"], s);
  const save = useMutation({ mutationFn: api.saveMemorySettings, onSuccess: onSaved });
  const refresh = useRefresh();
  const add = useMutation({
    mutationFn: api.addSuppression,
    onSuccess: async () => {
      setPattern("");
      await refresh();
    },
  });
  const remove = useMutation({ mutationFn: api.deleteSuppression, onSuccess: refresh });
  const toggleType = (type: MemoryType, allowed: boolean) => {
    const disabled = allowed
      ? settings.disabled_types.filter((x) => x !== type)
      : [...settings.disabled_types, type];
    save.mutate({ enabled: settings.enabled, disabled_types: disabled });
  };
  return (
    <Card>
      <h2 className="mb-4 text-sm font-semibold">{t("memory.settings")}</h2>
      <div className="space-y-4 text-sm">
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={settings.enabled}
            disabled={save.isPending}
            onChange={(e) =>
              save.mutate({ enabled: e.target.checked, disabled_types: settings.disabled_types })
            }
          />
          {t("memory.enabled")}
        </label>
        <fieldset disabled={!settings.enabled || save.isPending}>
          <legend className="mb-2 text-xs text-muted">{t("memory.typesAllowed")}</legend>
          <div className="flex flex-wrap gap-4">
            {MEMORY_TYPES.map((m) => (
              <label key={m} className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={!settings.disabled_types.includes(m)}
                  onChange={(e) => toggleType(m, e.target.checked)}
                />
                {t(`memory.type.${m}`)}
              </label>
            ))}
          </div>
        </fieldset>
        <p className="text-xs text-muted">
          {settings.embeddings
            ? t("memory.embeddings", { model: settings.embeddings })
            : t("memory.embeddingsOff")}
        </p>
        <div>
          <h3 className="text-sm font-semibold">{t("memory.suppressions")}</h3>
          <p className="mb-2 text-xs text-muted">{t("memory.suppressionsIntro")}</p>
          <form
            className="flex gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (pattern.trim()) add.mutate(pattern);
            }}
          >
            <Input
              aria-label={t("memory.suppressions")}
              placeholder={t("memory.suppressionPlaceholder")}
              value={pattern}
              maxLength={200}
              onChange={(e) => setPattern(e.target.value)}
            />
            <Button type="submit" variant="outline" disabled={add.isPending}>
              {t("memory.suppressionAdd")}
            </Button>
          </form>
          {settings.suppressions.length > 0 ? (
            <ul className="mt-2 flex flex-wrap gap-2">
              {settings.suppressions.map((s) => (
                <li
                  key={s.id}
                  className="flex items-center gap-1 rounded-full border border-border px-2 py-0.5 text-xs"
                >
                  {s.pattern}
                  <button
                    type="button"
                    aria-label={`${t("memory.delete")}: ${s.pattern}`}
                    className="text-muted hover:text-danger"
                    onClick={() => remove.mutate(s.id)}
                  >
                    ×
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      </div>
    </Card>
  );
}

export function MemoryPage() {
  const { t } = useI18n();
  const [query, setQuery] = useState("");
  const [submitted, setSubmitted] = useState("");
  const [type, setType] = useState<MemoryType | "">("");
  const { data: approved } = useSuspenseQuery({
    queryKey: ["memory", "list", "approved"],
    queryFn: () => api.memories({ status: "approved" }),
  });
  const { data: pending } = useSuspenseQuery({
    queryKey: ["memory", "list", "pending"],
    queryFn: () => api.memories({ status: "pending" }),
  });
  const { data: superseded } = useSuspenseQuery({
    queryKey: ["memory", "list", "superseded"],
    queryFn: () => api.memories({ status: "superseded" }),
  });
  const search = useQuery({
    queryKey: ["memory", "search", submitted, type],
    queryFn: () => api.memories({ q: submitted, ...(type ? { type } : {}) }),
    enabled: submitted.trim() !== "",
  });
  const byId = new Map(approved.map((m) => [m.id, m]));
  const searching = submitted.trim() !== "";
  const shown = searching ? (search.data ?? []) : approved.filter((m) => !type || m.type === type);

  return (
    <AppShell>
      <div className="space-y-6">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-2xl font-semibold">{t("memory.title")}</h1>
            <p className="max-w-2xl text-sm text-muted">{t("memory.intro")}</p>
          </div>
          <div className="flex items-center gap-2 text-sm">
            <span className="text-muted">{t("memory.export")}:</span>
            <a className="text-accent underline" href="/api/memory/export?format=json" download>
              JSON
            </a>
            <a className="text-accent underline" href="/api/memory/export?format=md" download>
              Markdown
            </a>
          </div>
        </div>

        {pending.length > 0 ? (
          <Card className="border-accent">
            <h2 className="text-sm font-semibold">{t("memory.pending")}</h2>
            <p className="text-xs text-muted">{t("memory.pendingIntro")}</p>
            <ul className="divide-y divide-border">
              {pending.map((item) => (
                <PendingCard key={item.id} item={item} byId={byId} />
              ))}
            </ul>
          </Card>
        ) : null}

        <div className="grid gap-6 lg:grid-cols-[1fr_22rem]">
          <div className="space-y-6">
            <Card>
              <form
                className="mb-4 flex flex-wrap gap-2"
                role="search"
                onSubmit={(e) => {
                  e.preventDefault();
                  setSubmitted(query);
                }}
              >
                <Input
                  aria-label={t("memory.search")}
                  placeholder={t("memory.searchPlaceholder")}
                  value={query}
                  maxLength={300}
                  className="min-w-0 flex-1"
                  onChange={(e) => {
                    setQuery(e.target.value);
                    if (!e.target.value.trim()) setSubmitted("");
                  }}
                />
                <Select
                  aria-label={t("memory.type")}
                  value={type}
                  className="w-auto"
                  onChange={(e) => setType(e.target.value as MemoryType | "")}
                >
                  <option value="">{t("memory.allTypes")}</option>
                  {MEMORY_TYPES.map((m) => (
                    <option key={m} value={m}>
                      {t(`memory.type.${m}`)}
                    </option>
                  ))}
                </Select>
                <Button type="submit" variant="outline">
                  {t("memory.search")}
                </Button>
              </form>
              <h2 className="text-sm font-semibold">{t("memory.approved")}</h2>
              {shown.length === 0 ? (
                <p className="py-3 text-sm text-muted">
                  {searching ? t("memory.noResults") : t("memory.empty")}
                </p>
              ) : (
                <ul className={cn("divide-y divide-border", search.isFetching && "opacity-60")}>
                  {shown.map((item) => (
                    <MemoryRow key={`${item.id}:${item.version}`} item={item} />
                  ))}
                </ul>
              )}
            </Card>
            {superseded.length > 0 ? (
              <details className="rounded-lg border border-border p-4">
                <summary className="cursor-pointer text-sm font-semibold">
                  {t("memory.superseded")} ({superseded.length})
                </summary>
                <ul className="divide-y divide-border text-muted">
                  {superseded.map((item) => (
                    <MemoryRow key={item.id} item={item} />
                  ))}
                </ul>
              </details>
            ) : null}
          </div>
          <div className="space-y-6">
            <AddMemory />
            <SettingsCard />
          </div>
        </div>
      </div>
    </AppShell>
  );
}
