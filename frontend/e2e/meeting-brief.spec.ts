import { expect, test } from "./fixtures";
import { postJson } from "./phase1";

test(
  "T-P3-20-03 an unlinked calendar meeting waits for my choice and opens the exact follow-up",
  { tag: ["@P3-20", "@FR-1.3", "@FR-2.3", "@FR-2.6", "@FR-14.2"] },
  async ({ signedInPage: page }) => {
    test.fail();
    const contact = "jo@example.org";
    const project = await postJson(page.request, "/v1/projects", {
      name: "Studio print",
      links: [{ kind: "person", value: contact, name: "Jo Green" }],
    });
    const base = `/v1/projects/${String(project.id)}`;
    const task = await postJson(page.request, `${base}/follow-ups`, {
      contact,
      title: "Send press proof",
      due_on: "2099-03-18",
    });
    await postJson(page.request, `${base}/client-expectations`, {
      contact,
      expected_response: "Approved artwork",
      requested_on: "2025-01-24",
      check_in_on: "2099-03-18",
    });
    const reads: string[] = [];
    page.on("request", (r) => {
      if (r.url().includes("/plan/meetings/")) reads.push(r.url());
    });
    await page.goto("/");
    const strip = page.getByRole("region", {
      name: "Calendar and free blocks",
    });
    await expect(strip).toBeVisible();
    expect(reads).toHaveLength(0);
    const open = strip.getByRole("button", {
      name: "Meeting brief",
      exact: true,
    });
    await open.click({ timeout: 5000 });
    const dialog = page.getByRole("dialog", { name: "Meeting brief" });
    await dialog.getByRole("button", { name: /Client call with Acme/ }).click();
    const choice = dialog.getByRole("button", {
      name: "Studio print",
      exact: true,
    });
    await expect(choice).toBeVisible();
    await expect(dialog).not.toContainText("Send press proof");
    await choice.click();
    await expect(dialog).toContainText("Approved artwork");
    await expect(dialog).toContainText("Project brief");
    await expect(
      dialog.getByRole("link", { name: "Send press proof" }),
    ).toHaveAttribute("href", expect.stringContaining(String(task.id)));
    expect(
      await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth),
    ).toBe(true);
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
    await expect(open).toBeFocused();
    await open.click();
    await dialog.getByRole("button", { name: /Client call with Acme/ }).click();
    await expect(choice).toBeVisible();
    await expect(dialog).not.toContainText("Approved artwork");
  },
);
