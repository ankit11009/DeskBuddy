import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  timeout: 120_000,
  expect: { timeout: 12_000 },
  workers: 1,
  use: {
    ...devices["Desktop Chrome"],
    actionTimeout: 10_000,
    baseURL: process.env.M6_WEB_URL ?? "http://localhost:53000",
    viewport: { width: 1440, height: 1030 },
    launchOptions: process.env.M6_CHROME ? { executablePath: process.env.M6_CHROME } : undefined,
    trace: "retain-on-failure",
  },
});
