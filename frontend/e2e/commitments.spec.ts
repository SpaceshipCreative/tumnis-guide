import { expect, test } from "./fixtures";
import { addedTasks, proposals } from "./proposals";

test(
  "T-P3-21-08 link an email to an accepted meeting commitment and keep both sources",
  { tag: ["@P3-21", "@J4", "@J5", "@FR-14.2", "@A3.1", "@A3.2"] },
  async ({ signedInPage: page }) => {
    test.fail();
    const meeting = await proposals(page, "meeting");
    expect(meeting.source_key).toMatch(/^note:/);
    await page.goto("/review?kind=proposal");
    const title = "Send revised timeline";
    const action = page.getByRole("article", { name: title, exact: true });
    await action.getByRole("button", { name: "Accept", exact: true }).click();
    await expect(action).toHaveCount(0);
    const original = await addedTasks(page, meeting);
    expect(original).toMatchObject([
      { title, tainted: true, sources: [meeting.source_key] },
    ]);

    const email = await proposals(page, "single");
    expect(email.source_key).toMatch(/^thread:/);
    await page.reload();
    const request = page.getByRole("article", {
      name: "Prepare the client proof",
      exact: true,
    });
    await request.getByRole("button", { name: "Link existing" }).click();
    await page.getByRole("searchbox", { name: "Find a task" }).fill(title);
    await page.getByRole("radio", { name: title, exact: true }).check();
    await page.getByRole("button", { name: "Link task", exact: true }).click();
    await expect(request).toHaveCount(0);

    await page.reload();
    await expect(
      page.getByRole("article", { name: "Book design review" }),
    ).toBeVisible();
    await expect(request).toHaveCount(0);
    await expect(action).toHaveCount(0);
    expect(await addedTasks(page, email)).toHaveLength(0);
    const linked = await addedTasks(page, meeting);
    expect(linked).toMatchObject([
      { id: original[0]?.id, title, tainted: true },
    ]);
    expect(linked[0]?.sources.toSorted()).toEqual(
      [meeting.source_key, email.source_key].toSorted(),
    );
  },
);
