import { expect, test, type Page } from "@playwright/test";

// Web Push end to end against a local fake push service (backend/tests/support/push_stub.py).
// Headless Chromium cannot reach a real push service, so PushManager is replaced by an
// init script that returns a subscription created by the fake; everything after that is
// real: the API stores it, encrypts and signs the message, and the fake decrypts it.
const EMAIL = "owner@example.com";
const PASSWORD = "e2e correct horse battery";
const PUSH = process.env.SIMAI_E2E_PUSH_URL ?? "http://localhost:18436";

interface Received {
  received: { endpoint: string; payload: { id: string; title: string; link: string } }[];
  rejected: string[];
}

async function login(page: Page) {
  await page.goto("/login");
  await page.getByLabel("E-posta").fill(EMAIL);
  await page.getByLabel("Parola").fill(PASSWORD);
  await page.getByRole("button", { name: "Giriş yap" }).click();
  await expect(page.getByRole("heading", { name: "Bugün" })).toBeVisible();
}

test("owner turns on notifications for this browser and receives a test push", async ({
  page,
  request,
}) => {
  const subscription = (await (await request.get(`${PUSH}/push/new`)).json()) as {
    endpoint: string;
  };
  await page.addInitScript((sub) => {
    // Runs in the page; typed loosely because e2e/ compiles without DOM types.
    const g = globalThis as unknown as {
      Notification: { requestPermission: () => Promise<string> };
      PushManager: {
        prototype: { getSubscription: () => Promise<unknown>; subscribe: () => Promise<unknown> };
      };
    };
    let permission = "default";
    Object.defineProperty(g.Notification, "permission", { get: () => permission });
    g.Notification.requestPermission = async () => {
      permission = "granted";
      return permission;
    };
    let current: unknown = null;
    const fake = {
      endpoint: sub.endpoint,
      options: { applicationServerKey: null },
      toJSON: () => sub,
      unsubscribe: async () => {
        current = null;
        return true;
      },
    };
    g.PushManager.prototype.getSubscription = async () => current;
    g.PushManager.prototype.subscribe = async () => {
      current = fake;
      return fake;
    };
  }, subscription);

  await login(page);
  await page.goto("/notifications");
  const card = page.getByRole("region", { name: "Bu cihazda bildirim" });
  await expect(card).toContainText("yalnızca başlık ve bağlantı olur");
  await card.getByRole("button", { name: "Bildirimleri aç" }).click();
  const devices = card.getByRole("list", { name: "Bildirim alan cihazlar" });
  await expect(devices.getByRole("listitem")).toHaveCount(1);
  await expect(devices).toContainText("henüz bildirim gitmedi");

  await card.getByRole("button", { name: "Test bildirimi gönder" }).click();
  await expect(card.getByRole("status")).toHaveText("Test bildirimi gönderildi.");
  const inbox = (await (await request.get(`${PUSH}/push/received`)).json()) as Received;
  expect(inbox.rejected).toEqual([]);
  const mine = inbox.received.filter((m) => m.endpoint === subscription.endpoint);
  expect(mine).toHaveLength(1);
  expect(mine[0]?.payload.title).toBe("SimAI bildirimleri bu cihazda açık.");
  expect(mine[0]?.payload.link).toBe("/notifications");
  await expect(devices).toContainText("son bildirim");

  await card.getByRole("button", { name: "Kapat" }).click();
  await expect(card.getByRole("button", { name: "Bildirimleri aç" })).toBeVisible();
  await expect(devices).toHaveCount(0);
});
