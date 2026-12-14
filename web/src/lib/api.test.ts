import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ApiError,
  apiFetch,
  readCsrfToken,
  dailyCron,
  parseDailyCron,
  isSafeConsentUrl,
  gmailComposeUrl,
  gmailThreadUrl,
  parseKeywords,
} from "./api";

describe("readCsrfToken", () => {
  it("reads dev and __Host- cookie names", () => {
    expect(readCsrfToken("a=1; simai_csrf=abc")).toBe("abc");
    expect(readCsrfToken("__Host-simai_csrf=xyz; b=2")).toBe("xyz");
    expect(readCsrfToken("other=1")).toBeNull();
  });
});

describe("apiFetch", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("sends the CSRF header on unsafe methods only", async () => {
    document.cookie = "simai_csrf=tok123";
    const fetchMock = vi.fn(
      async () => new Response(JSON.stringify({ ok: true }), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    await apiFetch("/api/x", { method: "POST", body: "{}" });
    await apiFetch("/api/y");
    const calls = fetchMock.mock.calls as unknown as [string, RequestInit][];
    expect(new Headers(calls[0]?.[1].headers).get("X-CSRF-Token")).toBe("tok123");
    expect(new Headers(calls[1]?.[1].headers).get("X-CSRF-Token")).toBeNull();
    expect(calls[0]?.[1].credentials).toBe("same-origin");
  });

  it("maps error bodies to ApiError", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(JSON.stringify({ error: "invalid_credentials", message: "nope" }), {
            status: 401,
          }),
      ),
    );
    await expect(apiFetch("/api/z")).rejects.toMatchObject({
      status: 401,
      code: "invalid_credentials",
    } satisfies Partial<ApiError>);
  });
});

describe("daily schedules", () => {
  it("builds and parses daily cron expressions", () => {
    expect(dailyCron("07:30", false)).toBe("30 7 * * *");
    expect(dailyCron("18:05", true)).toBe("5 18 * * 1-5");
    expect(parseDailyCron("30 7 * * *")).toEqual({ time: "07:30", weekdaysOnly: false });
    expect(parseDailyCron("5 18 * * 1-5")).toEqual({ time: "18:05", weekdaysOnly: true });
    expect(parseDailyCron("*/15 * * * *")).toBeNull();
    expect(() => dailyCron("25:00", false)).toThrow();
  });
});

describe("isSafeConsentUrl", () => {
  it("allows only Google over https or a local fake over http", () => {
    expect(isSafeConsentUrl("https://accounts.google.com/o/oauth2/v2/auth?x=1")).toBe(true);
    expect(isSafeConsentUrl("http://localhost:18435/o/oauth2/v2/auth")).toBe(true);
    expect(isSafeConsentUrl("http://127.0.0.1:1/auth")).toBe(true);
    expect(isSafeConsentUrl("http://accounts.google.com/auth")).toBe(false);
    expect(isSafeConsentUrl("https://accounts.google.com.evil.test/auth")).toBe(false);
    expect(isSafeConsentUrl("https://evil.test/auth")).toBe(false);
    expect(isSafeConsentUrl("javascript:alert(1)")).toBe(false);
    expect(isSafeConsentUrl("not a url")).toBe(false);
  });
});

describe("quote follow-up helpers", () => {
  it("links only plain Gmail thread ids", () => {
    expect(gmailThreadUrl("18c2f0a1b2c3d4e5")).toBe(
      "https://mail.google.com/mail/u/0/#all/18c2f0a1b2c3d4e5",
    );
    expect(gmailThreadUrl("x/../../evil")).toBeNull();
    expect(gmailThreadUrl("javascript:alert(1)")).toBeNull();
    expect(gmailThreadUrl("")).toBeNull();
    expect(gmailThreadUrl("abc", "owner@example.com")).toBe(
      "https://mail.google.com/mail/?authuser=owner%40example.com#all/abc",
    );
  });

  it("builds a Gmail compose link for a valid recipient only", () => {
    const url = gmailComposeUrl(
      { to: "musteri@example.com", subject: "Re: Teklif & fiyat", body: "Merhaba,\nSatır 2" },
      "owner@example.com",
    );
    expect(url).toBe(
      "https://mail.google.com/mail/?authuser=owner%40example.com&view=cm&fs=1" +
        "&to=musteri%40example.com&su=Re%3A%20Teklif%20%26%20fiyat&body=Merhaba%2C%0ASat%C4%B1r%202",
    );
    expect(gmailComposeUrl({ to: "a@b.c", subject: "s", body: "b" })).toMatch(
      /^https:\/\/mail\.google\.com\/mail\/u\/0\/\?view=cm&/,
    );
    expect(
      gmailComposeUrl({ to: "x@y.z&bcc=evil@example.com", subject: "s", body: "b" }),
    ).toBeNull();
    expect(gmailComposeUrl({ to: "not-an-address", subject: "s", body: "b" })).toBeNull();
    expect(gmailComposeUrl({ to: "<a@b.c>", subject: "s", body: "b" })).toBeNull();
  });

  it("splits, trims and de-duplicates keywords", () => {
    expect(parseKeywords(" teklif, fiyat teklifi ,,teklif, quote ")).toEqual([
      "teklif",
      "fiyat teklifi",
      "quote",
    ]);
    expect(parseKeywords(Array.from({ length: 12 }, (_, i) => `k${i}`).join(","))).toHaveLength(10);
  });
});

describe("safeHttpLink", () => {
  it("keeps only absolute http(s) links", async () => {
    const { safeHttpLink } = await import("@/lib/api");
    expect(safeHttpLink("https://news.example.test/a?b=1")).toBe("https://news.example.test/a?b=1");
    expect(safeHttpLink("http://news.example.test/")).toBe("http://news.example.test/");
    expect(safeHttpLink("javascript:alert(1)")).toBeNull();
    expect(safeHttpLink("data:text/html,<b>x</b>")).toBeNull();
    expect(safeHttpLink("/relative")).toBeNull();
    expect(safeHttpLink(null)).toBeNull();
  });
});
