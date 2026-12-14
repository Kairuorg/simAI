import { expect, test, type Page } from "@playwright/test";

// Remote MCP end to end against a local fake MCP server (backend/tests/support/mcp_stub.py)
// with synthetic tools. Cleans up after itself.
const EMAIL = "owner@example.com";
const PASSWORD = "e2e correct horse battery";
const PORT = process.env.SIMAI_E2E_MCP_PORT ?? "18438";
const SERVER = `http://host.docker.internal:${PORT}/mcp`;

async function login(page: Page) {
  await page.goto("/login");
  await page.getByLabel("E-posta").fill(EMAIL);
  await page.getByLabel("Parola").fill(PASSWORD);
  await page.getByRole("button", { name: "Giriş yap" }).click();
  await expect(page.getByRole("heading", { name: "Bugün" })).toBeVisible();
}

test("owner adds an MCP server, reviews its tools and turns one on", async ({ page }) => {
  await login(page);
  await page.getByRole("link", { name: "Bağlantılar" }).click();
  await page.getByRole("link", { name: "MCP sunucularını yönet" }).click();
  await expect(page.getByRole("heading", { name: "Uzak araçlar (MCP)" })).toBeVisible();
  await expect(page.getByText("Henüz MCP sunucusu yok.")).toBeVisible();

  // The SSRF guard refuses local/private addresses (cloud metadata here).
  await page.getByLabel("Ad", { exact: true }).fill("Demo");
  const url = page.getByLabel("Sunucu adresi");
  await url.fill("http://169.254.169.254/mcp");
  await page.getByRole("button", { name: "Ekle ve araçları listele" }).click();
  await expect(page.getByRole("alert")).toContainText("güvenlik nedeniyle engellendi");

  await url.fill(SERVER);
  await page.getByRole("button", { name: "Ekle ve araçları listele" }).click();
  const tools = page.getByRole("list", { name: "Demo araçları" });
  await expect(tools.getByRole("listitem")).toHaveCount(4);
  await expect(page.getByText("protokol 2026-07-28")).toBeVisible();

  // Nothing is on before the owner reviews it; unsupported schemas cannot be enabled.
  const fancy = tools.getByRole("listitem", { name: "fancy" });
  await expect(fancy.getByTestId("mcp-tool-status")).toHaveText("desteklenmiyor");
  await expect(fancy.getByRole("button")).toHaveCount(0);
  const price = tools.getByRole("listitem", { name: "lookup_price" });
  await expect(price.getByTestId("mcp-tool-status")).toHaveText("inceleme bekliyor");
  await expect(price.getByLabel("Kategori")).toHaveValue("external_comm");

  await price.getByText("Parametreler").click();
  await expect(price.locator("pre")).toContainText('"required"');
  await price.getByLabel("Kategori").selectOption("read_only");
  await price.getByRole("button", { name: "Aç" }).click();
  await expect(price.getByTestId("mcp-tool-status")).toHaveText("açık");
  await expect(price).toContainText("Salt okuma");

  await price.getByRole("button", { name: "Kapat" }).click();
  await expect(price.getByTestId("mcp-tool-status")).toHaveText("kapalı");

  await page.getByRole("button", { name: "Kaldır" }).click();
  await expect(page.getByText("Henüz MCP sunucusu yok.")).toBeVisible();
});
