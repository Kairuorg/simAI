import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent, type ReactNode } from "react";
import { AppShell } from "@/components/app-shell";
import { Button } from "@/components/ui/button";
import { Card, ErrorText, Field, Input } from "@/components/ui/field";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import { api, ApiError, type SecurityStatus } from "@/lib/api";
import { createPasskey, getPasskey, PasskeyCancelled, passkeysSupported } from "@/lib/webauthn";

const KNOWN_ERRORS = [
  "invalid_code",
  "invalid_input",
  "passkey_failed",
  "rate_limited",
  "mfa_unavailable",
];

function errorText(err: unknown): MessageKey {
  if (err instanceof PasskeyCancelled) return "security.error.cancelled";
  if (err instanceof ApiError && KNOWN_ERRORS.includes(err.code)) {
    return `security.error.${err.code}` as MessageKey;
  }
  return "common.unexpectedError";
}

const needsReauth = (err: unknown) => err instanceof ApiError && err.code === "reauth_required";

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Card>
      <section aria-label={title} className="space-y-3">
        <h2 className="text-lg font-semibold">{title}</h2>
        {children}
      </section>
    </Card>
  );
}

/** Asks for the password (no second factor yet) or a code/passkey, then retries. */
function ReauthCard({
  status,
  onDone,
  onCancel,
}: {
  status: SecurityStatus;
  onDone: (s: SecurityStatus) => void;
  onCancel: () => void;
}) {
  const { t } = useI18n();
  const withSecret = useMutation({
    mutationFn: (value: string) =>
      api.reauth(status.mfa_enabled ? { code: value } : { password: value }),
    onSuccess: onDone,
  });
  const withPasskey = useMutation({
    mutationFn: async () => {
      const challenge = await api.reauthPasskeyOptions();
      const credential = await getPasskey(challenge.options);
      return api.reauthPasskey({ challenge_token: challenge.challenge_token, credential });
    },
    onSuccess: onDone,
  });
  const error = withSecret.error ?? withPasskey.error;
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    withSecret.mutate(String(new FormData(e.currentTarget).get("reauth") ?? ""));
  }
  return (
    <div
      role="dialog"
      aria-label={t("security.reauth.title")}
      className="rounded-lg border border-accent p-4"
    >
      <form className="space-y-3" onSubmit={submit}>
        <p className="font-semibold">{t("security.reauth.title")}</p>
        <p className="text-sm text-muted">
          {t(status.mfa_enabled ? "security.reauth.code" : "security.reauth.password")}
        </p>
        {status.totp || !status.mfa_enabled ? (
          <Field
            label={t(status.mfa_enabled ? "login.mfa.code" : "login.password")}
            htmlFor="reauth"
          >
            <Input
              id="reauth"
              name="reauth"
              type={status.mfa_enabled ? "text" : "password"}
              autoComplete={status.mfa_enabled ? "one-time-code" : "current-password"}
              inputMode={status.mfa_enabled ? "numeric" : undefined}
              required
              autoFocus
            />
          </Field>
        ) : null}
        {error ? <ErrorText>{t(errorText(error))}</ErrorText> : null}
        <div className="flex flex-wrap gap-2">
          {status.totp || !status.mfa_enabled ? (
            <Button type="submit" disabled={withSecret.isPending}>
              {t("security.reauth.confirm")}
            </Button>
          ) : null}
          {status.passkeys.length > 0 && passkeysSupported() ? (
            <Button
              type="button"
              variant="outline"
              disabled={withPasskey.isPending}
              onClick={() => withPasskey.mutate()}
            >
              {t("security.reauth.passkey")}
            </Button>
          ) : null}
          <Button type="button" variant="ghost" onClick={onCancel}>
            {t("security.reauth.cancel")}
          </Button>
        </div>
      </form>
    </div>
  );
}

function RecoveryCodes({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  const { t } = useI18n();
  return (
    <div className="space-y-2 rounded-lg border border-accent p-4" data-testid="recovery-codes">
      <p className="text-sm">{t("security.recovery.show")}</p>
      <ul className="grid grid-cols-2 gap-1 font-mono text-sm">
        {codes.map((c) => (
          <li key={c}>{c}</li>
        ))}
      </ul>
      <Button type="button" variant="outline" onClick={onDone}>
        {t("security.recovery.done")}
      </Button>
    </div>
  );
}

export function SecurityPage() {
  const { t, locale } = useI18n();
  const fmt = new Intl.DateTimeFormat(locale, { dateStyle: "short", timeStyle: "short" });
  const formatDateTime = (iso: string) => fmt.format(new Date(iso));
  const queryClient = useQueryClient();
  const status = useQuery({ queryKey: ["security"], queryFn: api.security });
  const sessions = useQuery({ queryKey: ["security", "sessions"], queryFn: api.sessions });
  const [retry, setRetry] = useState<(() => void) | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [totp, setTotp] = useState<{ secret: string; qr: string } | null>(null);
  const [passwordSaved, setPasswordSaved] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const refresh = (next?: SecurityStatus) => {
    if (next) {
      queryClient.setQueryData(["security"], next);
      if (next.recovery_codes) setCodes(next.recovery_codes);
    }
    void queryClient.invalidateQueries({ queryKey: ["security"] });
  };

  /** Run a sensitive action; if the server wants a step-up, ask and then retry it. */
  const guarded = useMutation({
    mutationFn: async (action: () => Promise<void>) => {
      setError(null);
      try {
        await action();
      } catch (e) {
        if (needsReauth(e)) setRetry(() => () => guarded.mutate(action));
        else setError(e);
      }
    },
  });
  const run = (action: () => Promise<void>) => guarded.mutate(action);

  if (!status.data) {
    return (
      <AppShell>
        <h1 className="text-2xl font-semibold">{t("security.title")}</h1>
      </AppShell>
    );
  }
  const s = status.data;

  function confirmTotp(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const code = String(new FormData(e.currentTarget).get("totp-code") ?? "");
    run(async () => {
      refresh(await api.totpConfirm(code));
      setTotp(null);
    });
  }

  function addPasskey(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const name = String(new FormData(e.currentTarget).get("passkey-name") ?? "") || "Passkey";
    run(async () => {
      const challenge = await api.passkeyOptions();
      const credential = await createPasskey(challenge.options);
      refresh(
        await api.passkeyAdd({ challenge_token: challenge.challenge_token, credential, name }),
      );
    });
  }

  function changePassword(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const data = new FormData(form);
    setPasswordSaved(false);
    run(async () => {
      await api.changePassword(
        String(data.get("current-password") ?? ""),
        String(data.get("new-password") ?? ""),
      );
      form.reset();
      setPasswordSaved(true);
      void sessions.refetch();
    });
  }

  return (
    <AppShell>
      <div className="space-y-6">
        <header className="space-y-1">
          <h1 className="text-2xl font-semibold">{t("security.title")}</h1>
          <p className="text-sm text-muted">{t("security.intro")}</p>
        </header>
        {s.recommend_mfa ? (
          <p role="alert" className="rounded-md border border-danger p-3 text-sm">
            {t("security.recommend")}
          </p>
        ) : null}
        {retry ? (
          <ReauthCard
            status={s}
            onCancel={() => setRetry(null)}
            onDone={(next) => {
              refresh(next);
              const again = retry;
              setRetry(null);
              again();
            }}
          />
        ) : null}
        {error ? <ErrorText>{t(errorText(error))}</ErrorText> : null}
        {codes ? <RecoveryCodes codes={codes} onDone={() => setCodes(null)} /> : null}

        <Section title={t("security.totp.title")}>
          <p className="text-sm" data-testid="totp-state">
            {t(s.totp ? "security.totp.on" : "security.totp.off")}
          </p>
          {s.totp ? (
            <Button
              variant="outline"
              onClick={() => run(async () => refresh(await api.totpDisable()))}
            >
              {t("security.totp.disable")}
            </Button>
          ) : totp ? (
            <form className="space-y-3" onSubmit={confirmTotp}>
              <p className="text-sm text-muted">{t("security.totp.scan")}</p>
              <img
                src={totp.qr}
                alt={t("security.totp.qr")}
                className="h-48 w-48 rounded bg-white"
              />
              <p className="text-sm">
                {t("security.totp.secret")}:{" "}
                <code className="break-all font-mono" data-testid="totp-secret">
                  {totp.secret}
                </code>
              </p>
              <Field label={t("login.mfa.code")} htmlFor="totp-code">
                <Input
                  id="totp-code"
                  name="totp-code"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  required
                />
              </Field>
              <Button type="submit">{t("security.totp.confirm")}</Button>
            </form>
          ) : (
            <Button
              onClick={() =>
                run(async () => {
                  const setup = await api.totpSetup();
                  setTotp({ secret: setup.secret, qr: setup.qr });
                })
              }
            >
              {t("security.totp.setup")}
            </Button>
          )}
        </Section>

        <Section title={t("security.passkeys.title")}>
          <p className="text-sm text-muted">{t("security.passkeys.intro")}</p>
          {s.passkeys.length === 0 ? (
            <p className="text-sm">{t("security.passkeys.none")}</p>
          ) : (
            <ul className="divide-y divide-border">
              {s.passkeys.map((p) => (
                <li
                  key={p.id}
                  aria-label={p.name}
                  className="flex items-center justify-between gap-3 py-2"
                >
                  <div className="text-sm">
                    <p className="font-medium">{p.name}</p>
                    <p className="text-muted">
                      {t("security.passkeys.added", { date: formatDateTime(p.created_at) })}
                      {p.last_used_at
                        ? ` · ${t("security.passkeys.used", { date: formatDateTime(p.last_used_at) })}`
                        : ""}
                    </p>
                  </div>
                  <Button
                    variant="ghost"
                    onClick={() => run(async () => refresh(await api.passkeyRemove(p.id)))}
                  >
                    {t("security.passkeys.remove")}
                  </Button>
                </li>
              ))}
            </ul>
          )}
          {passkeysSupported() ? (
            <form className="flex flex-wrap items-end gap-2" onSubmit={addPasskey}>
              <Field label={t("security.passkeys.name")} htmlFor="passkey-name">
                <Input id="passkey-name" name="passkey-name" maxLength={100} placeholder="Mac" />
              </Field>
              <Button type="submit" disabled={guarded.isPending}>
                {t("security.passkeys.add")}
              </Button>
            </form>
          ) : (
            <p className="text-sm text-muted">{t("security.passkeys.unsupported")}</p>
          )}
        </Section>

        <Section title={t("security.recovery.title")}>
          {s.mfa_enabled ? (
            <>
              <p className="text-sm" data-testid="recovery-left">
                {t("security.recovery.left", { n: String(s.recovery_codes_left) })}
              </p>
              <Button
                variant="outline"
                onClick={() =>
                  run(async () => {
                    setCodes((await api.recoveryCodes()).recovery_codes);
                    refresh();
                  })
                }
              >
                {t("security.recovery.new")}
              </Button>
            </>
          ) : (
            <p className="text-sm text-muted">{t("security.recovery.none")}</p>
          )}
        </Section>

        <Section title={t("security.approvals.title")}>
          <label className="flex items-start gap-2 text-sm">
            <input
              type="checkbox"
              className="mt-1"
              checked={s.passkey_for_risky_approvals}
              disabled={s.passkeys.length === 0}
              onChange={(e) => {
                const on = e.currentTarget.checked;
                run(async () => refresh(await api.securitySettings(on)));
              }}
            />
            {t("security.approvals.label")}
          </label>
          {s.passkeys.length === 0 ? (
            <p className="text-xs text-muted">{t("security.approvals.needPasskey")}</p>
          ) : null}
        </Section>

        <Section title={t("security.password.title")}>
          <form className="space-y-3" onSubmit={changePassword}>
            <Field label={t("security.password.current")} htmlFor="current-password">
              <Input
                id="current-password"
                name="current-password"
                type="password"
                autoComplete="current-password"
                required
              />
            </Field>
            <Field label={t("security.password.new")} htmlFor="new-password">
              <Input
                id="new-password"
                name="new-password"
                type="password"
                autoComplete="new-password"
                minLength={12}
                required
              />
            </Field>
            {passwordSaved ? (
              <p role="status" className="text-sm">
                {t("security.password.saved")}
              </p>
            ) : null}
            <Button type="submit">{t("security.password.save")}</Button>
          </form>
        </Section>

        <Section title={t("security.sessions.title")}>
          <ul className="divide-y divide-border">
            {(sessions.data ?? []).map((session) => (
              <li key={session.id} className="flex items-center justify-between gap-3 py-2 text-sm">
                <div>
                  <p className="font-medium">
                    {session.user_agent ?? "—"}
                    {session.current ? ` · ${t("security.sessions.current")}` : ""}
                  </p>
                  <p className="text-muted">
                    {session.ip ?? ""} ·{" "}
                    {t("security.sessions.seen", { date: formatDateTime(session.last_seen_at) })}
                  </p>
                </div>
                {session.current ? null : (
                  <Button
                    variant="ghost"
                    onClick={() =>
                      run(async () => {
                        await api.revokeSession(session.id);
                        void sessions.refetch();
                      })
                    }
                  >
                    {t("security.sessions.revoke")}
                  </Button>
                )}
              </li>
            ))}
          </ul>
          {(sessions.data ?? []).length > 1 ? (
            <Button
              variant="outline"
              onClick={() =>
                run(async () => {
                  await api.revokeOtherSessions();
                  void sessions.refetch();
                })
              }
            >
              {t("security.sessions.revokeOthers")}
            </Button>
          ) : null}
        </Section>
      </div>
    </AppShell>
  );
}
