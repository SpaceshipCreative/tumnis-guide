import {
  expect,
  listTasks,
  projectIdByName,
  quickAdd,
  test,
} from "../fixtures";

test(
  "T-P0-25-21 audit 04 a memory-only capture warns until it syncs",
  { tag: ["@P0-25", "@FR-3.10"] },
  async ({ signedInPage: page, context }, testInfo) => {
    const name = "Tumnis dogfood";
    const title = "Send when storage is full";
    const project = await projectIdByName(page.request, name);
    await page.goto(`/projects/${project}?view=tasks`);
    const body = page.locator("body");
    await expect(body).toHaveAttribute("data-offline-queue-state", "idle");
    // Only the next queue write fails. The engine opened the real store.
    await page.evaluate(() => {
      const original = Object.getOwnPropertyDescriptor(
        IDBObjectStore.prototype,
        "put",
      )?.value as IDBObjectStore["put"];
      IDBObjectStore.prototype.put = function (...args) {
        if (this.name !== "offlineQueue") return original.apply(this, args);
        IDBObjectStore.prototype.put = original;
        throw new DOMException("Storage full", "QuotaExceededError");
      };
    });
    await context.setOffline(true);
    await quickAdd(page, testInfo.project.name === "phone", title, {
      name,
      typed: "dogf",
    });
    await expect(page.getByTestId("pending-mark")).toHaveCount(1);
    const warning = page
      .getByRole("alert")
      .filter({ hasText: /keep this tab open/i });
    await expect(warning).toBeInViewport();
    const notice = page.getByRole("status").filter({ hasText: name });
    await notice.getByRole("button", { name: "Dismiss" }).click();
    await expect(notice).toHaveCount(0);
    await expect(warning).toBeInViewport();
    await context.setOffline(false);
    await expect(body).toHaveAttribute("data-offline-queue-state", "idle");
    await expect(warning).toHaveCount(0);
    const tasks = await listTasks(page.request, project);
    expect(tasks.filter((task) => task.title === title)).toHaveLength(1);
  },
);
