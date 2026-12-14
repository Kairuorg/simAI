import { useMutation, useQueryClient, useSuspenseQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { AppShell } from "@/components/app-shell";
import { Button } from "@/components/ui/button";
import { Card, ErrorText, Field, Input } from "@/components/ui/field";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import { api, type Goal, type GoalStatus } from "@/lib/api";

const STATUS: Record<GoalStatus, MessageKey> = {
  active: "goals.status.active",
  done: "goals.status.done",
  archived: "goals.status.archived",
};

function GoalRow({ goal }: { goal: Goal }) {
  const { t, locale } = useI18n();
  const queryClient = useQueryClient();
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["goals"] });
  const update = useMutation({
    mutationFn: (input: Parameters<typeof api.updateGoal>[1]) => api.updateGoal(goal.id, input),
    onSettled: refresh,
  });
  const remove = useMutation({
    mutationFn: () => api.deleteGoal(goal.id),
    onSettled: async () => {
      await refresh();
      await queryClient.invalidateQueries({ queryKey: ["automations"] });
    },
  });
  const due = goal.due_at
    ? new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(
        new Date(goal.due_at),
      )
    : null;
  const overdue = goal.status === "active" && goal.due_at && new Date(goal.due_at) < new Date();
  return (
    <li className="space-y-2 py-4" aria-label={goal.title}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p
            className={
              goal.status === "done" ? "font-medium text-muted line-through" : "font-medium"
            }
          >
            {goal.title}
          </p>
          {goal.description ? <p className="text-sm text-muted">{goal.description}</p> : null}
          <p className="text-xs text-muted">
            {due ? t(overdue ? "goals.overdue" : "goals.due", { time: due }) : t("goals.noDue")}
            {" · "}
            {t(STATUS[goal.status])}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {goal.status === "active" ? (
            <Button
              variant="outline"
              className="h-8 px-3"
              onClick={() => update.mutate({ status: "done" })}
            >
              {t("goals.complete")}
            </Button>
          ) : (
            <Button
              variant="outline"
              className="h-8 px-3"
              onClick={() => update.mutate({ status: "active" })}
            >
              {t("goals.reopen")}
            </Button>
          )}
          <Button variant="ghost" className="h-8 px-3" onClick={() => remove.mutate()}>
            {t("goals.delete")}
          </Button>
        </div>
      </div>
      {goal.status === "active" ? (
        <label className="flex items-center gap-3 text-xs text-muted">
          {t("goals.progress", { value: String(goal.progress) })}
          <input
            type="range"
            min={0}
            max={100}
            step={5}
            defaultValue={goal.progress}
            aria-label={t("goals.progressLabel")}
            onMouseUp={(e) => update.mutate({ progress: Number(e.currentTarget.value) })}
            onKeyUp={(e) => update.mutate({ progress: Number(e.currentTarget.value) })}
            className="w-48 accent-[var(--color-accent)]"
          />
        </label>
      ) : null}
    </li>
  );
}

function NewGoal() {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [due, setDue] = useState("");
  const [remind, setRemind] = useState(true);
  const create = useMutation({
    mutationFn: api.createGoal,
    onSuccess: async () => {
      setTitle("");
      setDescription("");
      setDue("");
      await queryClient.invalidateQueries({ queryKey: ["goals"] });
      await queryClient.invalidateQueries({ queryKey: ["automations"] });
    },
  });
  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate({
      title,
      description,
      // datetime-local is local wall-clock time; the browser converts it to UTC.
      due_at: due ? new Date(due).toISOString() : null,
      remind,
    });
  };
  return (
    <Card>
      <h2 className="mb-4 font-semibold">{t("goals.new")}</h2>
      <form className="space-y-4" onSubmit={onSubmit}>
        <Field label={t("goals.titleField")} htmlFor="goal-title">
          <Input
            id="goal-title"
            value={title}
            maxLength={200}
            required
            onChange={(e) => setTitle(e.target.value)}
          />
        </Field>
        <Field label={t("goals.description")} htmlFor="goal-desc">
          <Input
            id="goal-desc"
            value={description}
            maxLength={4000}
            onChange={(e) => setDescription(e.target.value)}
          />
        </Field>
        <Field label={t("goals.dueField")} hint={t("goals.dueHint")} htmlFor="goal-due">
          <Input
            id="goal-due"
            type="datetime-local"
            value={due}
            onChange={(e) => setDue(e.target.value)}
          />
        </Field>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={remind} onChange={(e) => setRemind(e.target.checked)} />
          {t("goals.remind")}
        </label>
        {create.error ? <ErrorText>{t("common.unexpectedError")}</ErrorText> : null}
        <Button type="submit" disabled={create.isPending}>
          {t("goals.create")}
        </Button>
      </form>
    </Card>
  );
}

export function GoalsPage() {
  const { t } = useI18n();
  const { data } = useSuspenseQuery({ queryKey: ["goals"], queryFn: api.goals });
  const visible = data.filter((g) => g.status !== "archived");
  return (
    <AppShell>
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-semibold">{t("goals.title")}</h1>
          <p className="text-sm text-muted">{t("goals.intro")}</p>
        </div>
        <Card>
          {visible.length === 0 ? (
            <p className="text-sm text-muted">{t("goals.empty")}</p>
          ) : (
            <ul className="divide-y divide-border">
              {visible.map((g) => (
                <GoalRow key={g.id} goal={g} />
              ))}
            </ul>
          )}
        </Card>
        <NewGoal />
      </div>
    </AppShell>
  );
}
