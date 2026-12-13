import { expect, test, type Page } from "@playwright/test";

const EMAIL = "owner@example.com";
const PASSWORD = "e2e correct horse battery";

function collectCspViolations(page: Page): string[] {
  const violations: string[] = [];
  page.on("console", (msg) => {
    if (/content security policy/i.test(msg.text())) violations.push(msg.text());
  });
  return violations;
}

test.describe.serial("first-run setup, login and logout", () => {
  test("setup is required and rejects a wrong code", async ({ page }) => {
    await page.goto("/");
    await expect(page).toHaveURL(/\/setup$/);
    await page.getByLabel("Kurulum kodu").fill("AAAA-BBBB-CCCC-DDDD");
    await page.getByLabel("E-posta").fill(EMAIL);
    await page.getByLabel("Parola").fill(PASSWORD);
    await page.getByRole("button", { name: "Hesabı oluştur" }).click();
    await expect(page.getByRole("alert")).toContainText("geçersiz");
  });

  test("owner account can be created with the setup code", async ({ page, context }) => {
    const code = process.env.SIMAI_SETUP_CODE;
    test.skip(!code, "SIMAI_SETUP_CODE not provided (run via scripts/e2e.sh)");
    const csp = collectCspViolations(page);
    await page.goto("/setup");
    await page.getByLabel("Kurulum kodu").fill(code ?? "");
    await page.getByLabel("E-posta").fill(EMAIL);
    await page.getByLabel("Parola").fill(PASSWORD);
    await page.getByRole("button", { name: "Hesabı oluştur" }).click();
    await expect(page).toHaveURL(/\/$/);
    await expect(page.getByRole("heading", { name: "Bugün" })).toBeVisible();
    await expect(page.getByText(EMAIL)).toBeVisible();

    const cookies = await context.cookies();
    const session = cookies.find((c) => c.name.endsWith("simai_session"));
    expect(session?.httpOnly).toBe(true);
    expect(session?.sameSite).toBe("Lax");
    expect(csp).toEqual([]);
  });

  test("setup page is closed after setup", async ({ page }) => {
    await page.goto("/setup");
    await expect(page).toHaveURL(/\/login$/);
  });

  test("login, reload, language switch and logout", async ({ page }) => {
    await page.goto("/");
    await expect(page).toHaveURL(/\/login$/);

    await page.getByLabel("E-posta").fill(EMAIL);
    await page.getByLabel("Parola").fill("wrong password here");
    await page.getByRole("button", { name: "Giriş yap" }).click();
    await expect(page.getByRole("alert")).toContainText("hatalı");

    await page.getByLabel("Parola").fill(PASSWORD);
    await page.getByRole("button", { name: "Giriş yap" }).click();
    await expect(page.getByRole("heading", { name: "Bugün" })).toBeVisible();

    await page.reload();
    await expect(page.getByRole("heading", { name: "Bugün" })).toBeVisible();

    await page.getByLabel("Dil").selectOption("en");
    await expect(page.getByRole("heading", { name: "Today" })).toBeVisible();

    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/\/login$/);
    await page.goto("/");
    await expect(page).toHaveURL(/\/login$/);
  });
});
