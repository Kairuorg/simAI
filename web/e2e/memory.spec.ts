import { expect, test, type Page } from "@playwright/test";

// Runs after chat.spec.ts (onboarding done; local stub model with stub embeddings).
const EMAIL = "owner@example.com";
const PASSWORD = "e2e correct horse battery";

async function login(page: Page) {
  await page.goto("/login");
  await page.getByLabel("E-posta").fill(EMAIL);
  await page.getByLabel("Parola").fill(PASSWORD);
  await page.getByRole("button", { name: "Giriş yap" }).click();
  await expect(page.getByRole("heading", { name: "Bugün" })).toBeVisible();
}

async function say(page: Page, text: string) {
  await page.goto("/chat");
  await page.getByRole("button", { name: "Yeni sohbet" }).click();
  await page.getByLabel("Mesajını yaz…").fill(text);
  await page.getByLabel("Mesajını yaz…").press("Enter");
}

test.describe.serial("memory: propose, approve, use, search, delete, export", () => {
  test("the assistant proposes a memory and the owner approves it", async ({ page }) => {
    await login(page);
    await say(page, "Bunu hatırla: kahveyi sütsüz içerim");
    await expect(page.getByText("Not ettim; onayını bekliyor.")).toBeVisible();
    await page.getByRole("link", { name: "Hafızada incele" }).click();
    await expect(page).toHaveURL(/\/memory$/);

    const pending = page.getByTestId("pending-memory");
    await expect(pending).toContainText("Kahveyi sütsüz içerim.");
    await expect(pending).toContainText("asistanın önerisi");
    await pending.getByRole("button", { name: "Onayla" }).click();
    await expect(pending).toBeHidden();
    await expect(
      page.getByTestId("memory-item").filter({ hasText: "Kahveyi sütsüz" }),
    ).toBeVisible();
  });

  test("owner adds a memory and searches", async ({ page }) => {
    await login(page);
    await page.goto("/memory");
    await page.getByLabel("İçerik").fill("Toplantıları sabah 10'dan sonra koy.");
    await page.locator("#memory-type").selectOption("procedural");
    await page.getByRole("button", { name: "Kaydet" }).click();
    await expect(page.getByTestId("memory-item")).toHaveCount(2);

    await page.getByRole("textbox", { name: "Hafızada ara" }).fill("toplantı");
    await page.getByRole("button", { name: "Hafızada ara" }).click();
    await expect(page.getByTestId("memory-item")).toHaveCount(1);
    await expect(page.getByTestId("memory-item")).toContainText("sabah 10");
  });

  test("approved memories are used as chat context", async ({ page }) => {
    await login(page);
    await say(page, "Kahve önerir misin?");
    await expect(page.getByText("Merhaba, bu bir test yanıtıdır.")).toBeVisible();
    await expect(page.getByRole("link", { name: "1 hafıza kullanıldı" })).toBeVisible();
  });

  test("delete and export", async ({ page }) => {
    await login(page);
    await page.goto("/memory");
    const coffee = page.getByTestId("memory-item").filter({ hasText: "Kahveyi sütsüz" });
    page.once("dialog", (d) => void d.accept());
    await coffee.getByRole("button", { name: "Sil" }).click();
    await expect(coffee).toBeHidden();
    await expect(page.getByTestId("memory-item")).toHaveCount(1);

    const md = await page.request.get("/api/memory/export?format=md");
    expect(md.ok()).toBe(true);
    const text = await md.text();
    expect(text).toContain("Toplantıları sabah 10'dan sonra koy.");
    expect(text).not.toContain("Kahveyi");
  });
});
