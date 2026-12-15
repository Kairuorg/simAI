import { LABELS, type DisplayState } from "@simai/companion-state";
import { useMutation, useQueryClient, useSuspenseQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { SimCharacter } from "@/components/sim/sim-character";
import { Button } from "@/components/ui/button";
import { Card, ErrorText, Field, Select } from "@/components/ui/field";
import { useI18n } from "@/i18n/i18n";
import type { MessageKey } from "@/i18n/tr";
import { api, type Character, type Personality } from "@/lib/api";

type Preset = "professional" | "research" | "peer" | "everyday" | "minimal";

/** Presets only fill in the settings below; nothing else depends on them. */
const PRESETS: Record<Preset, Omit<Personality, "greeting">> = {
  professional: { style: "professional", formality: "siz", length: "normal", humour: "none" },
  research: { style: "research", formality: "siz", length: "detailed", humour: "none" },
  peer: { style: "peer", formality: "sen", length: "normal", humour: "light" },
  everyday: { style: "everyday", formality: "sen", length: "normal", humour: "light" },
  minimal: { style: "minimal", formality: "sen", length: "short", humour: "none" },
};

function Options<T extends string>({ values, prefix }: { values: readonly T[]; prefix: string }) {
  const { t } = useI18n();
  return (
    <>
      {values.map((v) => (
        <option key={v} value={v}>
          {t(`${prefix}.${v}` as MessageKey)}
        </option>
      ))}
    </>
  );
}

function Saved({ ok, failed }: { ok: boolean; failed: boolean }) {
  const { t } = useI18n();
  if (failed) return <ErrorText>{t("assistant.error.invalid")}</ErrorText>;
  return ok ? (
    <p role="status" className="text-sm text-accent">
      {t("assistant.saved")}
    </p>
  ) : null;
}

export function PersonalityCard() {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const { data } = useSuspenseQuery({
    queryKey: ["profile", "personality"],
    queryFn: api.personality,
  });
  const [value, setValue] = useState<Personality>(data);
  const save = useMutation({
    mutationFn: api.savePersonality,
    onSuccess: (saved) => queryClient.setQueryData(["profile", "personality"], saved),
  });
  const set = <K extends keyof Personality>(key: K, v: Personality[K]) =>
    setValue((p) => ({ ...p, [key]: v }));
  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate(value);
  };
  return (
    <Card>
      <h2 className="mb-1 font-semibold">{t("personality.title")}</h2>
      <p className="mb-4 text-sm text-muted">{t("personality.intro")}</p>
      <form className="space-y-5" onSubmit={onSubmit}>
        <Field label={t("personality.preset")} htmlFor="preset">
          <Select
            id="preset"
            value=""
            onChange={(e) => {
              const preset = PRESETS[e.target.value as Preset];
              setValue((p) => ({ ...p, ...preset }));
            }}
          >
            <option value="">{t("personality.presetPick")}</option>
            <Options values={Object.keys(PRESETS) as Preset[]} prefix="personality.preset" />
          </Select>
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={t("personality.style")} htmlFor="style">
            <Select
              id="style"
              value={value.style}
              onChange={(e) => set("style", e.target.value as Personality["style"])}
            >
              <Options
                values={["professional", "research", "peer", "everyday", "minimal"] as const}
                prefix="personality.style"
              />
            </Select>
          </Field>
          <Field label={t("personality.formality")} htmlFor="formality">
            <Select
              id="formality"
              value={value.formality}
              onChange={(e) => set("formality", e.target.value as Personality["formality"])}
            >
              <Options values={["sen", "siz"] as const} prefix="personality.formality" />
            </Select>
          </Field>
          <Field label={t("personality.length")} htmlFor="length">
            <Select
              id="length"
              value={value.length}
              onChange={(e) => set("length", e.target.value as Personality["length"])}
            >
              <Options
                values={["short", "normal", "detailed"] as const}
                prefix="personality.length"
              />
            </Select>
          </Field>
          <Field label={t("personality.humour")} htmlFor="humour">
            <Select
              id="humour"
              value={value.humour}
              onChange={(e) => set("humour", e.target.value as Personality["humour"])}
            >
              <Options values={["none", "light"] as const} prefix="personality.humour" />
            </Select>
          </Field>
        </div>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={value.greeting}
            onChange={(e) => set("greeting", e.target.checked)}
          />
          {t("personality.greeting")}
        </label>
        <p className="text-xs text-muted">{t("personality.policyNote")}</p>
        <Saved ok={save.isSuccess} failed={Boolean(save.error)} />
        <Button type="submit" disabled={save.isPending}>
          {t("personality.save")}
        </Button>
      </form>
    </Card>
  );
}

const HAIR_COLORS: readonly Character["hair_color"][] = [
  "#5a3825",
  "#2b1d14",
  "#8a4b2a",
  "#c9a063",
  "#1f1f24",
];
const SKINS: readonly Character["skin"][] = ["#e8b98f", "#f3d2b3", "#c68a5e", "#8d5a3b"];
const PREVIEW: readonly DisplayState[] = [
  "idle",
  "thinking",
  "reading",
  "writing",
  "waiting_approval",
  "success",
  "error",
  "sleeping",
];

export function CharacterCard() {
  const { t, locale } = useI18n();
  const queryClient = useQueryClient();
  const { data } = useSuspenseQuery({ queryKey: ["profile", "character"], queryFn: api.character });
  const [value, setValue] = useState<Character>(data);
  const [preview, setPreview] = useState<DisplayState>("idle");
  const save = useMutation({
    mutationFn: api.saveCharacter,
    onSuccess: (saved) => queryClient.setQueryData(["profile", "character"], saved),
  });
  const set = <K extends keyof Character>(key: K, v: Character[K]) =>
    setValue((c) => ({ ...c, [key]: v }));
  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate(value);
  };
  const colourName = (hex: string) => t(`character.colour.${hex.slice(1)}` as MessageKey);
  return (
    <Card>
      <h2 className="mb-1 font-semibold">{t("character.title")}</h2>
      <p className="mb-4 text-sm text-muted">{t("character.intro")}</p>
      <form className="grid gap-6 sm:grid-cols-[1fr_auto]" onSubmit={onSubmit}>
        <div className="space-y-5">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label={t("character.hairStyle")} htmlFor="hair-style">
              <Select
                id="hair-style"
                value={value.hair_style}
                onChange={(e) => set("hair_style", e.target.value as Character["hair_style"])}
              >
                <Options
                  values={["buns", "braids", "tails", "bob"] as const}
                  prefix="character.hair"
                />
              </Select>
            </Field>
            <Field label={t("character.hairColour")} htmlFor="hair-colour">
              <Select
                id="hair-colour"
                value={value.hair_color}
                onChange={(e) => set("hair_color", e.target.value as Character["hair_color"])}
              >
                {HAIR_COLORS.map((c) => (
                  <option key={c} value={c}>
                    {colourName(c)}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label={t("character.skin")} htmlFor="skin">
              <Select
                id="skin"
                value={value.skin}
                onChange={(e) => set("skin", e.target.value as Character["skin"])}
              >
                {SKINS.map((c) => (
                  <option key={c} value={c}>
                    {colourName(c)}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label={t("character.playfulness")} htmlFor="playfulness">
              <Select
                id="playfulness"
                value={value.playfulness}
                onChange={(e) => set("playfulness", e.target.value as Character["playfulness"])}
              >
                <Options values={["playful", "calm"] as const} prefix="character.playfulness" />
              </Select>
            </Field>
            <Field label={t("character.animation")} htmlFor="animation">
              <Select
                id="animation"
                value={value.animation}
                onChange={(e) => set("animation", e.target.value as Character["animation"])}
              >
                <Options
                  values={["full", "reduced", "off"] as const}
                  prefix="character.animation"
                />
              </Select>
            </Field>
          </div>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={value.bubbles}
              onChange={(e) => set("bubbles", e.target.checked)}
            />
            {t("character.bubbles")}
          </label>
          <Saved ok={save.isSuccess} failed={Boolean(save.error)} />
          <Button type="submit" disabled={save.isPending}>
            {t("character.save")}
          </Button>
        </div>
        <div className="flex flex-col items-center gap-3" data-testid="character-preview">
          <SimCharacter
            state={preview}
            character={value}
            still={value.animation !== "full"}
            size={140}
            label={t("character.previewLabel")}
          />
          <Field label={t("character.previewState")} htmlFor="preview-state">
            <Select
              id="preview-state"
              value={preview}
              onChange={(e) => setPreview(e.target.value as DisplayState)}
            >
              {PREVIEW.map((s) => (
                <option key={s} value={s}>
                  {LABELS[s][locale]}
                </option>
              ))}
            </Select>
          </Field>
        </div>
      </form>
    </Card>
  );
}
