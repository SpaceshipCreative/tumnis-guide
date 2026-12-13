import { expect, openShell, test } from "../fixtures";
import { MONDAY_PLAN_TIME, publishMondayPlan, todayItems } from "../phase1";

test(
  "T-P0-25-43 search needs a visible way to close without a keyboard",
  { tag: ["@P0-25", "@FR-3.9", "@UX-11"] },
  async ({ page }) => {
    await openShell(page, "/tasks");
    const open = page.getByRole("button", { name: "Search", exact: true });
    await open.click();
    const dialog = page.getByRole("dialog", { name: "Search" });
    await expect(dialog.getByRole("searchbox")).toBeFocused();
    const close = dialog.getByRole("button", { name: "Cancel" });
    await expect(close).toBeVisible();
    expect((await close.boundingBox())?.height).toBeGreaterThanOrEqual(44);
    await close.click();
    await expect(dialog).toHaveCount(0);
    await expect(open).toBeFocused();
  },
);

test(
  "T-P1-11-41 the morning plan needs a full touch target for task details",
  { tag: ["@P1-11", "@FR-1.2", "@UX-11"] },
  async ({ signedInPage: page, seededApp, fakes }, testInfo) => {
    await seededApp.reset("acceptance");
    await page.clock.install({ time: MONDAY_PLAN_TIME });
    await publishMondayPlan(page.request, fakes);
    await page.goto("/");
    const rows = todayItems(page);
    await expect(rows).toHaveCount(4);
    const details = rows.first().getByRole("link").first();
    await expect(details).toBeVisible();
    if (testInfo.project.name === "phone") {
      for (const link of await rows.getByRole("link").all()) {
        expect((await link.boundingBox())?.height).toBeGreaterThanOrEqual(44);
      }
    }
    await details.click();
    await expect(page).toHaveURL(/\/\?task=/);
    await expect(
      page.getByRole("textbox", { name: "Title", exact: true }),
    ).toBeVisible();
  },
);

test(
  "T-P0-22-41 the narrowest phone bar must keep every destination tappable",
  { tag: ["@P0-22", "@UX-11"] },
  async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== "phone", "phone navigation");
    await page.setViewportSize({ width: 320, height: 640 });
    await openShell(page);
    const bar = page.getByRole("navigation", { name: "Primary" });
    const destinations = bar.getByRole("link");
    await expect(destinations).toHaveCount(6);
    for (const link of await destinations.all()) {
      expect((await link.boundingBox())?.width).toBeGreaterThanOrEqual(44);
    }
    await expect(bar.getByRole("button", { name: "Quick add" })).toBeInViewport(
      { ratio: 1 },
    );
  },
);
