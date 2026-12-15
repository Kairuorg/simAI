import { createHmac } from "node:crypto";
import { expect, test, type CDPSession, type Page } from "@playwright/test";

// Phase 7.2: second factors end to end. TOTP codes are computed here from the secret
// the page shows; passkeys use Chromium's virtual WebAuthn authenticator (CDP), so a
// real browser creates and signs the credentials. Runs after chat.spec.ts; at the end
// the account is back to password-only for the specs that follow.
const EMAIL = "owner@example.com";
const PASSWORD = "e2e correct horse battery";

function base32(text: string): Buffer {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const c of text.replace(/=+$/, "")) bits += alphabet.indexOf(c).toString(2).padStart(5, "0");
  const bytes = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) bytes.push(parseInt(bits.slice(i, i + 8), 2));
  return Buffer.from(bytes);
}

/** RFC 6238 (SHA-1, 6 digits, 30 s); ``offset`` steps from now. */
function totp(secret: string, offset = 0): string {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30_000) + offset));
  const mac = createHmac("sha1", base32(secret)).update(counter).digest();
  const start = (mac.at(-1) ?? 0) & 0xf;
  return String((mac.readUInt32BE(start) & 0x7fffffff) % 1_000_000).padStart(6, "0");
}

async function passwordStep(page: Page) {
  await page.goto("/login");
  await page.getByLabel("E-posta").fill(EMAIL);
  await page.getByLabel("Parola").fill(PASSWORD);
  await page.getByRole("button", { name: "Giriş yap" }).click();
}

const today = (page: Page) => expect(page.getByRole("heading", { name: "Bugün" })).toBeVisible();

async function logout(page: Page) {
  await page.getByRole("button", { name: "Çıkış yap" }).first().click();
  await expect(page).toHaveURL(/\/login/);
}

async function virtualAuthenticator(page: Page): Promise<CDPSession> {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("WebAuthn.enable");
  await cdp.send("WebAuthn.addVirtualAuthenticator", {
    options: {
      protocol: "ctap2",
      transport: "internal",
      hasResidentKey: true,
      hasUserVerification: true,
      isUserVerified: true,
      automaticPresenceSimulation: true,
    },
  });
  return cdp;
}

test.describe.serial("second factors", () => {
  test("TOTP, recovery code and passkey sign-in; passkey-bound approvals", async ({ page }) => {
    test.setTimeout(120_000);
    await virtualAuthenticator(page);
    await passwordStep(page);
    await today(page);

    // TOTP: scan (read the key), confirm, keep the recovery codes.
    await page.getByRole("link", { name: "Güvenlik" }).click();
    const totpSection = page.getByRole("region", { name: "Doğrulama uygulaması" });
    await totpSection.getByRole("button", { name: "Kur" }).click();
    await expect(totpSection.getByRole("img", { name: /QR kod/ })).toBeVisible();
    const secret = ((await page.getByTestId("totp-secret").textContent()) ?? "").trim();
    await totpSection.getByLabel("Doğrulama kodu").fill(totp(secret));
    await totpSection.getByRole("button", { name: "Etkinleştir" }).click();
    await expect(page.getByTestId("totp-state")).toHaveText("Açık");
    const codes = await page.getByTestId("recovery-codes").locator("li").allTextContents();
    expect(codes).toHaveLength(10);
    await page.getByRole("button", { name: "Kaydettim" }).click();

    // Sign in again: password, then the code (the next step: the confirm code is spent).
    await logout(page);
    await passwordStep(page);
    await expect(page.getByRole("heading", { name: "İkinci adım" })).toBeVisible();
    await page.getByLabel("Doğrulama kodu").fill("000000");
    await page.getByRole("button", { name: "Doğrula", exact: true }).click();
    await expect(page.getByText("Kod geçerli değil.")).toBeVisible();
    await page.getByLabel("Doğrulama kodu").fill(totp(secret, 1));
    await page.getByRole("button", { name: "Doğrula", exact: true }).click();
    await today(page);

    // A recovery code works once.
    await logout(page);
    await passwordStep(page);
    await page.getByRole("button", { name: "Kurtarma kodu kullan" }).click();
    await page.getByLabel("Kurtarma kodu").fill(codes[0] ?? "");
    await page.getByRole("button", { name: "Doğrula", exact: true }).click();
    await today(page);

    // Add a passkey (a real WebAuthn ceremony against the virtual authenticator).
    await page.goto("/security");
    await expect(page.getByTestId("recovery-left")).toHaveText("Kalan kod: 9");
    await page.getByLabel("Passkey adı").fill("E2E anahtarı");
    await page.getByRole("button", { name: "Passkey ekle" }).click();
    await expect(page.getByRole("listitem", { name: "E2E anahtarı" })).toBeVisible();

    // A passkey alone signs in.
    await logout(page);
    await page.getByRole("button", { name: "Passkey ile giriş" }).click();
    await today(page);

    // Risky approvals now need the passkey too (bound to the action on the server).
    await page.goto("/security");
    await page.getByLabel(/riskli işlemleri onaylarken passkey iste/).click();
    await expect(page.getByLabel(/riskli işlemleri onaylarken passkey iste/)).toBeChecked();
    await page.goto("/chat");
    await page.getByRole("button", { name: "Yeni sohbet" }).click();
    const composer = page.getByLabel("Mesajını yaz…");
    await composer.fill("Notu oluştur ve sil");
    await composer.press("Enter");
    const card = page.getByRole("group", { name: "Onay gerekiyor" });
    await expect(card).toBeVisible({ timeout: 15_000 });
    await card.getByRole("button", { name: "Onayla" }).click();
    await expect(page.getByText("Tamam, işlem tamamlandı.").last()).toBeVisible();

    // Back to password-only for the specs that follow (fresh sign-in: step-up is recent).
    await page.goto("/security");
    await page.getByLabel(/riskli işlemleri onaylarken passkey iste/).click();
    await expect(page.getByLabel(/riskli işlemleri onaylarken passkey iste/)).not.toBeChecked();
    await page
      .getByRole("listitem", { name: "E2E anahtarı" })
      .getByRole("button", { name: "Kaldır" })
      .click();
    await expect(page.getByText("Henüz passkey yok.")).toBeVisible();
    await page
      .getByRole("region", { name: "Doğrulama uygulaması" })
      .getByRole("button", { name: "Kapat" })
      .click();
    await expect(page.getByTestId("totp-state")).toHaveText("Kapalı");
    await logout(page);
    await passwordStep(page);
    await today(page);
  });
});
