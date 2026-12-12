import {
  expect,
  projectIdByName,
  section,
  setServerClock,
  test,
} from "../fixtures";
import {
  getDayCalendar,
  getPlan,
  MONDAY,
  MONDAY_PLAN_TIME,
  postJson,
  todayItems,
} from "../phase1";

test.use({ serviceWorkers: "block" });

test(
  "T-P1-11-31 audit 07 every saved manual block is reachable from Today",
  { tag: ["@P1-11", "@FR-1.2", "@FR-4.3"] },
  async ({ signedInPage: page }) => {
    const request = page.request;
    await page.clock.install({ time: MONDAY_PLAN_TIME });
    await setServerClock(request, MONDAY_PLAN_TIME);
    const project = await projectIdByName(request, "Tumnis dogfood");
    const { cookies } = await request.storageState();
    const csrf = cookies.find((c) => c.name === "__Host-tumnis_csrf")?.value;
    const calendar = await getDayCalendar(request);
    const slot = 30 * 60_000;
    const starts = calendar.free_blocks
      .flatMap((block) =>
        Array.from(
          { length: Math.floor(block.minutes / 30) },
          (_, i) => Date.parse(block.start) + i * slot,
        ),
      )
      .filter((at) => at >= MONDAY_PLAN_TIME.getTime())
      .slice(0, 6);
    expect(starts).toHaveLength(6);
    const panel = section(page, "Today");
    const next = panel.getByRole("button", { name: "Next" });
    const items = todayItems(page);
    for (const [i, start] of starts.entries()) {
      const task = await postJson(request, "/v1/tasks", {
        project_id: project,
        title: `Manual block ${String(i + 1)}`,
        label: "human",
        estimate_minutes: 30,
      });
      const response = await request.patch(
        `/v1/plan/${MONDAY}/items/${String(task.id)}`,
        {
          headers: {
            "X-CSRF-Token": csrf ?? "",
            "Idempotency-Key": crypto.randomUUID(),
          },
          data: {
            block_start: new Date(start).toISOString(),
            block_end: new Date(start + slot).toISOString(),
          },
        },
      );
      expect(response.status()).toBe(200);
      if (i === 4) {
        await page.goto("/");
        await expect(items).toHaveCount(5);
        await expect(next).toHaveCount(0);
      }
    }
    expect((await getPlan(request, MONDAY)).items).toHaveLength(6);
    await page.goto("/");
    await expect(items).toHaveCount(5);
    await expect(next).toBeVisible();
    await next.focus();
    await page.keyboard.press("Enter");
    await expect(items).toHaveCount(1);
    await expect(items.first()).toContainText("Manual block 6");
    await page.keyboard.press("Tab");
    await expect(items.first()).toBeFocused();
    await expect(items.first()).toBeInViewport();
    await panel.getByRole("button", { name: "Previous" }).click();
    await expect(items).toHaveCount(5);
    await expect(items.first()).toContainText("Manual block 1");
  },
);

test(
  "T-P1-11-32 audit 07 plan read failures are visible and retry without re-planning",
  { tag: ["@P1-11", "@FR-1.2"] },
  async ({ signedInPage: page }) => {
    await page.clock.install({ time: MONDAY_PLAN_TIME });
    await setServerClock(page.request, MONDAY_PLAN_TIME);
    const panel = section(page, "Today");
    const retry = panel.getByRole("button", { name: "Retry plan" });
    let failure: number | null = 503;
    let replans = 0;
    page.on("request", (req) => {
      if (req.url().endsWith("/v1/plan/replan")) replans++;
    });
    await page.route(`**/v1/plan/${MONDAY}`, async (route) => {
      if (failure === null) return route.continue();
      if (failure === 0) return route.abort("internetdisconnected");
      await route.fulfill({
        status: failure,
        json: { status: failure, title: "Unavailable", code: "unavailable" },
      });
    });
    for (const status of [503, 404, 0]) {
      failure = status;
      await page.goto("/");
      await expect(retry).toBeVisible();
      await expect(panel.getByText("Nothing planned for today.")).toHaveCount(
        0,
      );
      failure = null;
      await retry.click();
      await expect(
        panel.getByRole("button", { name: "Re-plan" }),
      ).toBeVisible();
      await expect(retry).toHaveCount(0);
    }
    expect(replans).toBe(0);
  },
);
