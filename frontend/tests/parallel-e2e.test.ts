import { afterEach, expect, test, vi } from "vitest";

afterEach(() => {
  vi.unstubAllEnvs();
  vi.resetModules();
});

test("[P3-07][Quality rule 4] T-P3-07-56 isolate phone and laptop resets within the CI test budget", async () => {
  vi.stubEnv("GITHUB_JOB", "e2e");
  vi.stubEnv("E2E_BASE_URL", "http://localhost:8080");
  const { default: config } = await import("../playwright.config");
  const targets = config.projects ?? [];
  expect(targets.map((p) => p.name)).toEqual(["phone", "laptop"]);
  expect(config.workers).toBe(2);
  expect(targets.map((p) => p.workers)).toEqual([1, 1]);
  const urls = [
    targets[0]?.use?.baseURL ?? config.use?.baseURL ?? "",
    targets[1]?.use?.baseURL ?? config.use?.baseURL ?? "",
  ] as const;
  expect(urls[0]).toBe("http://localhost:8080");
  expect(urls[1]).toBeTruthy();
  expect(urls[1]).not.toBe(urls[0]);
  expect(config.webServer).toMatchObject({ url: urls[1] + "/health/ready" });
});

test("[P3-07][Quality rule 4] T-P3-07-57 a supplied performance stack stays serial", async () => {
  vi.stubEnv("GITHUB_JOB", "performance");
  vi.stubEnv("E2E_BASE_URL", "http://localhost:8080");
  const { default: config } = await import("../playwright.config");
  expect(config.workers).toBe(1);
  expect(config.webServer).toBeUndefined();
});

test("[P3-21][Quality rule 4] T-P3-21-61 budget multi-screen accessibility scans within the parallel run", async () => {
  vi.stubEnv("CI", "true");
  vi.stubEnv("GITHUB_JOB", "e2e");
  vi.stubEnv("E2E_BASE_URL", "http://localhost:8080");
  const { default: config } = await import("../playwright.config");
  expect(config).toMatchObject({
    timeout: 45_000,
    globalTimeout: 420_000,
    retries: 0,
    use: {
      actionTimeout: 10_000,
      screenshot: "only-on-failure",
      trace: { mode: "retain-on-failure", screenshots: false, snapshots: true },
    },
  });
});
