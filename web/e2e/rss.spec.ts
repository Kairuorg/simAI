import { expect, test, type Page } from "@playwright/test";

// RSS end to end against a local fake feed host (backend/tests/support/feed_stub.py) with
// synthetic items. Runs before workflows.spec.ts and cleans up after itself.
const EMAIL = "owner@example.com";
const PASSWORD = "e2e correct horse battery";
const PORT = process.env.SIMAI_E2E_FEED_PORT ?? "18437";
const FEED = `http://host.docker.internal:${PORT}/feed/haberler.xml`;

async function login(page: Page) {
  await page.goto("/login");
  await page.getByLabel("E-posta").fill(EMAIL);
  await page.getByLabel("Parola").fill(PASSWORD);
  await page.getByRole("button", { name: "Giriş yap" }).click();
  await expect(page.getByRole("heading", { name: "Bugün" })).toBeVisible();
}

test("owner follows a feed, gets a title alert for a new item, and removes it", async ({
  page,
  request,
}) => {
  await login(page);
  await page.getByRole("link", { name: "Kaynaklar" }).click();
  await expect(page.getByText("Henüz kaynak yok.")).toBeVisible();

  // The SSRF guard refuses local/private addresses (cloud metadata here).
  const url = page.getByLabel("Besleme adresi (RSS veya Atom)");
  await url.fill("http://169.254.169.254/latest/meta-data/");
  await page.getByRole("button", { name: "Ekle" }).click();
  await expect(page.getByRole("alert")).toContainText("güvenlik nedeniyle engellendi");

  await url.fill(FEED);
  await page.getByLabel("Kontrol sıklığı").selectOption("15");
  await page.getByRole("button", { name: "Ekle" }).click();
  const feed = page.getByRole("listitem", { name: "Örnek kaynak haberler" });
  await expect(feed.getByTestId("feed-status")).toContainText("3 öğe");
  const recent = page.getByRole("list", { name: "Son öğeler" });
  await expect(recent.getByRole("listitem")).toHaveCount(3);
  await expect(recent).toContainText("Sentetik özet 0"); // HTML stripped

  await feed.getByLabel("Anahtar kelime").fill("fiyat");
  await feed.getByRole("button", { name: "Uyarı ekle" }).click();
  await expect(feed.getByRole("list", { name: "Başlık uyarıları" })).toContainText("fiyat");

  // A new item appears in the feed; the owner asks for a check now.
  const added = await request.post(
    `http://localhost:${PORT}/feed/haberler/add?title=${encodeURIComponent("Çelik FİYAT listesi")}`,
  );
  expect(added.status()).toBe(204);
  await feed.getByRole("button", { name: "Şimdi kontrol et" }).click();
  await expect(feed.getByRole("status")).toHaveText("Kontrol sıraya alındı.");
  await expect(async () => {
    await page.goto("/notifications");
    await expect(page.getByText("Örnek kaynak haberler: Çelik FİYAT listesi")).toBeVisible({
      timeout: 1000,
    });
  }).toPass({ timeout: 20_000 });

  await page.goto("/feeds");
  await page.getByRole("button", { name: "fiyat uyarısını kaldır" }).click();
  await expect(page.getByRole("list", { name: "Başlık uyarıları" })).toHaveCount(0);
  await page
    .getByRole("listitem", { name: "Örnek kaynak haberler" })
    .getByRole("button", { name: "Kaldır" })
    .click();
  await expect(page.getByText("Henüz kaynak yok.")).toBeVisible();
});
