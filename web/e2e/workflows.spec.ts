import { expect, test, type Page } from "@playwright/test";

// Runs last (after proactive.spec.ts). Google is a local fake with two synthetic events
// today (09:00 "Ekip toplantısı", 14:00 "Müşteri görüşmesi") and two synthetic sent
// quotes (one unanswered: "Web sitesi teklif"); the model is the stub.
const EMAIL = "owner@example.com";
const PASSWORD = "e2e correct horse battery";

async function login(page: Page) {
  await page.goto("/login");
  await page.getByLabel("E-posta").fill(EMAIL);
  await page.getByLabel("Parola").fill(PASSWORD);
  await page.getByRole("button", { name: "Giriş yap" }).click();
  await expect(page.getByRole("heading", { name: "Bugün" })).toBeVisible();
}

test.describe.serial("Google workflows: connect, brief, follow up, disconnect", () => {
  test("owner connects Google Calendar through the consent flow", async ({ page }) => {
    await login(page);
    await expect(page.getByText("Henüz bir günlük özet yok.")).toBeVisible();
    await page.getByRole("link", { name: "Bağlantılar" }).click();
    const card = page.getByRole("group", { name: "Google", exact: true });
    await expect(card).toContainText("Açıklamalar ve katılımcılar alınmaz.");
    await expect(card.getByRole("checkbox", { name: /Google Takvim/ })).toBeChecked();
    await expect(card.getByRole("checkbox", { name: /Gmail/ })).not.toBeChecked();
    await card.getByRole("button", { name: "Google ile bağlan" }).click();
    // The fake consent screen redirects straight back with a code.
    await expect(page).toHaveURL(/\/integrations\?connected=google$/);
    await expect(page.getByText("Google bağlandı.")).toBeVisible();
    await expect(card.getByTestId("integration-status")).toHaveText("Bağlı");
    await expect(card).toContainText("Hesap: owner@example.com");
    await expect(card).toContainText("✓ Google Takvim");
    await card.getByRole("button", { name: "Bağlantıyı denetle" }).click();
    await expect(card.getByText("Bağlantı çalışıyor.")).toBeVisible();
  });

  test("a daily briefing automation runs and shows on Today", async ({ page }) => {
    await login(page);
    await page.goto("/automations");
    await page.getByLabel("Ad").fill("Günlük brifing");
    await page.getByLabel("Saat").fill("07:30");
    await page.getByLabel("Ne yapılsın?").selectOption("workflow");
    await expect(page.getByLabel("Görev")).toBeHidden();
    await page.getByRole("button", { name: "Oluştur" }).click();
    const row = page.getByRole("listitem", { name: "Günlük brifing" });
    await expect(row).toContainText("Günlük özet (takvim + hedefler)");
    await row.getByRole("button", { name: "Şimdi çalıştır" }).click();
    await expect(row.getByText("Başlatıldı")).toBeVisible();

    await expect(async () => {
      await page.goto("/");
      await expect(page.getByTestId("latest-briefing")).toBeVisible({ timeout: 1_000 });
    }).toPass({ timeout: 30_000 });
    const briefing = page.getByTestId("latest-briefing");
    await expect(briefing).toContainText(/^Günlük brifing · /);
    await expect(briefing).toContainText("Bugün iki görüşmen var.");
    await expect(briefing).toContainText("• 09:00–09:30 Ekip toplantısı — Gündemi hazırla.");
    await expect(briefing).toContainText("• 14:00–15:00 Müşteri görüşmesi (Ofis)");
    await expect(briefing).toContainText("Öneri: 14:00 öncesi notlarını gözden geçir.");

    await page.goto("/notifications");
    await expect(
      page.getByRole("listitem").filter({ hasText: "Günlük özet" }).first(),
    ).toContainText("Ekip toplantısı");
  });

  test("owner adds Gmail, reviews unanswered quotes and gets a draft only", async ({ page }) => {
    await login(page);
    await page.goto("/integrations");
    const card = page.getByRole("group", { name: "Google", exact: true });
    await card.getByRole("button", { name: "Gmail iznini ekle" }).click();
    await expect(page).toHaveURL(/\/integrations\?connected=google$/);
    await expect(card).toContainText("✓ Gmail");
    await expect(card.getByRole("button", { name: "Gmail iznini ekle" })).toBeHidden();

    // Everything happens on one page: set up, check, review, edit, send in Gmail.
    await page.getByRole("link", { name: "Teklif takibi" }).click();
    await expect(page.getByRole("heading", { name: "Teklif takibini kur" })).toBeVisible();
    await expect(page.getByLabel("Konu anahtar kelimeleri")).toHaveValue(/teklif/);
    await page.getByRole("button", { name: "Teklif takibini başlat" }).click();
    await page.getByRole("button", { name: "Şimdi kontrol et" }).click();

    // Only the unanswered quote waits for review; nothing reached the model yet.
    const review = page.getByRole("group", { name: "Öğeler" });
    await expect(review).toBeVisible({ timeout: 30_000 });
    await expect(review.getByRole("checkbox")).toHaveCount(1);
    await expect(review).toContainText("Web sitesi teklif");
    await expect(review).toContainText("musteri@example.com");
    await expect(review).toContainText("iş günüdür yanıt yok");
    await page.getByRole("button", { name: "Seçilenler için taslak hazırla (1)" }).click();

    // The draft appears without a reload.
    const item = page.getByRole("listitem", { name: "Web sitesi teklif" });
    await expect(item.getByTestId("followup-status")).toHaveText("Taslak hazır", {
      timeout: 30_000,
    });
    const draft = item.getByTestId("followup-draft");
    await expect(draft).toHaveValue(/12\.500 TL/);
    await expect(item).toContainText("Asistan yazdı; göndermeden önce oku.");
    await expect(page.getByTestId("followup-progress")).toContainText("1 yanıtsız teklif");

    // The owner edits the draft; it is saved when the field loses focus.
    await draft.fill("Merhaba,\n\n12.500 TL tutarındaki teklifimizle ilgili sorunuz var mı?");
    await item.getByLabel("Taslak konusu").click();
    await expect(item).toContainText("kaydedildi");
    await page.reload();
    await expect(item.getByTestId("followup-draft")).toHaveValue(/sorunuz var mı\?/);

    // "Send in Gmail" opens Gmail's compose window filled in (blocked here: no network).
    const send = item.getByRole("link", { name: "Gmail'de gönder" });
    const href = (await send.getAttribute("href")) ?? "";
    expect(href).toContain("https://mail.google.com/mail/?authuser=owner%40example.com&view=cm");
    expect(href).toContain("to=musteri%40example.com");
    expect(decodeURIComponent(href)).toContain("sorunuz var mı?");
    await page.context().route("https://mail.google.com/**", (route) => route.abort());
    const popup = page.waitForEvent("popup");
    await send.click();
    await (await popup).close();
    await item.getByRole("button", { name: "Evet, gönderdim" }).click();
    await expect(page.getByText("Bekleyen takip taslağı yok.")).toBeVisible();
    await page.getByLabel("Kapananları da göster").check();
    await expect(item.getByTestId("followup-status")).toHaveText("Tamamlandı");
  });

  test("owner disconnects Google", async ({ page }) => {
    await login(page);
    await page.goto("/integrations");
    const card = page.getByRole("group", { name: "Google", exact: true });
    await card.getByRole("button", { name: "Bağlantıyı kes" }).click();
    await expect(card.getByRole("button", { name: "Google ile bağlan" })).toBeVisible();
  });
});
