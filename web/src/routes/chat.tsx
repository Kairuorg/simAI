import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { AppShell } from "@/components/app-shell";
import { Button } from "@/components/ui/button";
import { ErrorText } from "@/components/ui/field";
import { TERMINAL, type RunView } from "@/features/chat/run-stream";
import { useRunStream } from "@/features/chat/use-run-stream";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import { api, ApiError, type Approval, type ChatMessage, type RunError } from "@/lib/api";
import { cn } from "@/lib/cn";
import { getPasskey, PasskeyCancelled } from "@/lib/webauthn";

const RUN_ERRORS: Record<string, MessageKey> = {
  budget_exceeded: "chat.error.budget_exceeded",
  no_model_available: "chat.error.no_model_available",
  provider_unavailable: "chat.error.provider_unavailable",
  provider_timeout: "chat.error.provider_unavailable",
  provider_rate_limited: "chat.error.provider_rate_limited",
  provider_auth: "chat.error.provider_auth",
  loop_detected: "chat.error.loop_detected",
  interrupted: "chat.error.interrupted",
};

const STATUS_BADGE: Partial<Record<ChatMessage["status"], MessageKey>> = {
  refusal: "chat.status.refusal",
  truncated: "chat.status.truncated",
  failed: "chat.status.failed",
  cancelled: "chat.status.cancelled",
};

type T = (key: MessageKey, vars?: Record<string, string>) => string;

function runErrorText(t: T, error: RunError): string {
  const key = RUN_ERRORS[error.kind];
  return key ? t(key) : t("chat.error.generic", { message: error.message });
}

function Bubble({
  role,
  children,
  badge,
}: {
  role: "user" | "assistant";
  children: string;
  badge?: string | undefined;
}) {
  return (
    <div className={cn("flex", role === "user" ? "justify-end" : "justify-start")}>
      <div
        className={cn(
          "max-w-[85%] rounded-xl px-4 py-2 text-sm",
          role === "user" ? "bg-accent text-accent-contrast" : "border border-border bg-surface",
        )}
      >
        {/* Model output is rendered as plain text: no markdown, no HTML. */}
        <p className="whitespace-pre-wrap break-words">{children}</p>
        {badge ? <p className="mt-1 text-xs text-muted">{badge}</p> : null}
      </div>
    </div>
  );
}

const isPasskeyError = (e: unknown) =>
  e instanceof PasskeyCancelled || (e instanceof ApiError && e.code.startsWith("passkey"));

export function ApprovalCard({
  approval,
  onDecided,
}: {
  approval: Approval;
  onDecided: () => void;
}) {
  const { t, locale } = useI18n();
  const decide = useMutation({
    mutationFn: async (verdict: "approve" | "reject") => {
      try {
        return await api.decideApproval(approval.id, verdict);
      } catch (e) {
        // "Passkey for risky approvals" is on: prove it is the owner, bound to this action.
        if (!(e instanceof ApiError && e.code === "passkey_required")) throw e;
        const challenge = await api.approvalPasskeyOptions(approval.id);
        const credential = await getPasskey(challenge.options);
        return api.approveWithPasskey(approval.id, {
          challenge_token: challenge.challenge_token,
          credential,
        });
      }
    },
    // Also after an error (e.g. expired: the server resumed the run), except a failed or
    // cancelled passkey, where the approval is still pending.
    onSettled: (_data, error) => {
      if (!isPasskeyError(error)) onDecided();
    },
  });
  const passkeyFailed = isPasskeyError(decide.error);
  const expires = new Intl.DateTimeFormat(locale, { timeStyle: "short" }).format(
    new Date(approval.expires_at),
  );
  const expired = decide.error instanceof ApiError && decide.error.code === "approval_expired";
  return (
    <div
      role="group"
      aria-label={t("chat.approval.title")}
      className="rounded-xl border-2 border-accent bg-surface p-4 text-sm"
    >
      <p className="font-semibold">{t("chat.approval.title")}</p>
      <p className="mt-1">
        {t("chat.approval.body", { tool: approval.tool_name, category: approval.category })}
      </p>
      <p className="text-xs text-muted">{approval.reason}</p>
      {approval.display.preview ? (
        <pre className="mt-2 overflow-x-auto rounded-md bg-bg p-2 text-xs">
          {JSON.stringify(approval.display.preview, null, 2)}
        </pre>
      ) : null}
      <details className="mt-2 text-xs">
        <summary className="cursor-pointer text-muted">{t("chat.approval.params")}</summary>
        <pre className="mt-1 overflow-x-auto rounded-md bg-bg p-2">
          {JSON.stringify(approval.display.params ?? {}, null, 2)}
        </pre>
      </details>
      <p className="mt-2 text-xs text-muted">{t("chat.approval.expires", { time: expires })}</p>
      {expired ? <ErrorText>{t("chat.approval.expired")}</ErrorText> : null}
      {passkeyFailed ? <ErrorText>{t("chat.approval.passkey")}</ErrorText> : null}
      <div className="mt-3 flex gap-2">
        <Button onClick={() => decide.mutate("approve")} disabled={decide.isPending}>
          {t("chat.approval.approve")}
        </Button>
        <Button
          variant="outline"
          onClick={() => decide.mutate("reject")}
          disabled={decide.isPending}
        >
          {t("chat.approval.reject")}
        </Button>
      </div>
    </div>
  );
}

/** Notes about the latest run that stay after it finishes: memories used and proposed. */
function RunNotes({ view }: { view: RunView }) {
  const { t } = useI18n();
  const proposed = view.tools.some((x) => x.name === "memory_propose" && x.status === "succeeded");
  if (view.context.length === 0 && !proposed) return null;
  return (
    <div className="space-y-1">
      {view.context.length > 0 ? (
        <p className="text-xs text-muted">
          <Link
            to="/memory"
            className="rounded-full border border-border px-2 py-0.5 hover:text-text"
            title={view.context.map((c) => c.preview).join("\n")}
          >
            {t("chat.context.used", { n: String(view.context.length) })}
          </Link>
        </p>
      ) : null}
      {proposed ? (
        <p className="text-xs text-muted">
          {t("chat.memory.proposed")}{" "}
          <Link to="/memory" className="text-accent underline">
            {t("chat.memory.review")}
          </Link>
        </p>
      ) : null}
    </div>
  );
}

function LiveRun({ view, onResume }: { view: RunView; onResume: () => void }) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const waiting = view.status === "awaiting_approval";
  const run = useQuery({
    queryKey: ["run", view.runId, view.status],
    queryFn: () => api.run(view.runId),
    enabled: waiting,
  });
  const pending = (run.data?.approvals ?? []).filter((a) => a.status === "pending");
  const active = !TERMINAL.has(view.status);
  return (
    <div className="space-y-2" aria-live="polite">
      {view.tools.length > 0 ? (
        <ul className="flex flex-wrap gap-2">
          {view.tools.map((tool) => (
            <li
              key={tool.toolCallId}
              className={cn(
                "rounded-full border px-2 py-0.5 text-xs",
                tool.isError ? "border-danger text-danger" : "border-border text-muted",
              )}
            >
              {tool.name} · {t(`chat.tool.${tool.status}` as MessageKey)}
            </li>
          ))}
        </ul>
      ) : null}
      {view.text ? <Bubble role="assistant">{view.text}</Bubble> : null}
      {active && !waiting ? <p className="text-xs text-muted">{t("chat.thinking")}</p> : null}
      {pending.map((a) => (
        <ApprovalCard
          key={a.id}
          approval={a}
          onDecided={() => {
            void queryClient.invalidateQueries({ queryKey: ["run", view.runId] });
            onResume();
          }}
        />
      ))}
      {view.error ? <ErrorText>{runErrorText(t, view.error)}</ErrorText> : null}
    </div>
  );
}

function Composer({
  disabled,
  onSend,
}: {
  disabled: boolean;
  onSend: (text: string) => Promise<boolean>;
}) {
  const { t } = useI18n();
  const [text, setText] = useState("");
  const submit = async (e?: FormEvent) => {
    e?.preventDefault();
    const value = text.trim();
    if (!value || disabled) return;
    if (await onSend(value)) setText("");
  };
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void submit();
    }
  };
  return (
    <form onSubmit={submit} className="flex items-end gap-2">
      <label htmlFor="composer" className="sr-only">
        {t("chat.placeholder")}
      </label>
      <textarea
        id="composer"
        rows={2}
        maxLength={8000}
        className="min-h-12 flex-1 resize-y rounded-md border border-border bg-surface px-3 py-2 text-sm"
        placeholder={t("chat.placeholder")}
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={onKeyDown}
      />
      <Button type="submit" disabled={disabled || !text.trim()}>
        {t("chat.send")}
      </Button>
    </form>
  );
}

function Conversation({ conversationId }: { conversationId: string }) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const detail = useQuery({
    queryKey: ["conversation", conversationId],
    queryFn: () => api.conversation(conversationId),
  });
  const [posted, setPosted] = useState<{ conversationId: string; runId: string } | null>(null);
  const runId =
    posted?.conversationId === conversationId
      ? posted.runId
      : (detail.data?.active_run?.id ?? null);
  const { view, resume, lost } = useRunStream(runId);
  const [sendError, setSendError] = useState<MessageKey | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  const status = view?.status;
  useEffect(() => {
    if (status && TERMINAL.has(status)) {
      void queryClient.invalidateQueries({ queryKey: ["conversation", conversationId] });
      void queryClient.invalidateQueries({ queryKey: ["conversations"] });
      void queryClient.invalidateQueries({ queryKey: ["usage"] });
    }
  }, [status, conversationId, queryClient]);

  const messages = detail.data?.messages ?? [];
  const settled =
    view !== null &&
    TERMINAL.has(view.status) &&
    messages.some((m) => m.run_id === view.runId && m.role === "assistant");
  const showLive = view !== null && !settled;
  const busy = view !== null && !TERMINAL.has(view.status);

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [messages.length, view?.text.length, view?.status]);

  const cancel = useMutation({ mutationFn: () => api.cancelRun(runId ?? "") });

  const send = async (content: string): Promise<boolean> => {
    setSendError(null);
    try {
      const out = await api.postMessage(conversationId, content);
      queryClient.setQueryData(["conversation", conversationId], (old: typeof detail.data) =>
        old ? { ...old, messages: [...old.messages, out.message], active_run: out.run } : old,
      );
      setPosted({ conversationId, runId: out.run.id });
      return true;
    } catch (e) {
      if (e instanceof ApiError && e.code === "no_model_configured")
        setSendError("chat.error.no_model_configured");
      else if (e instanceof ApiError && e.code === "conversation_busy")
        setSendError("chat.error.busy");
      else setSendError("common.unexpectedError");
      return false;
    }
  };

  if (detail.isError) return <ErrorText>{t("chat.notFound")}</ErrorText>;
  return (
    <div className="flex h-full min-h-[60vh] flex-col gap-4">
      <div className="flex-1 space-y-3 overflow-y-auto">
        {messages.length === 0 && !showLive ? (
          <p className="text-sm text-muted">{t("chat.empty")}</p>
        ) : null}
        {messages.map((m) => (
          <Bubble
            key={m.id}
            role={m.role}
            badge={STATUS_BADGE[m.status] ? t(STATUS_BADGE[m.status] as MessageKey) : undefined}
          >
            {m.content || (m.status === "ok" ? "" : "—")}
          </Bubble>
        ))}
        {showLive ? <LiveRun view={view} onResume={resume} /> : null}
        {view ? <RunNotes view={view} /> : null}
        {lost && busy ? <ErrorText>{t("chat.streamLost")}</ErrorText> : null}
        <div ref={bottom} />
      </div>
      {sendError ? (
        <ErrorText>
          {t(sendError)}{" "}
          {sendError === "chat.error.no_model_configured" ? (
            <Link to="/assistant" className="underline">
              {t("today.openAssistant")}
            </Link>
          ) : null}
        </ErrorText>
      ) : null}
      <div className="space-y-2">
        {busy ? (
          <Button variant="ghost" onClick={() => cancel.mutate()} disabled={cancel.isPending}>
            {t("chat.cancel")}
          </Button>
        ) : null}
        <Composer disabled={busy} onSend={send} />
      </div>
    </div>
  );
}

export function ChatPage({ conversationId }: { conversationId: string | undefined }) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const list = useQuery({ queryKey: ["conversations"], queryFn: api.conversations });
  const create = useMutation({
    mutationFn: api.createConversation,
    onSuccess: async (c) => {
      await queryClient.invalidateQueries({ queryKey: ["conversations"] });
      await navigate({ to: "/chat", search: { c: c.id } });
    },
  });
  const remove = useMutation({
    mutationFn: api.deleteConversation,
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["conversations"] });
      await navigate({ to: "/chat", search: {} });
    },
  });

  return (
    <AppShell wide>
      <div className="grid gap-6 md:grid-cols-[16rem_1fr]">
        <aside className="space-y-3">
          <Button className="w-full" onClick={() => create.mutate()} disabled={create.isPending}>
            {t("chat.new")}
          </Button>
          <nav aria-label={t("chat.conversations")}>
            <ul className="space-y-1">
              {(list.data ?? []).map((c) => (
                <li key={c.id}>
                  <Link
                    to="/chat"
                    search={{ c: c.id }}
                    className={cn(
                      "block truncate rounded-md px-3 py-2 text-sm hover:bg-border/40",
                      c.id === conversationId && "bg-border/40 font-medium",
                    )}
                  >
                    {c.title || t("chat.untitled")}
                  </Link>
                </li>
              ))}
            </ul>
          </nav>
        </aside>
        <section aria-label={t("nav.chat")}>
          {conversationId ? (
            <>
              <div className="mb-3 flex justify-end">
                <Button
                  variant="ghost"
                  onClick={() => {
                    if (window.confirm(t("chat.deleteConfirm"))) remove.mutate(conversationId);
                  }}
                >
                  {t("chat.delete")}
                </Button>
              </div>
              {remove.error instanceof ApiError && remove.error.code === "conversation_busy" ? (
                <ErrorText>{t("chat.error.busy")}</ErrorText>
              ) : null}
              <Conversation key={conversationId} conversationId={conversationId} />
            </>
          ) : (
            <div className="space-y-2 text-sm text-muted">
              <h1 className="text-2xl font-semibold text-text">{t("chat.title")}</h1>
              <p>{t("chat.pick")}</p>
            </div>
          )}
        </section>
      </div>
    </AppShell>
  );
}
