import { expect, test } from "./fixtures";
import { postJson } from "./phase1";

test(
  "T-P3-19-03 dashboard totals open the matching daily work and update after a check-in",
  { tag: ["@P3-19", "@FR-1.1", "@FR-2.6", "@FR-14.1"] },
  async ({ signedInPage: page }) => {
    test.fail();
    const contact = "jo@example.org";
    const project = await postJson(page.request, "/v1/projects", {
      name: "Press launch",
      links: [{ kind: "person", value: contact, name: "Jo Green" }],
    });
    const base = `/v1/projects/${String(project.id)}`;
    const task = await postJson(page.request, `${base}/follow-ups`, {
      contact,
      title: "Send the proof",
      due_on: "2025-02-05",
    });
    for (const expected_response of ["Artwork", "Printing slot"]) {
      await postJson(page.request, `${base}/client-expectations`, {
        contact,
        expected_response,
        requested_on: "2025-02-01",
        check_in_on: "2025-02-03",
      });
    }
    await page.goto("/");
    const summary = page.getByRole("region", { name: "Communication" });
    await expect(summary).toContainText("Unavailable");
    const checks = summary.getByRole("link", {
      name: /Check in with clients.*2/i,
    });
    await checks.click();
    const digest = page.getByRole("region", { name: "Daily digest" });
    await expect(digest.getByRole("listitem")).toHaveCount(2);
    await expect(digest).toContainText("Jo Green");
    await expect(digest).toContainText("Press launch");
    await expect(digest).not.toContainText("Send the proof");
    await page.reload();
    await digest
      .getByRole("group", { name: "Artwork" })
      .getByRole("button", { name: "Received" })
      .click();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: "Mark received" })
      .click();
    await expect(digest.getByRole("listitem")).toHaveCount(1);
    await expect(digest).toContainText("Printing slot");
    await page
      .getByRole("button", { name: "Daily digest", exact: true })
      .click();
    await expect(digest.getByRole("listitem")).toHaveCount(2);
    await expect(digest).toContainText("Needs my reply");
    await expect(digest).toContainText("Unavailable");
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    await page.goto("/");
    await expect(
      summary.getByRole("link", { name: /Check in with clients.*1/i }),
    ).toBeVisible();
    await summary.getByRole("link", { name: /Promises due.*1/i }).click();
    await expect(digest.getByRole("listitem")).toHaveCount(1);
    await digest.getByRole("link", { name: "Send the proof" }).click();
    await expect(page).toHaveURL(new RegExp(`task=${String(task.id)}`));
    await expect(page.getByRole("dialog")).toBeVisible();
  },
);
