import {
  expect,
  listTasks,
  projectIdByName,
  quickAdd,
  test,
} from "../fixtures";

// Intercept the network response after the server commits the real request.
test.use({ serviceWorkers: "block" });

test(
  "T-P0-25-16 audit 04 lost quick-add response after 25 hours creates one task",
  { tag: ["@P0-25", "@FR-3.10", "@REL-2"] },
  async ({ signedInPage: page }, testInfo) => {
    const name = "Tumnis dogfood";
    const title = "Call back after a long disconnect";
    const project = await projectIdByName(page.request, name);
    const keys: string[] = [];
    await page.route("**/v1/tasks", async (route) => {
      const request = route.request();
      if (request.method() !== "POST") return route.continue();
      keys.push(request.headers()["idempotency-key"] ?? "");
      if (keys.length > 1) return route.continue();
      const saved = await route.fetch();
      expect(saved.status()).toBe(201);
      const clock = await page.request.post("/v1/test/clock", {
        data: { advance_seconds: 25 * 3600 },
      });
      expect(clock.ok()).toBe(true);
      await route.abort("connectionfailed");
    });
    await quickAdd(page, testInfo.project.name === "phone", title, {
      name,
      typed: "dogf",
    });
    await expect.poll(() => keys.length, { timeout: 10_000 }).toBe(2);
    await expect(page.locator("body")).toHaveAttribute(
      "data-offline-queue-state",
      "idle",
    );
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
    const tasks = await listTasks(page.request, project);
    expect(tasks.filter((task) => task.title === title)).toHaveLength(1);
  },
);
