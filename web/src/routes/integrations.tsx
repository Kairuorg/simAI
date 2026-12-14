import { useMutation, useQueryClient, useSuspenseQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { AppShell } from "@/components/app-shell";
import { Button } from "@/components/ui/button";
import { Card, ErrorText } from "@/components/ui/field";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import {
  api,
  ApiError,
  isSafeConsentUrl,
  type Capability,
  type IntegrationProvider,
} from "@/lib/api";

export interface IntegrationsSearch {
  connected?: "google";
  error?: string;
}

const ERRORS: Record<string, MessageKey> = {
  state_invalid: "integrations.error.state_invalid",
  denied: "integrations.error.denied",
  provider_error: "integrations.error.provider_error",
  exchange_failed: "integrations.error.exchange_failed",
  scope_missing: "integrations.error.scope_missing",
  no_refresh_token: "integrations.error.no_refresh_token",
  session: "integrations.error.session",
  not_configured: "integrations.error.not_configured",
};

const CAPABILITY_LABEL: Record<Capability, MessageKey> = {
  calendar: "integrations.capability.calendar",
  gmail: "integrations.capability.gmail",
};
const CAPABILITY_HINT: Record<Capability, MessageKey> = {
  calendar: "integrations.capability.calendarHint",
  gmail: "integrations.capability.gmailHint",
};
const ALL: Capability[] = ["calendar", "gmail"];

function CapabilityChoice({
  value,
  onChange,
}: {
  value: Capability[];
  onChange: (next: Capability[]) => void;
}) {
  const { t } = useI18n();
  return (
    <fieldset className="space-y-2" aria-label={t("integrations.capabilities")}>
      {ALL.map((c) => (
        <label key={c} className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            className="mt-1"
            checked={value.includes(c)}
            onChange={(e) =>
              onChange(e.target.checked ? [...value, c] : value.filter((x) => x !== c))
            }
          />
          <span>
            <span className="font-medium">{t(CAPABILITY_LABEL[c])}</span>
            <span className="block text-xs text-muted">{t(CAPABILITY_HINT[c])}</span>
          </span>
        </label>
      ))}
    </fieldset>
  );
}

function GoogleCard({ provider }: { provider: IntegrationProvider }) {
  const { t, locale } = useI18n();
  const queryClient = useQueryClient();
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["integrations"] });
  const [chosen, setChosen] = useState<Capability[]>(["calendar"]);
  const connect = useMutation({
    mutationFn: (capabilities: Capability[]) => api.connectIntegration("google", capabilities),
    onSuccess: ({ url }) => {
      if (!isSafeConsentUrl(url)) throw new Error("unexpected consent URL");
      window.location.assign(url);
    },
  });
  const check = useMutation({
    mutationFn: (id: string) => api.checkIntegration(id),
    onSettled: refresh,
  });
  const disconnect = useMutation({
    mutationFn: (id: string) => api.disconnectIntegration(id),
    onSettled: refresh,
  });
  const connection = provider.connection;
  const granted = connection?.capabilities ?? [];
  const missing = ALL.filter((c) => !granted.includes(c));
  const fmt = new Intl.DateTimeFormat(locale, { dateStyle: "short", timeStyle: "short" });
  const checkError =
    check.error instanceof ApiError && check.error.status === 409
      ? t("integrations.checkExpired")
      : check.error
        ? t("integrations.checkFailed")
        : null;

  return (
    <Card>
      <div className="space-y-3" aria-label={t("integrations.google")} role="group">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <h2 className="font-semibold">{t("integrations.google")}</h2>
            <p className="text-sm text-muted">{t("integrations.googleHint")}</p>
          </div>
          {connection ? (
            <span
              className={
                connection.status === "active" ? "text-sm text-accent" : "text-sm text-danger"
              }
              data-testid="integration-status"
            >
              {t(
                connection.status === "active"
                  ? "integrations.status.active"
                  : "integrations.status.needs_reauth",
              )}
            </span>
          ) : null}
        </div>

        {!provider.configured ? (
          <p className="text-sm">{t("integrations.notConfigured")}</p>
        ) : connection ? (
          <>
            <p className="text-sm">
              {t("integrations.account", { account: connection.account_label })}
              {connection.last_health_at
                ? ` · ${t("integrations.lastCheck", { time: fmt.format(new Date(connection.last_health_at)) })}`
                : ""}
            </p>
            <ul className="space-y-1 text-sm" aria-label={t("integrations.capabilities")}>
              {granted.map((c) => (
                <li key={c}>✓ {t(CAPABILITY_LABEL[c])}</li>
              ))}
            </ul>
            {connection.status === "needs_reauth" ? (
              <p className="text-sm text-danger">{t("integrations.reauthHint")}</p>
            ) : null}
            <div className="flex flex-wrap gap-2">
              {connection.status === "active"
                ? missing.map((c) => (
                    <Button
                      key={c}
                      variant="outline"
                      onClick={() => connect.mutate([...granted, c])}
                      disabled={connect.isPending}
                    >
                      {t("integrations.addCapability", { name: t(CAPABILITY_LABEL[c]) })}
                    </Button>
                  ))
                : null}
              {connection.status === "needs_reauth" ? (
                <Button
                  onClick={() => connect.mutate(granted.length ? granted : ["calendar"])}
                  disabled={connect.isPending}
                >
                  {t("integrations.reconnect")}
                </Button>
              ) : (
                <Button
                  variant="outline"
                  onClick={() => check.mutate(connection.id)}
                  disabled={check.isPending}
                >
                  {t("integrations.check")}
                </Button>
              )}
              <Button
                variant="ghost"
                onClick={() => disconnect.mutate(connection.id)}
                disabled={disconnect.isPending}
              >
                {t("integrations.disconnect")}
              </Button>
            </div>
            {check.isSuccess ? (
              <p role="status" className="text-xs text-accent">
                {t("integrations.checkOk")}
              </p>
            ) : null}
            {checkError ? <ErrorText>{checkError}</ErrorText> : null}
            {granted.includes("gmail") ? (
              <p className="text-xs text-muted">{t("integrations.removeHint")}</p>
            ) : null}
          </>
        ) : (
          <>
            <p className="text-sm">{t("integrations.privacy")}</p>
            <CapabilityChoice value={chosen} onChange={setChosen} />
            <Button
              onClick={() => connect.mutate(chosen)}
              disabled={connect.isPending || chosen.length === 0}
            >
              {t("integrations.connect")}
            </Button>
          </>
        )}
        {connect.error ? <ErrorText>{t("common.unexpectedError")}</ErrorText> : null}
      </div>
    </Card>
  );
}

export function IntegrationsPage({ connected, error }: IntegrationsSearch) {
  const { t } = useI18n();
  const { data } = useSuspenseQuery({ queryKey: ["integrations"], queryFn: api.integrations });
  return (
    <AppShell>
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-semibold">{t("integrations.title")}</h1>
          <p className="text-sm text-muted">{t("integrations.intro")}</p>
        </div>
        {connected ? (
          <p role="status" className="text-sm text-accent">
            {t("integrations.connected")}
          </p>
        ) : null}
        {error ? (
          <ErrorText>{t(ERRORS[error] ?? "integrations.error.provider_error")}</ErrorText>
        ) : null}
        {data.providers.map((p) => (
          <GoogleCard key={p.provider} provider={p} />
        ))}
        <Card>
          <h2 className="font-semibold">{t("mcp.linkCard")}</h2>
          <p className="mb-3 text-sm text-muted">{t("mcp.linkHint")}</p>
          <Link to="/mcp" className="text-sm text-accent hover:underline">
            {t("mcp.linkOpen")}
          </Link>
        </Card>
      </div>
    </AppShell>
  );
}
