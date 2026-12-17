import { defineConfig } from "@playwright/test";

// Browser tests: the real app with faked AI (evals/e2e_server.py) and the local test Postgres.
// Uses the Chrome that is already installed, so no browser is downloaded.
export default defineConfig({
  testDir: "./e2e",
  testMatch: "*.e2e.ts",
  timeout: 60_000,
  expect: { timeout: 20_000 },
  workers: 1, // one API process and one scripted AI are shared
  retries: process.env.CI ? 1 : 0,
  reporter: "list",
  use: { baseURL: "http://localhost:5174", channel: "chrome", screenshot: "only-on-failure" },
  projects: [
    { name: "desktop", use: { viewport: { width: 1366, height: 840 } } },
    { name: "phone", use: { viewport: { width: 390, height: 844 } }, testMatch: ["purchase.e2e.ts", "welcome.e2e.ts"] },
  ],
  webServer: [
    { command: "uv run python evals/e2e_server.py", cwd: "..", url: "http://127.0.0.1:8011/ready", timeout: 90_000 },
    { command: "npx vite --port 5174 --strictPort", url: "http://localhost:5174",
      env: { VITE_API_URL: "http://127.0.0.1:8011" } },
  ],
});
