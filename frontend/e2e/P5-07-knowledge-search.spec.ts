import { expect, projectIdByName, test } from "./fixtures";
import { ACME, dropFixture, knowledgeRail, projectComposer } from "./phase1";

test(
  "T-P5-07-02 find an uploaded rate card and open the cited page",
  { tag: ["@P5-07", "@A1.5", "@FR-15.3", "@FR-3.9"] },
  async ({ signedInPage: page }) => {
    test.fail();
    const name = ACME; // A1.5 supplies a default storage location.
    const project = await projectIdByName(page.request, name);
    const filename = "rate-card-table.pdf";
    await page.goto(`/projects/${project}`);
    await dropFixture(projectComposer(page), filename, "application/pdf");
    const row = knowledgeRail(page)
      .getByRole("listitem")
      .filter({ hasText: filename });
    await expect(row).toContainText("Ready", { timeout: 20_000 });
    await page.goto("/search");
    await page.getByRole("searchbox").fill("senior designer");
    const group = page.getByRole("region", { name: "Knowledge" });
    const link = group.getByRole("link", { name: /rate-card-table\.pdf/ });
    await expect(link).toContainText(name);
    await expect(link).toContainText(/Senior designer/i);
    await expect(link).toContainText(/Page 2/);
    await expect(link.locator("mark").first()).toBeVisible();
    await expect(page.getByText("Nothing found", { exact: true })).toHaveCount(
      0,
    );
    await expect
      .poll(() =>
        page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      )
      .toBe(true);
    await link.click();
    await expect(page.getByRole("heading", { name: filename })).toBeVisible();
    const file = page.getByRole("link", { name: /Open file/i });
    await expect(file).toHaveAttribute(
      "href",
      /\/v1\/files\/[0-9a-f-]+#page=2$/,
    );
    const response = await page.request.get(
      (await file.getAttribute("href")) ?? "",
    );
    expect(response.status()).toBe(200);
    expect(response.headers()["content-type"]).toContain("application/pdf");
    await page.getByRole("link", { name: /Back to search/ }).click();
    await expect(page.getByRole("searchbox")).toHaveValue("senior designer");
    await expect(link).toBeVisible();
  },
);
