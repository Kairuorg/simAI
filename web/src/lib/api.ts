export type Locale = "tr" | "en";

export interface User {
  id: string;
  email: string;
  locale: Locale;
  timezone: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

const UNSAFE = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export function readCsrfToken(cookieString: string = document.cookie): string | null {
  for (const part of cookieString.split(";")) {
    const [rawName, ...rest] = part.trim().split("=");
    if (rawName === "simai_csrf" || rawName === "__Host-simai_csrf") {
      return decodeURIComponent(rest.join("="));
    }
  }
  return null;
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  if (init.body !== undefined) headers.set("Content-Type", "application/json");
  if (UNSAFE.has(method)) {
    const csrf = readCsrfToken();
    if (csrf) headers.set("X-CSRF-Token", csrf);
  }
  const response = await fetch(path, { ...init, method, headers, credentials: "same-origin" });
  if (response.status === 204) return undefined as T;
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const err = (body ?? {}) as { error?: string; message?: string };
    throw new ApiError(
      response.status,
      err.error ?? "http_error",
      err.message ?? response.statusText,
    );
  }
  return body as T;
}

export const api = {
  setupStatus: () => apiFetch<{ setup_required: boolean }>("/api/setup/status"),
  setup: (input: {
    setup_code: string;
    email: string;
    password: string;
    locale: Locale;
    timezone: string;
  }) => apiFetch<User>("/api/setup", { method: "POST", body: JSON.stringify(input) }),
  login: (email: string, password: string) =>
    apiFetch<User>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  logout: () => apiFetch<undefined>("/api/auth/logout", { method: "POST" }),
  me: async (): Promise<User | null> => {
    try {
      return await apiFetch<User>("/api/auth/me");
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return null;
      throw e;
    }
  },
};
