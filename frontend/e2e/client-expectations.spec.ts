import { expect, test } from "./fixtures";
import { postJson } from "./phase1";

test(
  "T-P3-18-03 waiting for a client survives reload and never completes my follow-up",
  { tag: ["@P3-18", "@FR-2.6", "@FR-14.2", "@UX-11"] },
  async ({ signedInPage: page }) => {
    test.fail();
    const contact = "jo@example.org";
    const project = await postJson(page.request, "/v1/projects", {
      name: "Press launch",
      links: [{ kind: "person", value: contact, name: "Jo Green" }],
    });
    const id = String(project.id);
    await postJson(page.request, `/v1/projects/${id}/follow-ups`, {
      contact,
      title: "Send the proof",
      due_on: "2026-03-12",
    });
    await page.goto(`/projects/${id}?view=inbox`);
    const follow = page.getByRole("region", {
      name: "Follow-ups",
      exact: true,
    });
    const waiting = page.getByRole("region", {
      name: "Waiting for client",
      exact: true,
    });
    const dialog = page.getByRole("dialog");
    await follow
      .getByRole("button", { name: "Wait for client on Send the proof" })
      .click({ timeout: 5000 });
    await expect(dialog.getByLabel("Client", { exact: true })).toHaveValue(
      contact,
    );
    await expect(dialog.getByLabel("Check in on")).toHaveValue("");
    await dialog.getByLabel("What are you waiting for?").fill("Final artwork");
    await dialog.getByLabel("Requested on").fill("2025-01-06");
    await dialog.getByLabel("Check in on").fill("2025-01-08");
    await dialog
      .getByLabel("Source link (optional)")
      .fill("https://example.org/art");
    await dialog.getByRole("button", { name: "Save reminder" }).click();
    await expect(waiting.getByText("Final artwork")).toBeVisible();
    await page.reload();
    await expect(waiting.getByText("Jo Green")).toBeVisible();
    await expect(waiting.getByText(/\d+ days? waiting/)).toBeVisible();
    await expect(waiting.getByText(/Overdue/)).toBeVisible();
    await expect(
      waiting.getByRole("link", { name: /example.org/ }),
    ).toHaveAttribute("href", "https://example.org/art");
    await waiting.getByRole("button", { name: "Check later" }).click();
    await dialog.getByLabel("Check in on").fill("2099-03-17");
    await dialog.getByRole("button", { name: "Save date" }).click();
    await expect(waiting.locator('time[datetime="2099-03-17"]')).toBeVisible();
    await expect(waiting.locator('time[datetime="2025-01-06"]')).toBeVisible();
    await waiting.getByRole("button", { name: "Received" }).click();
    await dialog.getByRole("button", { name: "Mark received" }).click();
    await expect(waiting.getByText("Final artwork")).toHaveCount(0);
    await expect(follow.getByText("Send the proof")).toBeVisible();
    await waiting.getByRole("button", { name: "Add reminder" }).click();
    await dialog.getByLabel("What are you waiting for?").fill("Press slot");
    await dialog.getByLabel("Check in on").fill("2099-03-20");
    await dialog.getByRole("button", { name: "Save reminder" }).click();
    await expect(waiting.getByText("Press slot")).toBeVisible();
    await waiting.getByRole("button", { name: "Cancel", exact: true }).click();
    await dialog.getByRole("button", { name: "Cancel reminder" }).click();
    await expect(waiting.getByText("Press slot")).toHaveCount(0);
    await page.reload();
    await expect(waiting.getByText("No outstanding requests.")).toBeVisible();
    await expect(follow.getByText("Send the proof")).toBeVisible();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
  },
);
