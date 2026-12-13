import { useState } from "react";
import { useI18n } from "@/i18n/i18n";
import type { Locale } from "@/lib/api";
import { loadThemePref, saveThemePref, type ThemePref } from "@/lib/theme";

export function Preferences() {
  const { locale, setLocale, t } = useI18n();
  const [theme, setTheme] = useState<ThemePref>(loadThemePref);
  const selectClass = "rounded-md border border-border bg-surface px-2 py-1 text-xs text-muted";
  return (
    <div className="flex items-center gap-2">
      <select
        aria-label={t("common.language")}
        className={selectClass}
        value={locale}
        onChange={(e) => setLocale(e.target.value as Locale)}
      >
        <option value="tr">Türkçe</option>
        <option value="en">English</option>
      </select>
      <select
        aria-label={t("common.theme")}
        className={selectClass}
        value={theme}
        onChange={(e) => {
          const next = e.target.value as ThemePref;
          setTheme(next);
          saveThemePref(next);
        }}
      >
        <option value="system">{t("theme.system")}</option>
        <option value="light">{t("theme.light")}</option>
        <option value="dark">{t("theme.dark")}</option>
      </select>
    </div>
  );
}

export function Wordmark() {
  return (
    <span className="inline-flex items-center gap-2 font-semibold tracking-tight">
      <img src="/icon.svg" alt="" className="h-6 w-6" />
      SimAI
    </span>
  );
}
