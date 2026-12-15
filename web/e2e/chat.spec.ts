import { expect, test, type Page } from "@playwright/test";

// Runs after auth.spec.ts (same isolated stack, files run in order with one worker).
// The model is a deterministic local stub (backend/tests/support/llm_stub.py).
const EMAIL = "owner@example.com";
const PASSWORD = "e2e correct horse battery";

async function login(page: Page) {
  await page.goto("/login");
  await page.getByLabel("E-posta").fill(EMAIL);
  await page.getByLabel("Parola").fill(PASSWORD);
  await page.getByRole("button", { name: "Giriş yap" }).click();
  await expect(page.getByRole("heading", { name: "Bugün" })).toBeVisible();
}

test.describe.serial("onboarding, streaming chat and approvals", () => {
  test("onboarding names the assistant and picks the local model", async ({ page }) => {
    const csp: string[] = [];
    page.on("console", (m) => {
      if (/content security policy/i.test(m.text())) csp.push(m.text());
    });
    await login(page);
    await page.goto("/chat");
    await expect(page).toHaveURL(/\/assistant$/);
    await page.getByLabel("Asistanın adı").fill("Nova");
    await page.getByLabel("Model").selectOption("openai_compat:qwen3.5:4b");
    await page.getByRole("button", { name: "Kaydet" }).click();
    await expect(page).toHaveURL(/\/chat/);
    expect(csp).toEqual([]);
  });

  test("a message streams a reply over SSE", async ({ page }) => {
    await login(page);
    await page.goto("/chat");
    await page.getByRole("button", { name: "Yeni sohbet" }).click();
    await page.getByLabel("Mesajını yaz…").fill("Merhaba");
    await page.getByLabel("Mesajını yaz…").press("Enter");
    await expect(page.getByText("Merhaba, bu bir test yanıtıdır.")).toBeVisible();
    // After reload the reply comes from the database.
    await page.reload();
    await expect(page.getByText("Merhaba, bu bir test yanıtıdır.")).toBeVisible();
  });

  test("a destructive tool waits for approval; reject and approve both work", async ({ page }) => {
    await login(page);
    await page.goto("/chat");
    await page.getByRole("button", { name: "Yeni sohbet" }).click();
    const composer = page.getByLabel("Mesajını yaz…");

    await composer.fill("Notu oluştur ve sil");
    await composer.press("Enter");
    const card = page.getByRole("group", { name: "Onay gerekiyor" });
    await expect(card).toBeVisible();
    await expect(card).toContainText("notes_delete");
    await expect(card).toContainText("E2E notu");
    await card.getByRole("button", { name: "Reddet" }).click();
    await expect(page.getByText("İşlem yapılmadı.")).toBeVisible();
    await expect(card).toBeHidden();

    // The composer is disabled until the previous run has finished.
    await expect(page.getByRole("button", { name: "Durdur" })).toBeHidden();
    await composer.fill("Bir not daha oluştur ve sil");
    const send = page.getByRole("button", { name: "Gönder" });
    await expect(send).toBeEnabled();
    await send.click();
    await expect(card).toBeVisible();
    await card.getByRole("button", { name: "Onayla" }).click();
    await expect(page.getByText("Tamam, işlem tamamlandı.")).toBeVisible();
  });

  test("activity shows usage and a verified audit chain", async ({ page }) => {
    await login(page);
    await page.goto("/activity");
    await expect(page.getByRole("heading", { name: "Etkinlik" })).toBeVisible();
    await expect(page.getByText("openai_compat:qwen3.5:4b").first()).toBeVisible();
    // Cost report: 30 daily bars, the split by kind and a CSV export.
    await expect(page.getByTestId("cost-bars").locator("li")).toHaveCount(30);
    await expect(page.getByTestId("cost-kinds").getByText("Sohbet", { exact: true })).toBeVisible();
    const download = page.waitForEvent("download");
    await page.getByRole("link", { name: "CSV indir" }).click();
    const csv = await (await download).createReadStream();
    let text = "";
    for await (const chunk of csv) text += String(chunk);
    expect(text.split("\n")[0]).toContain(
      "day,calls,errors,input_tokens,output_tokens,cache_read_tokens,cache_write_tokens,cost_usd",
    );
    await page.getByRole("button", { name: "Zinciri doğrula" }).click();
    await expect(page.getByRole("status")).toContainText("Zincir sağlam");
  });
});
