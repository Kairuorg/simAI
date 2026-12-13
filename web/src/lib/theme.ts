import { readPref, writePref } from "./storage";

export type ThemePref = "light" | "dark" | "system";

export function resolveTheme(pref: ThemePref): "light" | "dark" {
  if (pref !== "system") return pref;
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function applyTheme(pref: ThemePref): void {
  document.documentElement.dataset.theme = resolveTheme(pref);
}

export function loadThemePref(): ThemePref {
  const saved = readPref("theme");
  return saved === "light" || saved === "dark" ? saved : "system";
}

export function saveThemePref(pref: ThemePref): void {
  writePref("theme", pref);
  applyTheme(pref);
}
