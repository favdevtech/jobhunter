import { defineConfig } from "@playwright/test";
import path from "node:path";

// Browser smoke test for D01. Expects a migrated database seeded by `make demo`.
// `make e2e` does both, then starts the API and the web app through webServer below.
const apiDir = path.resolve(__dirname, "../api");
const chromePath = process.env.CHROME_PATH;

export default defineConfig({
  testDir: "./e2e",
  timeout: 30_000,
  retries: 0,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: "http://127.0.0.1:3100",
    trace: "off",
    launchOptions: chromePath ? { executablePath: chromePath } : {},
  },
  webServer: [
    {
      command: "uv run uvicorn leo.api:app --host 127.0.0.1 --port 8100",
      cwd: apiDir,
      url: "http://127.0.0.1:8100/api/v1/health/ready",
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: "npx next build && npx next start --port 3100 --hostname 127.0.0.1",
      env: { API_URL: "http://127.0.0.1:8100" },
      url: "http://127.0.0.1:3100/login",
      reuseExistingServer: false,
      timeout: 180_000,
    },
  ],
});
