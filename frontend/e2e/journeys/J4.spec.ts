import { expect, test } from "../fixtures";
import { ACME } from "../phase1";
import { addedTasks, proposals } from "../proposals";

test(
  "T-P3-07-40 review a client thread together and assign an ambiguous request",
  { tag: ["@P3-07", "@J4", "@FR-14.8", "@FR-6.2", "@A3.1"] },
  async ({ signedInPage: page }) => {
    test.fail();
    const fixture = await proposals(page, "email");
    expect(fixture.source_key).toMatch(/^thread:/);
    await page.goto("/review");
    const group = page.getByRole("region", {
      name: "Site updates",
      exact: true,
    });
    await expect(group).toContainText("Thread");
    await expect(group).toContainText("From outside content");
    await expect(group.getByRole("article")).toHaveCount(2);
    const first = page.getByRole("article", { name: "Send artwork" });
    await first.focus();
    await page.keyboard.press("o");
    const source = first.getByRole("region");
    await expect(source).toBeVisible();
    await expect(source.locator("p")).toHaveText(/\S/);
    await expect(source.locator("img[src]")).toHaveCount(0);
    await first.focus();
    const bulk = page.waitForResponse("**/v1/review/bulk");
    await page.keyboard.press("Shift+A");
    const response = await bulk;
    expect(response.status()).toBe(200);
    expect(response.request().postDataJSON()).toMatchObject({
      action: "accept",
      source_key: fixture.source_key,
    });
    await expect(group).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: "Undo", exact: true }),
    ).toBeVisible();
    const tasks = await addedTasks(page, fixture);
    expect(tasks.map((task) => task.title).sort()).toEqual([
      "Send artwork",
      "Share launch date",
    ]);
    for (const task of tasks) {
      expect(task).toMatchObject({
        tainted: true,
        source: "proposal",
        sources: [fixture.source_key],
      });
    }
    const unmatched = page.getByRole("article", { name: /Quote request/ });
    await unmatched.focus();
    await page.keyboard.press("p");
    const field = unmatched.getByRole("searchbox", { name: /project/i });
    await expect(field).toBeFocused();
    await field.fill(ACME);
    await expect(
      unmatched.getByRole("option", { name: ACME, exact: true }),
    ).toBeAttached();
    const answer = page.waitForResponse("**/v1/review/*/decide");
    await page.keyboard.press("Enter");
    const decision = await answer;
    expect(decision.status()).toBe(200);
    expect(decision.request().postDataJSON()).toMatchObject({
      action: "answer",
      payload: { project_id: fixture.project_id },
    });
    await expect(unmatched).toHaveCount(0);
  },
);
