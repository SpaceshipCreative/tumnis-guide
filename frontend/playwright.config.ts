import { existsSync } from "node:fs";

import { defineConfig } from "@playwright/test";

// The GitHub e2e job has built the test image and started the phone stack.
// Run the laptop project against its own Compose project and seed database.
// Local sessions and the performance job still share one stack, serially.
const COMPOSE_TEST = "../deploy/compose.test.yaml";
const startStack = !process.env.E2E_BASE_URL && existsSync(COMPOSE_TEST);

const parallel = process.env.GITHUB_JOB === "e2e" && !!process.env.E2E_BASE_URL;
const laptopURL = "http://localhost:18328";

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  // Each seed reset invalidates other sessions on that stack.
  workers: parallel ? 2 : 1,
  forbidOnly: !!process.env.CI,
  // A flaky test is a broken test (operating rule 12).
  retries: 0,
  // Concurrent phone and laptop accessibility scans each cover 16 views.
  // Allow for that work without extending action, assertion or suite limits.
  ...(parallel ? { timeout: 45_000 } : {}),
  // A stalled stack fails the run before CI's e2e job budget (10 minutes, about 1.5 of
  // them setup) cancels it, so the failure steps still upload the stack logs (SEED).
  globalTimeout: process.env.CI ? 7 * 60_000 : 0,
  // Two unexpected failures end a CI run at once (a test.fail() journey failing as
  // expected does not count): a stalled stack fails fast, with its logs, instead of
  // each later test waiting out its own timeout. Setup can take 3.5 of the 10 minutes.
  maxFailures: process.env.CI ? 2 : 0,
  reporter: [["list"], ["junit", { outputFile: "test-results/junit.xml" }]],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:8080",
    // Keep action/DOM and network traces. On the shared runner take a failure
    // screenshot instead of encoding two continuous browser films.
    trace: parallel
      ? { mode: "retain-on-failure", screenshots: false, snapshots: true }
      : "retain-on-failure",
    screenshot: parallel ? "only-on-failure" : "off",
    // An action waiting on UI that is not there yet fails the test instead of timing it
    // out, so an acceptance spec marked test.fail() fails as expected (P0-22).
    actionTimeout: 10_000,
  },
  projects: [
    {
      name: "phone",
      workers: 1,
      use: {
        browserName: "chromium",
        viewport: { width: 375, height: 812 },
        isMobile: true,
        hasTouch: true,
        deviceScaleFactor: 3,
      },
    },
    {
      name: "laptop",
      workers: 1,
      use: {
        ...(parallel ? { baseURL: laptopURL } : {}),
        browserName: "chromium",
        viewport: { width: 1280, height: 800 },
      },
    },
  ],
  ...(parallel
    ? {
        webServer: {
          command: `TUMNIS_TEST_PORT=18328 docker compose -p tumnis-e2e-laptop -f ${COMPOSE_TEST} up --no-build`,
          url: laptopURL + "/health/ready",
          timeout: 120_000,
        },
      }
    : startStack && {
        webServer: {
          command: `docker compose -f ${COMPOSE_TEST} up --wait`,
          url: "http://localhost:8080/health/ready",
          reuseExistingServer: !process.env.CI,
          timeout: 180_000,
        },
      }),
});
