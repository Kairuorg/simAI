// localStorage holds only UI conveniences (theme, language). Never personal data.
export function readPref(key: string): string | null {
  try {
    return window.localStorage.getItem(`simai.${key}`);
  } catch {
    return null;
  }
}

export function writePref(key: string, value: string): void {
  try {
    window.localStorage.setItem(`simai.${key}`, value);
  } catch {
    /* storage unavailable: preference is not persisted */
  }
}
