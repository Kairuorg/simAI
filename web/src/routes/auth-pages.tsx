import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useState, type FormEvent } from "react";
import { Preferences, Wordmark } from "@/components/preferences";
import { Button } from "@/components/ui/button";
import { Card, ErrorText, Field, Input, Select } from "@/components/ui/field";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import { api, ApiError, type Locale } from "@/lib/api";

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

function errorKey(prefix: "setup" | "login", err: unknown): MessageKey {
  if (err instanceof ApiError) {
    const key = `${prefix}.error.${err.code}`;
    const known: readonly string[] = [
      "setup.error.invalid_setup_code",
      "setup.error.setup_completed",
      "setup.error.invalid_input",
      "login.error.invalid_credentials",
      "login.error.rate_limited",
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

export function LoginPage() {
  const { t } = useI18n();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const mutation = useMutation({
    mutationFn: (v: { email: string; password: string }) => api.login(v.email, v.password),
    onSuccess: async (user) => {
      queryClient.setQueryData(["me"], user);
      await navigate({ to: "/" });
    },
  });

  function onSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    mutation.mutate({
      email: String(form.get("email") ?? ""),
      password: String(form.get("password") ?? ""),
    });
  }

  return (
    <AuthShell title={t("login.title")}>
      <form className="space-y-4" onSubmit={onSubmit}>
        <Field label={t("login.email")} htmlFor="email">
          <Input id="email" name="email" type="email" required autoComplete="username" />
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
        {mutation.isError ? <ErrorText>{t(errorKey("login", mutation.error))}</ErrorText> : null}
        <Button type="submit" className="w-full" disabled={mutation.isPending}>
          {t("login.submit")}
        </Button>
      </form>
    </AuthShell>
  );
}
