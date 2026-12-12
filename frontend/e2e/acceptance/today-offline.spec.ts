import { expect, section, test } from "../fixtures";

test(
  "T-P1-11-33 audit 07 Today explains an offline open before the workspace day is known",
  { tag: ["@P1-11", "@FR-1.2"] },
  async ({ signedInPage: page, context }) => {
    await page.evaluate(() => navigator.serviceWorker.ready.then(() => true));
    await context.setOffline(true);
    await page.reload();
    const today = section(page, "Today");
    await expect(today.getByText(/offline/i)).toBeVisible();
    await expect(today.getByText("Nothing planned for today.")).toHaveCount(0);
    await context.setOffline(false);
    await expect(today.getByRole("button", { name: "Re-plan" })).toBeVisible();
    await expect(today.getByText(/offline/i)).toHaveCount(0);
  },
);
