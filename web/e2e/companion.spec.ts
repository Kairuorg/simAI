import { expect, test, type Page } from "@playwright/test";

// Companion C1: the character shows real server state from the account stream.
// Runs after chat.spec.ts (owner exists, onboarding done; local stub model). A message
// containing "sil" makes the stub create a note and then ask to delete it, which needs
// the owner's approval.
const EMAIL = "owner@example.com";
const PASSWORD = "e2e correct horse battery";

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

/** Start a chat run that ends up waiting for approval (via the API, not the chat page). */
async function startApprovalRun(page: Page): Promise<{ conversation: string; run: string }> {
  const conversation = (await call(page, "POST", "/api/conversations", {})).id as string;
  const sent = await call(page, "POST", `/api/conversations/${conversation}/messages`, {
    content: "Notu oluştur ve sil",
  });
  return { conversation, run: sent.run.id as string };
}

async function approveAll(page: Page) {
  for (const a of await call(page, "GET", "/api/approvals?status=pending")) {
    await call(page, "POST", `/api/approvals/${a.id}/approve`);
  }
}

const status = (page: Page) => page.getByTestId("companion-status");

async function connected(page: Page) {
  await expect(status(page)).not.toHaveAttribute("data-state", /reconnecting|offline/);
}

test.describe.serial("companion character", () => {
  test("an approval shows within 1 s, and its bubble opens the run", async ({ page }) => {
    await login(page);
    await connected(page);
    // Record (in the page) when the header first shows the approval state.
    await page.evaluate(`(() => {
      const el = document.querySelector('[data-testid="companion-status"]');
      window.waitingAt = null;
      new MutationObserver(() => {
        if (window.waitingAt === null && el.getAttribute("data-state") === "waiting_approval") {
          window.waitingAt = Date.now();
        }
      }).observe(el, { attributes: true });
    })()`);

    const { conversation, run } = await startApprovalRun(page);
    await expect(status(page)).toHaveAttribute("data-state", "waiting_approval");
    const shownAt = (await page.evaluate("window.waitingAt")) as number | null;
    const details = await call(page, "GET", `/api/runs/${run}`);
    const createdAt = Date.parse(details.approvals[0].created_at);
    const latency = (shownAt ?? Number.NaN) - createdAt;
    console.log(`approval-latency-ms ${latency}`);
    test.info().annotations.push({ type: "approval-latency-ms", description: String(latency) });
    expect(latency).toBeLessThan(1000);

    const bubble = page.getByTestId("companion-bubble");
    await expect(bubble).toHaveAttribute("data-kind", "approval");
    await expect(bubble).toContainText("onayına ihtiyacım var");
    await status(page).click();
    const panel = page.getByRole("dialog", { name: "Şu an" });
    await expect(panel).toContainText("Onayını bekleyen: 1");
    await page.keyboard.press("Escape");

    await page.getByTestId("companion-bubble").getByRole("button").first().click();
    await expect(page).toHaveURL(new RegExp(`/chat\\?c=${conversation}`));
    await page
      .getByRole("group", { name: "Onay gerekiyor" })
      .getByRole("button", { name: "Onayla" })
      .click();
    await expect(page.getByText("Tamam, işlem tamamlandı.")).toBeVisible();
    await expect(status(page)).not.toHaveAttribute("data-state", "waiting_approval");
  });

  test("a dropped stream shows reconnecting, then offline, and resumes without losing events", async ({
    page,
    context,
  }) => {
    test.setTimeout(90_000);
    await login(page);
    await connected(page);
    // The browser's offline event drops the stream at once; retries then fail.
    await context.setOffline(true);
    await expect(status(page)).toHaveAttribute("data-state", "reconnecting", { timeout: 5_000 });
    await expect(status(page)).toHaveAttribute("data-state", "offline", { timeout: 20_000 });

    // Something happens while the browser is away: the approval event is missed.
    await startApprovalRun(page);
    await expect
      .poll(async () => (await call(page, "GET", "/api/approvals?status=pending")).length)
      .toBe(1);

    await context.setOffline(false);
    await expect(status(page)).toHaveAttribute("data-state", "waiting_approval", {
      timeout: 40_000,
    });
    // The missed event is replayed after the reconnect, so its bubble still appears.
    await expect(page.getByTestId("companion-bubble")).toHaveAttribute("data-kind", "approval");
    await approveAll(page);
    await expect(status(page)).not.toHaveAttribute("data-state", "waiting_approval");
  });

  test("quiet hours keep the character honest but silence the bubbles", async ({ page }) => {
    await login(page);
    await connected(page);
    const me = await call(page, "GET", "/api/auth/me");
    const settings = await call(page, "GET", "/api/proactive/settings");
    const hhmm = (offsetMinutes: number) =>
      new Intl.DateTimeFormat("en-GB", {
        timeZone: me.timezone,
        hour: "2-digit",
        minute: "2-digit",
        hourCycle: "h23",
      }).format(new Date(Date.now() + offsetMinutes * 60_000));
    await call(page, "PUT", "/api/proactive/settings", {
      ...settings,
      quiet_hours_start: hhmm(-60),
      quiet_hours_end: hhmm(60),
    });
    try {
      await page.reload();
      await connected(page);
      await startApprovalRun(page);
      await expect(status(page)).toHaveAttribute("data-state", "waiting_approval");
      await page.waitForTimeout(1500);
      await expect(page.getByTestId("companion-bubble")).toHaveCount(0);
    } finally {
      await approveAll(page);
      await call(page, "PUT", "/api/proactive/settings", settings);
    }
  });

  test("personality and character settings are saved; the preview follows", async ({ page }) => {
    await login(page);
    await page.goto("/assistant");
    await page.getByLabel("Hazır kişilik").selectOption({ label: "Araştırma asistanı" });
    await expect(page.getByLabel("Üslup")).toHaveValue("research");
    await expect(page.getByLabel("Hitap")).toHaveValue("siz");
    await page.getByRole("button", { name: "Kişiliği kaydet" }).click();

    const preview = page.getByTestId("character-preview").locator("svg");
    await expect(preview).toHaveAttribute("data-hair", "buns");
    await page.getByLabel("Saç biçimi").selectOption("braids");
    await expect(preview).toHaveAttribute("data-hair", "braids");
    await page.getByLabel("Önizleme durumu").selectOption("waiting_approval");
    await expect(preview).toHaveAttribute("data-tone", "approval");
    await page.getByRole("button", { name: "Karakteri kaydet" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Kaydedildi" }).first()).toBeVisible();

    await page.reload();
    await expect(page.getByLabel("Üslup")).toHaveValue("research");
    await expect(status(page).locator("svg")).toHaveAttribute("data-hair", "braids");
    const saved = await call(page, "GET", "/api/profile/personality");
    expect(saved).toMatchObject({ style: "research", formality: "siz" });
  });
});

// Idle cost of the character (C1 acceptance: measured and reported, not a hard limit).
test("idle CPU with the character on and off", async ({ page }) => {
  test.setTimeout(180_000);
  const seconds = Number(process.env.SIMAI_E2E_IDLE_SECONDS ?? "20");
  await login(page);
  await connected(page);
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Performance.enable");
  const sample = async () => {
    const { metrics } = await cdp.send("Performance.getMetrics");
    const get = (n: string) => metrics.find((m) => m.name === n)?.value ?? 0;
    return { task: get("TaskDuration"), script: get("ScriptDuration"), layout: get("LayoutCount") };
  };
  const measure = async () => {
    const a = await sample();
    await page.waitForTimeout(seconds * 1000);
    const b = await sample();
    return {
      cpuPercent: Number((((b.task - a.task) / seconds) * 100).toFixed(2)),
      scriptMs: Math.round((b.script - a.script) * 1000),
      layouts: b.layout - a.layout,
    };
  };
  const on = await measure();
  const settings = await call(page, "GET", "/api/profile/character");
  await call(page, "PUT", "/api/profile/character", { ...settings, animation: "off" });
  await page.reload();
  await connected(page);
  const off = await measure();
  await call(page, "PUT", "/api/profile/character", settings);
  const report = { seconds, on, off };
  console.log(`idle-cpu ${JSON.stringify(report)}`);
  test.info().annotations.push({ type: "idle-cpu", description: JSON.stringify(report) });
  expect(on.cpuPercent).toBeLessThan(5);
});
