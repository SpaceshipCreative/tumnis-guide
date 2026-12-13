import { expect, projectIdByName, test } from "./fixtures";

test(
  "T-P3-15-02 a project keeps its clients and dated follow-ups between visits",
  { tag: ["@P3-15", "@FR-2.1", "@FR-2.6"] },
  async ({ signedInPage: page }) => {
    test.fail();
    const id = await projectIdByName(page.request, "Acme brand refresh");
    await page.goto(`/projects/${id}?view=inbox`);
    const clients = page.getByRole("region", { name: "Clients", exact: true });
    const add = clients.getByRole("button", { name: "Add client" });
    const dialog = page.getByRole("dialog");
    await add.click({ timeout: 6000 });
    await dialog.getByLabel("Name", { exact: true }).fill("Jo Green");
    await dialog.getByLabel("Email address").fill("Jo@Example.org");
    await dialog.getByRole("button", { name: "Save client" }).click();
    await expect(clients.getByText("jo@example.org")).toBeVisible();
    await add.click();
    await dialog.getByLabel("Company", { exact: true }).check();
    await dialog.getByLabel("Name", { exact: true }).fill("North Studio");
    await dialog.getByLabel("Email domain").fill("example.com");
    await dialog.getByRole("button", { name: "Save client" }).click();
    await expect(clients.getByText("North Studio")).toBeVisible();
    await add.click();
    await dialog.getByLabel("Name", { exact: true }).fill("Duplicate");
    await dialog.getByLabel("Email address").fill("JO@example.org");
    await dialog.getByRole("button", { name: "Save client" }).click();
    await expect(dialog.getByRole("alert")).toContainText("already");
    await dialog.getByRole("button", { name: "Cancel" }).click();

    await page.getByRole("button", { name: "Add follow-up" }).click();
    await dialog
      .getByLabel("Client", { exact: true })
      .selectOption("jo@example.org");
    await dialog
      .getByLabel("Request or next step")
      .fill("Confirm print deadline");
    await dialog.getByLabel("Follow up by").fill("2025-01-06");
    await dialog.getByRole("button", { name: "Create task" }).click();
    const open = page.getByRole("region", { name: "Follow-ups", exact: true });
    await expect(open.getByText("Confirm print deadline")).toBeVisible();
    await page.reload();
    await expect(clients.getByText("North Studio")).toBeVisible();
    await expect(open.getByText("Jo Green")).toBeVisible();
    await expect(open.getByText(/overdue/i).first()).toBeVisible();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    await open.getByText("Confirm print deadline").click();
    await expect(page).toHaveURL(/task=/);
    await page.goto(`/projects/${id}?view=inbox`);
    await clients.getByRole("button", { name: "Remove North Studio" }).click();
    await dialog.getByRole("button", { name: "Remove client" }).click();
    await expect(clients.getByText("North Studio")).toHaveCount(0);
    await expect(open.getByText("Confirm print deadline")).toBeVisible();
  },
);
