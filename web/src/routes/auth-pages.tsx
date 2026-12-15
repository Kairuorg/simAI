import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useState, type FormEvent } from "react";
import { Preferences, Wordmark } from "@/components/preferences";
import { Button } from "@/components/ui/button";
import { Card, ErrorText, Field, Input, Select } from "@/components/ui/field";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import { api, ApiError, type Locale, type MfaRequired, type User } from "@/lib/api";
import { getPasskey, PasskeyCancelled, passkeysSupported } from "@/lib/webauthn";

function AuthShell({ title, children }: { title: string; children: React.ReactNode }) {
  const { t } = useI18n();
  return (
    <main className="mx-auto flex min-h-dvh max-w-md flex-col justify-center gap-6 px-4 py-10">
      <div className="flex items-center justify-between">
        <Wordmark />
        <Preferences />
      </div>
      <Card>
        <h1 className="mb-1 text-xl font-semibold">{title}</h1>
        <p className="mb-6 text-sm text-muted">{t("app.tagline")}</p>
        {children}
      </Card>
    </main>
  );
}

function errorKey(prefix: "setup", err: unknown): MessageKey {
  if (err instanceof ApiError) {
    const key = `${prefix}.error.${err.code}`;
    const known: readonly string[] = [
      "setup.error.invalid_setup_code",
      "setup.error.setup_completed",
      "setup.error.invalid_input",
    ];
    if (known.includes(key)) return key as MessageKey;
  }
  return "common.unexpectedError";
}

const TIMEZONES: string[] =
  typeof Intl.supportedValuesOf === "function" ? Intl.supportedValuesOf("timeZone") : ["UTC"];

export function SetupPage() {
  const { t, locale, setLocale } = useI18n();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [timezone, setTimezone] = useState(
    () => Intl.DateTimeFormat().resolvedOptions().timeZone || "Europe/Istanbul",
  );
  const mutation = useMutation({
    mutationFn: api.setup,
    onSuccess: async (user) => {
      queryClient.setQueryData(["me"], user);
      queryClient.setQueryData(["setup-status"], { setup_required: false });
      await navigate({ to: "/" });
    },
  });

  function onSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    mutation.mutate({
      setup_code: String(form.get("setup_code") ?? ""),
      email: String(form.get("email") ?? ""),
      password: String(form.get("password") ?? ""),
      locale,
      timezone,
    });
  }

  return (
    <AuthShell title={t("setup.title")}>
      <p className="mb-6 text-sm text-muted">{t("setup.intro")}</p>
      <form className="space-y-4" onSubmit={onSubmit}>
        <Field label={t("setup.code")} htmlFor="setup_code">
          <Input id="setup_code" name="setup_code" required autoComplete="one-time-code" />
        </Field>
        <Field label={t("setup.email")} htmlFor="email">
          <Input id="email" name="email" type="email" required autoComplete="username" />
        </Field>
        <Field label={t("setup.password")} hint={t("setup.passwordHint")} htmlFor="password">
          <Input
            id="password"
            name="password"
            type="password"
            required
            minLength={12}
            autoComplete="new-password"
          />
        </Field>
        <Field label={t("setup.locale")} htmlFor="locale">
          <Select id="locale" value={locale} onChange={(e) => setLocale(e.target.value as Locale)}>
            <option value="tr">Türkçe</option>
            <option value="en">English</option>
          </Select>
        </Field>
        <Field label={t("setup.timezone")} htmlFor="timezone">
          <Select id="timezone" value={timezone} onChange={(e) => setTimezone(e.target.value)}>
            {TIMEZONES.map((tz) => (
              <option key={tz} value={tz}>
                {tz}
              </option>
            ))}
          </Select>
        </Field>
        {mutation.isError ? <ErrorText>{t(errorKey("setup", mutation.error))}</ErrorText> : null}
        <Button type="submit" className="w-full" disabled={mutation.isPending}>
          {t("setup.submit")}
        </Button>
      </form>
    </AuthShell>
  );
}

function loginError(err: unknown): MessageKey {
  if (err instanceof PasskeyCancelled) return "login.error.cancelled";
  if (err instanceof ApiError) {
    const key = `login.error.${err.code}`;
    const known: readonly string[] = [
      "login.error.invalid_credentials",
      "login.error.rate_limited",
      "login.error.invalid_code",
      "login.error.mfa_expired",
      "login.error.passkey_failed",
      "login.error.no_passkey",
    ];
    if (known.includes(key)) return key as MessageKey;
  }
  return "common.unexpectedError";
}

async function passkeySignIn(mfaToken?: string): Promise<User> {
  const challenge = await api.passkeyLoginOptions(mfaToken);
  const credential = await getPasskey(challenge.options);
  return api.passkeyLogin({ challenge_token: challenge.challenge_token, credential });
}

export function LoginPage() {
  const { t } = useI18n();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [pending, setPending] = useState<MfaRequired | null>(null);
  const [useRecovery, setUseRecovery] = useState(false);
  const signedIn = async (user: User) => {
    queryClient.setQueryData(["me"], user);
    await navigate({ to: "/" });
  };
  const password = useMutation({
    mutationFn: (v: { email: string; password: string }) => api.login(v.email, v.password),
    onSuccess: async (result) => {
      if ("mfa_required" in result) {
        setUseRecovery(!result.methods.includes("totp") && !result.methods.includes("passkey"));
        setPending(result);
      } else await signedIn(result);
    },
  });
  const second = useMutation({
    mutationFn: (code: string) =>
      api.loginMfa(pending?.mfa_token ?? "", useRecovery ? "recovery" : "totp", code),
    onSuccess: signedIn,
  });
  const passkey = useMutation({
    mutationFn: () => passkeySignIn(pending?.mfa_token),
    onSuccess: signedIn,
  });
  const error = password.error ?? second.error ?? passkey.error;

  function onPassword(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    passkey.reset();
    password.mutate({
      email: String(form.get("email") ?? ""),
      password: String(form.get("password") ?? ""),
    });
  }

  function onCode(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    second.mutate(String(new FormData(e.currentTarget).get("code") ?? ""));
  }

  if (pending) {
    const expired = second.error instanceof ApiError && second.error.code === "mfa_expired";
    const hasTotp = pending.methods.includes("totp");
    return (
      <AuthShell title={t("login.mfa.title")}>
        <form className="space-y-4" onSubmit={onCode}>
          {hasTotp || useRecovery ? (
            <>
              {!useRecovery ? <p className="text-sm text-muted">{t("login.mfa.intro")}</p> : null}
              <Field
                label={t(useRecovery ? "login.mfa.recovery" : "login.mfa.code")}
                htmlFor="code"
              >
                <Input
                  key={useRecovery ? "recovery" : "totp"}
                  id="code"
                  name="code"
                  required
                  autoFocus
                  autoComplete="one-time-code"
                  inputMode={useRecovery ? "text" : "numeric"}
                  maxLength={useRecovery ? 20 : 8}
                />
              </Field>
              <Button type="submit" className="w-full" disabled={second.isPending || expired}>
                {t("login.mfa.verify")}
              </Button>
            </>
          ) : null}
          {error ? <ErrorText>{t(loginError(error))}</ErrorText> : null}
          {pending.methods.includes("passkey") && passkeysSupported() ? (
            <Button
              type="button"
              variant="outline"
              className="w-full"
              disabled={passkey.isPending || expired}
              onClick={() => {
                second.reset();
                passkey.mutate();
              }}
            >
              {t("login.passkey.second")}
            </Button>
          ) : null}
          <div className="flex flex-wrap justify-between gap-2 text-sm">
            {pending.methods.includes("recovery") &&
            (hasTotp || pending.methods.includes("passkey")) ? (
              <button
                type="button"
                className="text-accent underline"
                onClick={() => {
                  second.reset();
                  setUseRecovery(!useRecovery);
                }}
              >
                {t(useRecovery ? "login.mfa.useTotp" : "login.mfa.useRecovery")}
              </button>
            ) : (
              <span />
            )}
            <button
              type="button"
              className="text-muted underline"
              onClick={() => {
                setPending(null);
                second.reset();
                passkey.reset();
                password.reset();
              }}
            >
              {t("login.mfa.back")}
            </button>
          </div>
        </form>
      </AuthShell>
    );
  }

  return (
    <AuthShell title={t("login.title")}>
      <form className="space-y-4" onSubmit={onPassword}>
        <Field label={t("login.email")} htmlFor="email">
          <Input id="email" name="email" type="email" required autoComplete="username webauthn" />
        </Field>
        <Field label={t("login.password")} htmlFor="password">
          <Input
            id="password"
            name="password"
            type="password"
            required
            autoComplete="current-password"
          />
        </Field>
        {error ? <ErrorText>{t(loginError(error))}</ErrorText> : null}
        <Button type="submit" className="w-full" disabled={password.isPending}>
          {t("login.submit")}
        </Button>
      </form>
      {passkeysSupported() ? (
        <>
          <p className="my-3 text-center text-xs text-muted">{t("login.or")}</p>
          <Button
            type="button"
            variant="outline"
            className="w-full"
            disabled={passkey.isPending}
            onClick={() => {
              password.reset();
              passkey.mutate();
            }}
          >
            {t("login.passkey")}
          </Button>
        </>
      ) : null}
    </AuthShell>
  );
}
