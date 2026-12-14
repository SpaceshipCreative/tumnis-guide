import { expect, test } from "../fixtures";
import { addedTasks, proposals } from "../proposals";

test(
  "T-P3-07-41 bulk accept new meeting actions and keep the possible duplicate for review",
  { tag: ["@P3-07", "@J5", "@A3.2", "@FR-6.2", "@FR-14.2"] },
  async ({ signedInPage: page }) => {
    test.fail();
    const fixture = await proposals(page, "meeting");
    expect(fixture.source_key).toMatch(/^note:/);
    await page.goto("/review?kind=proposal");
    const group = page.getByRole("region", {
      name: "Acme weekly",
      exact: true,
    });
    await expect(group).toContainText("Meeting");
    await expect(group.getByRole("article")).toHaveCount(3);
    const duplicate = group.getByRole("article", {
      name: "Update pricing page copy",
    });
    await expect(duplicate).toContainText(
      "Looks like Update pricing page copy",
    );
    await expect(duplicate.getByRole("checkbox")).not.toBeChecked();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    await group.getByRole("article", { name: "Send revised timeline" }).focus();
    const bulk = page.waitForResponse("**/v1/review/bulk");
    await page.keyboard.press("Shift+A");
    const response = await bulk;
    expect(response.status()).toBe(200);
    expect(response.request().postDataJSON()).toMatchObject({
      action: "accept",
      source_key: fixture.source_key,
      exclude: [expect.any(String)],
    });
    await expect(group.getByRole("article")).toHaveCount(1);
    await expect(duplicate).toBeVisible();
    const tasks = await addedTasks(page, fixture);
    expect(tasks.map((task) => task.title).sort()).toEqual([
      "Book design review",
      "Send revised timeline",
    ]);
    for (const task of tasks) {
      expect(task).toMatchObject({
        tainted: true,
        source: "proposal",
        sources: [fixture.source_key],
      });
    }
    await page.goto(`/projects/${fixture.project_id}?view=inbox`);
    await expect(duplicate).toBeVisible();
    await expect(group.getByRole("article")).toHaveCount(1);
    await expect(
      group.getByRole("button", { name: "Accept all" }),
    ).toBeDisabled();
  },
);
