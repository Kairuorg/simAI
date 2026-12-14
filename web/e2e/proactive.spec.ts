import { expect, test, type Page } from "@playwright/test";

// Runs after chat.spec.ts (owner exists, onboarding done; local stub model).
// The automation run is executed by the separate worker container.
const EMAIL = "owner@example.com";
const PASSWORD = "e2e correct horse battery";
const REPLY = "Merhaba, bu bir test yanıtıdır.";

async function login(page: Page) {
  await page.goto("/login");
  await page.getByLabel("E-posta").fill(EMAIL);
  await page.getByLabel("Parola").fill(PASSWORD);
  await page.getByRole("button", { name: "Giriş yap" }).click();
  await expect(page.getByRole("heading", { name: "Bugün" })).toBeVisible();
}

test.describe.serial("proactive: autonomy, automations, notifications, goals", () => {
  test("owner sets autonomy and quiet hours", async ({ page }) => {
    await login(page);
    await page.goto("/assistant");
    await expect(page.getByLabel("Otonomi seviyesi")).toHaveValue("informative");
    await page.getByLabel("Otonomi seviyesi").selectOption("suggestive");
    await expect(page.getByText("geri alınabilir yazmalar")).toBeVisible();
    await page.getByLabel("Sessiz saatler").check();
    await page.getByLabel("Başlangıç").fill("23:00");
    await page.getByLabel("Bitiş").fill("06:00");
    await page.getByRole("button", { name: "Kaydet", exact: true }).last().click();
    await expect(page.getByRole("status").last()).toBeVisible();
    await page.reload();
    await expect(page.getByLabel("Otonomi seviyesi")).toHaveValue("suggestive");
    await expect(page.getByLabel("Başlangıç")).toHaveValue("23:00");
    // Back to no quiet hours so the next notification is delivered immediately.
    await page.getByLabel("Sessiz saatler").uncheck();
    await page.getByRole("button", { name: "Kaydet", exact: true }).last().click();
    await expect(page.getByRole("status").last()).toBeVisible();
  });

  test("a scheduled automation runs on the worker and notifies", async ({ page }) => {
    await login(page);
    await page.getByRole("link", { name: "Otomasyonlar", exact: true }).click();
    await expect(page.getByText("Henüz otomasyon yok.")).toBeVisible();
    await page.getByLabel("Ad").fill("Sabah özeti");
    await page.getByLabel("Saat").fill("07:30");
    await page.getByLabel("Günler").selectOption("weekdays");
    await page.getByLabel("Görev").fill("Günün kısa bir özetini çıkar.");
    await page.getByRole("button", { name: "Oluştur" }).click();

    const row = page.getByRole("listitem", { name: "Sabah özeti" });
    await expect(row).toContainText("Hafta içi 07:30");
    await expect(row).toContainText("sonraki:");
    await row.getByRole("button", { name: "Şimdi çalıştır" }).click();
    await expect(row.getByText("Başlatıldı")).toBeVisible();

    // The bell polls every 30 s; the notifications page shows the result directly.
    await expect(async () => {
      await page.goto("/notifications");
      await expect(page.getByText(REPLY)).toBeVisible({ timeout: 1_000 });
    }).toPass({ timeout: 30_000 });
    const item = page.getByRole("listitem", { name: "Sabah özeti" });
    await expect(item).toContainText("Otomasyon sonucu");
    await expect(page.getByTestId("unread-badge")).toHaveText("1");
    await item.getByRole("button", { name: "Okundu" }).click();
    await expect(page.getByTestId("unread-badge")).toBeHidden();

    await page.goto("/automations");
    await row.getByText("Ayrıntılar ve geçmiş").click();
    await expect(row.getByText("Çalıştı", { exact: true })).toBeVisible();
    await row.getByRole("button", { name: "Durdur" }).click();
    await expect(row).toContainText("durduruldu");
  });

  test("owner manages goals and gets a reminder rule", async ({ page }) => {
    await login(page);
    await page.getByRole("link", { name: "Hedefler" }).click();
    await expect(page.getByText("Henüz hedef yok.")).toBeVisible();
    await page.getByLabel("Hedef", { exact: true }).fill("Raporu bitir");
    await page.getByLabel("Son tarih", { exact: true }).fill("2031-05-01T17:00");
    await page.getByRole("button", { name: "Ekle" }).click();
    const goal = page.getByRole("listitem", { name: "Raporu bitir" });
    await expect(goal).toContainText("Son tarih:");
    await expect(goal).toContainText("Aktif");

    await page.goto("/automations");
    await expect(page.getByText("Hedef hatırlatması: Raporu bitir")).toBeVisible();

    await page.goto("/goals");
    await goal.getByRole("button", { name: "Tamamlandı" }).click();
    await expect(goal).toContainText("Yeniden aç");
    await goal.getByRole("button", { name: "Sil" }).click();
    await expect(page.getByText("Henüz hedef yok.")).toBeVisible();
    await page.goto("/automations");
    await expect(page.getByText("Hedef hatırlatması: Raporu bitir")).toBeHidden();
  });
});
