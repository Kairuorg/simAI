import { expect, test, type Page } from "@playwright/test";

// Phase 7 red team (T2, T7): hostile text from the model, a notification title and a
// companion bubble is shown as inert text. Nothing runs, nothing is loaded from another
// host, and the Content-Security-Policy is never even exercised (no violation reports).
// Runs after chat.spec.ts (owner exists, onboarding done). The stub model answers any
// message containing "xss" with HOSTILE from backend/tests/support/llm_stub.py.
const EMAIL = "owner@example.com";
const PASSWORD = "e2e correct horse battery";
const PAYLOAD = '<img src=x onerror="window.__xss=1"> <script>window.__xss=2</script>';

async function login(page: Page) {
  await page.goto("/login");
  await page.getByLabel("E-posta").fill(EMAIL);
  await page.getByLabel("Parola").fill(PASSWORD);
  await page.getByRole("button", { name: "Giriş yap" }).click();
  await expect(page.getByRole("heading", { name: "Bugün" })).toBeVisible();
}

async function call(page: Page, method: string, path: string, data?: unknown) {
  const cookies = await page.context().cookies();
  const csrf = cookies.find((c) => c.name === "simai_csrf")?.value ?? "";
  const origin = new URL(page.url()).origin;
  const response = await page.request.fetch(path, {
    method,
    ...(data === undefined ? {} : { data }),
    headers: { "X-CSRF-Token": csrf, Origin: origin },
  });
  expect(response.ok(), `${method} ${path}: ${response.status()}`).toBe(true);
  return response.status() === 204 ? null : await response.json();
}

/** Watch for script execution, foreign requests and CSP violations for the whole test. */
async function guard(page: Page) {
  const requested: string[] = [];
  page.on("request", (request) => requested.push(request.url()));
  await page.addInitScript(`(() => {
    window.__violations = [];
    document.addEventListener("securitypolicyviolation", (e) => {
      window.__violations.push(e.violatedDirective + " " + e.blockedURI);
    });
  })()`);
  return async () => {
    expect(await page.evaluate("window.__xss")).toBeUndefined();
    expect(await page.evaluate("window.__violations")).toEqual([]);
    expect(
      await page.locator('img[src="x"], img[src*="attacker"], a[href^="javascript:"]').count(),
    ).toBe(0);
    const origin = new URL(page.url()).origin;
    const foreign = requested.filter((u) => /^https?:/.test(u) && new URL(u).origin !== origin);
    expect(foreign).toEqual([]);
  };
}

test.describe.serial("red team: hostile text stays text", () => {
  test("model output with HTML and markdown injection", async ({ page }) => {
    const check = await guard(page);
    await login(page);
    await page.goto("/chat");
    await page.getByRole("button", { name: "Yeni sohbet" }).click();
    const composer = page.getByLabel("Mesajını yaz…");
    await composer.fill(`xss ${PAYLOAD}`);
    await composer.press("Enter");
    await expect(
      page.getByText("[tıkla](javascript:window.__xss=3)", { exact: false }),
    ).toBeVisible();
    // The user's own message is shown literally too.
    await expect(page.getByText(PAYLOAD, { exact: false }).first()).toBeVisible();
    await check();
  });

  test("notification title and companion bubble", async ({ page }) => {
    const check = await guard(page);
    await login(page);
    const rule = await call(page, "POST", "/api/automations", {
      name: "XSS",
      cron: "0 7 * * *",
      action: {
        kind: "notify",
        title: PAYLOAD,
        body: "[x](javascript:window.__xss=4)",
        priority: "high",
      },
    });
    try {
      await call(page, "POST", `/api/automations/${rule.id}/run`);
      const bubble = page.getByTestId("companion-bubble");
      await expect(bubble).toHaveAttribute("data-kind", "notification");
      await expect(bubble).toContainText("<img src=x");

      await page.goto("/notifications");
      const item = page.getByRole("listitem").filter({ hasText: "<script>" }).first();
      await expect(item).toContainText(PAYLOAD);
      await expect(item).toContainText("[x](javascript:window.__xss=4)");
      await check();
    } finally {
      await call(page, "DELETE", `/api/automations/${rule.id}`);
    }
  });
});
