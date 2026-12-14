import { expect, test } from "../fixtures";
import { addedTasks, proposals } from "../proposals";

test(
  "T-P3-07-42 accept a focused proposal with one key or one tap",
  { tag: ["@P3-07", "@A3.3", "@UX-2", "@success-metrics"] },
  async ({ signedInPage: page }, info) => {
    test.fail();
    await page.clock.install({ time: "2026-03-10T14:00:00Z" });
    const fixture = await proposals(page, "single");
    const shown = page.waitForResponse("**/v1/review/shown");
    await page.goto("/review");
    const row = page.getByRole("article", { name: "Prepare the client proof" });
    await expect(row).toBeFocused();
    expect((await shown).status()).toBe(200);
    const writes: string[] = [];
    page.on("request", (request) => {
      if (request.method() === "POST" && request.url().endsWith("/decide"))
        writes.push(request.url());
    });
    const accept = row.getByRole("button", { name: "Accept", exact: true });
    await expect(accept).toHaveCount(1);
    if (info.project.name === "phone") {
      await expect(accept).toBeInViewport();
      await accept.tap();
    } else {
      await page.keyboard.press("Enter");
    }
    await expect(row).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: "Undo", exact: true }),
    ).toBeVisible();
    expect(writes).toHaveLength(1);
    expect(await addedTasks(page, fixture)).toMatchObject([
      {
        title: "Prepare the client proof",
        tainted: true,
        source: "proposal",
        sources: [fixture.source_key],
      },
    ]);
    const summary = await page.request.get("/v1/metrics/summary", {
      params: { from: "2026-03-10", to: "2026-03-10" },
    });
    expect(summary.status()).toBe(200);
    expect(await summary.json()).toMatchObject({
      human_seconds_per_captured_task: expect.any(Number),
    });
  },
);
