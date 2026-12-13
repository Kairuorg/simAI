import { defineConfig, devices } from "@playwright/test";

// Runs against a live stack. Use scripts/e2e.sh, which starts an isolated
// Compose project, extracts the one-time setup code and tears everything down.
const baseURL = process.env.SIMAI_E2E_BASE_URL ?? "http://localhost:18080";

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  // Default UI language is Turkish; the browser locale drives the initial choice.
  use: { baseURL, trace: "retain-on-failure", locale: "tr-TR", timezoneId: "Europe/Istanbul" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
