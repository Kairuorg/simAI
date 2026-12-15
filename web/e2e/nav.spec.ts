import { expect, test } from "@playwright/test";

// Navigation on a phone-sized screen: the sidebar becomes a drawer.
const EMAIL = "owner@example.com";
const PASSWORD = "e2e correct horse battery";

test.use({ viewport: { width: 390, height: 844 } });

test("mobile menu opens as a drawer, navigates and closes", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("E-posta").fill(EMAIL);
  await page.getByLabel("Parola").fill(PASSWORD);
  await page.getByRole("button", { name: "Giriş yap" }).click();
  await expect(page.getByRole("heading", { name: "Bugün" })).toBeVisible();

  // The character stays in the phone header, next to the bell.
  await expect(page.getByTestId("companion-status")).toBeVisible();

  // The desktop sidebar is hidden; only the menu button is shown.
  await expect(page.getByRole("link", { name: "Kaynaklar" })).toHaveCount(0);
  const open = page.getByRole("button", { name: "Menüyü aç" });
  await open.click();
  const drawer = page.getByRole("dialog", { name: "Menü" });
  await expect(drawer).toBeVisible();
  await expect(open).toHaveAttribute("aria-expanded", "true");

  await drawer.getByRole("link", { name: "Kaynaklar" }).click();
  await expect(page.getByRole("heading", { name: "Kaynaklar" })).toBeVisible();
  await expect(drawer).toHaveCount(0);

  await open.click();
  await expect(drawer.getByRole("link", { name: "Kaynaklar" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await page.keyboard.press("Escape");
  await expect(drawer).toHaveCount(0);
});
