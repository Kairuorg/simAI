import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";
import type { Locale } from "@/lib/api";
import { readPref, writePref } from "@/lib/storage";
import { en } from "./en";
import { tr, type MessageKey, type Messages } from "./tr";

const catalogs: Record<Locale, Messages> = { tr, en };

export function translate(
  locale: Locale,
  key: MessageKey,
  vars: Record<string, string> = {},
): string {
  return catalogs[locale][key].replace(
    /\{(\w+)\}/g,
    (_, name: string) => vars[name] ?? `{${name}}`,
  );
}

export function initialLocale(): Locale {
  const saved = readPref("locale");
  if (saved === "tr" || saved === "en") return saved;
  return navigator.language.toLowerCase().startsWith("en") ? "en" : "tr";
}

interface I18n {
  locale: Locale;
  setLocale: (l: Locale) => void;
  t: (key: MessageKey, vars?: Record<string, string>) => string;
}

const I18nContext = createContext<I18n | null>(null);

export function I18nProvider({ children }: { children: ReactNode }) {
  const [locale, setLocaleState] = useState<Locale>(initialLocale);
  const setLocale = useCallback((l: Locale) => {
    setLocaleState(l);
    writePref("locale", l);
    document.documentElement.lang = l;
  }, []);
  const value = useMemo<I18n>(
    () => ({ locale, setLocale, t: (key, vars) => translate(locale, key, vars) }),
    [locale, setLocale],
  );
  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18n {
  const ctx = useContext(I18nContext);
  if (!ctx) throw new Error("useI18n must be used inside I18nProvider");
  return ctx;
}
