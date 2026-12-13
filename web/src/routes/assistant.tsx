import { useMutation, useQueryClient, useSuspenseQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useState, type FormEvent } from "react";
import { AppShell } from "@/components/app-shell";
import { Button } from "@/components/ui/button";
import { Card, ErrorText, Field, Input, Select } from "@/components/ui/field";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import { api, ApiError, type ModelInfo } from "@/lib/api";

const REASONS: Record<string, MessageKey> = {
  provider_not_configured: "assistant.reason.provider_not_configured",
  data_class: "assistant.reason.data_class",
  unknown_model: "assistant.reason.unknown_model",
};

function modelLabel(m: ModelInfo, t: (k: MessageKey, v?: Record<string, string>) => string) {
  const price = m.local
    ? t("assistant.price.local")
    : t("assistant.price.paid", { input: m.input_usd_per_mtok, output: m.output_usd_per_mtok });
  const tools = m.tools ? "" : ` · ${t("assistant.noTools")}`;
  const reason = m.available ? "" : ` · ${t(REASONS[m.reason ?? ""] ?? "assistant.reason.other")}`;
  return `${m.label} (${price})${tools}${reason}`;
}

export function AssistantPage() {
  const { t } = useI18n();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { data: profile } = useSuspenseQuery({ queryKey: ["profile"], queryFn: api.profile });
  const { data: models } = useSuspenseQuery({ queryKey: ["models"], queryFn: api.models });
  const [name, setName] = useState(profile.assistant_name);
  const [model, setModel] = useState(profile.chat_model ?? "");
  const save = useMutation({
    mutationFn: api.saveProfile,
    onSuccess: async (saved) => {
      queryClient.setQueryData(["profile"], saved);
      if (!profile.onboarding_completed) await navigate({ to: "/chat" });
    },
  });

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate({ assistant_name: name, chat_model: model || null });
  };
  const defaultModel = models.models.find((m) => m.id === models.default_model);
  const defaultAvailable = defaultModel?.available ?? false;
  const error =
    save.error instanceof ApiError && save.error.code === "model_unavailable"
      ? t("assistant.error.model_unavailable")
      : save.error
        ? t("assistant.error.invalid")
        : null;

  return (
    <AppShell>
      <div className="max-w-xl space-y-6">
        <div>
          <h1 className="text-2xl font-semibold">{t("assistant.title")}</h1>
          <p className="text-sm text-muted">
            {profile.onboarding_completed ? t("assistant.intro") : t("assistant.onboardingIntro")}
          </p>
        </div>
        <Card>
          <form className="space-y-5" onSubmit={onSubmit}>
            <Field label={t("assistant.name")} hint={t("assistant.nameHint")} htmlFor="name">
              <Input
                id="name"
                value={name}
                maxLength={40}
                required
                onChange={(e) => setName(e.target.value)}
              />
            </Field>
            <Field label={t("assistant.model")} hint={t("assistant.modelHint")} htmlFor="model">
              <Select id="model" value={model} onChange={(e) => setModel(e.target.value)}>
                <option value="" disabled={!defaultAvailable}>
                  {t("assistant.defaultModel", {
                    model: defaultModel ? defaultModel.label : models.default_model,
                  })}
                </option>
                {models.models.map((m) => (
                  <option key={m.id} value={m.id} disabled={!m.available}>
                    {modelLabel(m, t)}
                  </option>
                ))}
              </Select>
            </Field>
            {!models.models.some((m) => m.available) ? (
              <p className="text-sm text-muted">{t("assistant.noProviders")}</p>
            ) : null}
            {error ? <ErrorText>{error}</ErrorText> : null}
            {save.isSuccess && profile.onboarding_completed ? (
              <p role="status" className="text-sm text-accent">
                {t("assistant.saved")}
              </p>
            ) : null}
            <Button type="submit" disabled={save.isPending}>
              {t("assistant.save")}
            </Button>
          </form>
        </Card>
        <p className="text-xs text-muted">{t("assistant.priceNote")}</p>
      </div>
    </AppShell>
  );
}
