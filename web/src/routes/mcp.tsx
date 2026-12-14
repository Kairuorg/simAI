import { useMutation, useQueryClient, useSuspenseQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { AppShell } from "@/components/app-shell";
import { Button } from "@/components/ui/button";
import { Card, ErrorText, Field, Input, Select } from "@/components/ui/field";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import {
  api,
  ApiError,
  type McpCategory,
  type McpServer,
  type McpTool,
  type McpToolStatus,
} from "@/lib/api";
import { cn } from "@/lib/cn";

const ERRORS: Record<string, MessageKey> = {
  invalid_url: "mcp.error.invalid_url",
  scheme_not_allowed: "mcp.error.scheme_not_allowed",
  blocked_address: "mcp.error.blocked_address",
  dns_failed: "mcp.error.dns_failed",
  timeout: "mcp.error.timeout",
  connect_failed: "mcp.error.connect_failed",
  too_large: "mcp.error.too_large",
  redirect_refused: "mcp.error.redirect_refused",
  unauthorized: "mcp.error.unauthorized",
  unsupported_version: "mcp.error.unsupported_version",
  bad_response: "mcp.error.bad_response",
  server_error: "mcp.error.server_error",
  too_many_servers: "mcp.error.too_many_servers",
  vault_unavailable: "mcp.error.vault_unavailable",
  invalid_category: "mcp.error.invalid_category",
  unsupported: "mcp.error.unsupported",
  removed: "mcp.error.removed",
};

const STATUS: Record<McpToolStatus, MessageKey> = {
  pending: "mcp.status.pending",
  enabled: "mcp.status.enabled",
  disabled: "mcp.status.disabled",
  changed: "mcp.status.changed",
  unsupported: "mcp.status.unsupported",
  removed: "mcp.status.removed",
};

// Strictest first: the default for a new tool asks every time.
const CATEGORIES: McpCategory[] = [
  "external_comm",
  "destructive",
  "reversible_write",
  "sensitive_read",
  "read_only",
];
const CATEGORY: Record<McpCategory, MessageKey> = {
  read_only: "mcp.cat.read_only",
  sensitive_read: "mcp.cat.sensitive_read",
  reversible_write: "mcp.cat.reversible_write",
  external_comm: "mcp.cat.external_comm",
  destructive: "mcp.cat.destructive",
};

const codeOf = (error: unknown) => (error instanceof ApiError ? error.code : null);

function useErrorText() {
  const { t } = useI18n();
  return (code: string | null): string => {
    const key = code ? ERRORS[code] : undefined;
    return key ? t(key) : t("common.unexpectedError");
  };
}

function ToolRow({ tool }: { tool: McpTool }) {
  const { t } = useI18n();
  const errorText = useErrorText();
  const queryClient = useQueryClient();
  const [category, setCategory] = useState<McpCategory>(tool.category ?? "external_comm");
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["mcp"] });
  const enable = useMutation({
    mutationFn: () => api.enableMcpTool(tool.id, category),
    onSuccess: refresh,
  });
  const disable = useMutation({
    mutationFn: () => api.disableMcpTool(tool.id),
    onSettled: refresh,
  });
  const canEnable = tool.status !== "unsupported" && tool.status !== "removed";
  const selectId = `mcp-cat-${tool.id}`;
  return (
    <li className="space-y-2 py-3" aria-label={tool.name}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="font-mono text-sm font-medium">{tool.name}</p>
        <span
          data-testid="mcp-tool-status"
          className={cn(
            "rounded-full border px-2 py-0.5 text-xs",
            tool.status === "enabled" ? "border-accent text-accent" : "border-border text-muted",
            tool.status === "changed" ? "border-danger text-danger" : null,
          )}
        >
          {t(STATUS[tool.status])}
        </span>
      </div>
      {tool.title ? <p className="text-sm">{tool.title}</p> : null}
      {/* Remote text: rendered as plain text, never as HTML or links. */}
      {tool.description ? (
        <p className="whitespace-pre-wrap break-words text-sm text-muted">{tool.description}</p>
      ) : null}
      {tool.status === "changed" ? (
        <p className="text-xs text-danger">{t("mcp.changedHint")}</p>
      ) : null}
      {tool.unsupported_reason ? (
        <p className="text-xs text-muted">
          {t("mcp.unsupportedHint", { reason: tool.unsupported_reason })}
        </p>
      ) : null}
      <details className="text-xs">
        <summary className="cursor-pointer text-muted">{t("mcp.params")}</summary>
        <pre className="mt-1 max-h-64 overflow-auto rounded-md border border-border p-2">
          {JSON.stringify(tool.input_schema, null, 2)}
        </pre>
      </details>
      {tool.status === "enabled" ? (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs text-muted">
            {tool.category ? t(CATEGORY[tool.category]) : null}
          </span>
          <Button
            variant="ghost"
            className="h-8 px-3"
            onClick={() => disable.mutate()}
            disabled={disable.isPending}
          >
            {t("mcp.disable")}
          </Button>
        </div>
      ) : canEnable ? (
        <div className="flex flex-wrap items-center gap-2">
          <label htmlFor={selectId} className="sr-only">
            {t("mcp.category")}
          </label>
          <Select
            id={selectId}
            className="h-8 w-auto"
            value={category}
            onChange={(e) => setCategory(e.target.value as McpCategory)}
          >
            {CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {t(CATEGORY[c])}
              </option>
            ))}
          </Select>
          <Button
            variant="outline"
            className="h-8 px-3"
            onClick={() => enable.mutate()}
            disabled={enable.isPending}
          >
            {tool.status === "changed" ? t("mcp.reapprove") : t("mcp.enable")}
          </Button>
        </div>
      ) : null}
      {enable.error ? <ErrorText>{errorText(codeOf(enable.error))}</ErrorText> : null}
    </li>
  );
}

function ServerCard({ server }: { server: McpServer }) {
  const { t, locale } = useI18n();
  const errorText = useErrorText();
  const queryClient = useQueryClient();
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["mcp"] });
  const refresh = useMutation({
    mutationFn: () => api.refreshMcpServer(server.id),
    onSettled: invalidate,
  });
  const remove = useMutation({
    mutationFn: () => api.removeMcpServer(server.id),
    onSettled: invalidate,
  });
  const checked = server.last_checked_at
    ? t("mcp.lastChecked", {
        when: new Intl.DateTimeFormat(locale, { dateStyle: "short", timeStyle: "short" }).format(
          new Date(server.last_checked_at),
        ),
      })
    : null;
  const meta = [
    server.protocol_version ? t("mcp.version", { version: server.protocol_version }) : null,
    server.auth === "bearer" ? t("mcp.withToken") : null,
    checked,
  ].filter(Boolean);
  return (
    <Card>
      <section aria-label={server.name} className="space-y-3">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            <h2 className="font-semibold">{server.name}</h2>
            <p className="break-all text-xs text-muted">{server.url}</p>
            <p className="text-xs text-muted">{meta.join(" · ")}</p>
            {server.status === "error" ? (
              <p className="text-xs text-danger">{errorText(server.last_error)}</p>
            ) : null}
          </div>
          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              className="h-8 px-3"
              onClick={() => refresh.mutate()}
              disabled={refresh.isPending}
            >
              {t("mcp.refresh")}
            </Button>
            <Button variant="ghost" className="h-8 px-3" onClick={() => remove.mutate()}>
              {t("mcp.remove")}
            </Button>
          </div>
        </div>
        <p className="text-xs text-muted">{t("mcp.categoryHint")}</p>
        {server.tools.length === 0 ? (
          <p className="text-sm text-muted">{t("mcp.noTools")}</p>
        ) : (
          <ul className="divide-y divide-border" aria-label={t("mcp.tools", { name: server.name })}>
            {server.tools.map((tool) => (
              <ToolRow key={`${tool.id}:${tool.status}`} tool={tool} />
            ))}
          </ul>
        )}
      </section>
    </Card>
  );
}

function AddServer() {
  const { t } = useI18n();
  const errorText = useErrorText();
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [token, setToken] = useState("");
  const add = useMutation({
    mutationFn: () =>
      api.addMcpServer({
        name: name.trim(),
        url: url.trim(),
        ...(token.trim() ? { token: token.trim() } : {}),
      }),
    onSuccess: async () => {
      setName("");
      setUrl("");
      setToken("");
      await queryClient.invalidateQueries({ queryKey: ["mcp"] });
    },
  });
  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    add.mutate();
  };
  return (
    <Card>
      <h2 className="mb-4 font-semibold">{t("mcp.add")}</h2>
      <form className="space-y-4" onSubmit={onSubmit}>
        <Field label={t("mcp.name")} htmlFor="mcp-name">
          <Input
            id="mcp-name"
            value={name}
            maxLength={100}
            required
            onChange={(e) => setName(e.target.value)}
          />
        </Field>
        <Field label={t("mcp.url")} hint={t("mcp.urlHint")} htmlFor="mcp-url">
          <Input
            id="mcp-url"
            type="url"
            inputMode="url"
            value={url}
            maxLength={2048}
            required
            placeholder="https://"
            onChange={(e) => setUrl(e.target.value)}
          />
        </Field>
        <Field label={t("mcp.token")} hint={t("mcp.tokenHint")} htmlFor="mcp-token">
          <Input
            id="mcp-token"
            type="password"
            autoComplete="off"
            value={token}
            maxLength={4096}
            onChange={(e) => setToken(e.target.value)}
          />
        </Field>
        {add.error ? <ErrorText>{errorText(codeOf(add.error))}</ErrorText> : null}
        <Button type="submit" disabled={add.isPending}>
          {add.isPending ? t("mcp.adding") : t("mcp.submit")}
        </Button>
      </form>
    </Card>
  );
}

export function McpPage() {
  const { t } = useI18n();
  const { data } = useSuspenseQuery({ queryKey: ["mcp"], queryFn: api.mcpServers });
  return (
    <AppShell>
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-semibold">{t("mcp.title")}</h1>
          <p className="text-sm text-muted">{t("mcp.intro")}</p>
        </div>
        {data.servers.length === 0 ? (
          <Card>
            <p className="text-sm text-muted">{t("mcp.empty")}</p>
          </Card>
        ) : (
          data.servers.map((s) => <ServerCard key={s.id} server={s} />)
        )}
        <AddServer />
      </div>
    </AppShell>
  );
}
