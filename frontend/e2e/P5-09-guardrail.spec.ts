// P5-09: one choice from a real published plan, using the J1 recording and fake worker.
import { expect, signIn, test } from "./fixtures";
import {
  getPlan,
  getTask,
  MONDAY,
  MONDAY_PLAN_TIME,
  publishMondayPlan,
} from "./phase1";
import { setFocusLevel } from "./phase2";

test(
  "T-P5-09-16 Guardrail finishes the one accepted suggestion and keeps the others optional on reload",
  { tag: ["@P5-09", "@FR-10.10", "@J8"] },
  async ({ page, fakes }) => {
    test.fail();
    await signIn(page.request, "acceptance");
    await page.clock.install({ time: MONDAY_PLAN_TIME });
    const plan = await publishMondayPlan(page.request, fakes);
    const [first, second] = plan.items;
    if (!first || !second) throw new Error("Missing Monday suggestions");
    expect(plan.items.every((item) => item.accepted_at === null)).toBe(true);
    const task = await getTask(page.request, first.task_id);
    const other = await getTask(page.request, second.task_id);
    expect(task.label).toBe("human");
    await setFocusLevel(page.request, "guardrail");

    const writes: string[] = [];
    page.on("request", (request) => {
      const path = new URL(request.url()).pathname;
      if (request.method() !== "GET" && path !== "/v1/metrics/open") {
        writes.push(`${request.method()} ${path}`);
      }
    });
    await page.goto("/");
    const now = page.getByRole("region", { name: "Now" });
    await expect(now).toBeVisible();
    await expect(
      page.getByRole("region", { name: "Calendar and free blocks" }),
    ).toBeVisible();
    await expect(page.getByTestId("review-count")).toBeVisible();
    for (const name of [
      "Pause all agents",
      "Less today",
      "Show everything for now",
    ]) {
      await expect(
        page.getByRole("button", { name, exact: true }),
      ).toBeVisible();
    }
    expect(writes).toEqual([]);

    const accept = now.getByRole("button", { name: "Accept", exact: true });
    await expect(accept).toBeVisible();
    await expect(now).toContainText(task.title);
    await expect(now).toContainText(first.reason);
    await expect(now).not.toContainText(other.title);
    if ((page.viewportSize()?.width ?? 0) >= 1280) {
      await expect(accept).toBeInViewport({ ratio: 1 });
    }
    await accept.press("Enter");
    const start = now.getByRole("button", { name: "Start", exact: true });
    await expect(start).toBeEnabled();
    expect((await getTask(page.request, task.id)).status).toBe("today");
    await start.press("Enter");
    const done = now.getByRole("button", { name: "Done", exact: true });
    await expect(done).toBeEnabled();
    expect((await getTask(page.request, task.id)).status).toBe("in_progress");
    await done.press("Enter");
    await expect(now).toContainText("You finished what you chose.");

    await page.reload();
    await expect(now).toContainText("You finished what you chose.");
    await expect(now).toContainText(task.title);
    await expect(now).not.toContainText(other.title);
    await expect(accept).toHaveCount(0);
    await expect(
      now.getByRole("button", { name: "See other suggestions" }),
    ).toBeVisible();
    expect((await getTask(page.request, task.id)).status).toBe("done");
    const after = await getPlan(page.request, MONDAY);
    expect(after.id).toBe(plan.id);
    expect(
      after.items
        .filter((item) => item.accepted_at !== null)
        .map((item) => item.task_id),
    ).toEqual([task.id]);
    expect(writes).toEqual([
      `POST /v1/plan/${MONDAY}/items/${task.id}/accept`,
      `POST /v1/tasks/${task.id}/status`,
      `POST /v1/tasks/${task.id}/status`,
    ]);
  },
);
