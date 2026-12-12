import { onlineManager } from "@tanstack/react-query";
import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test } from "vitest";

import { makeProblem, makeTask } from "../../test/factories";
import { mondayPlan, planItem } from "../../test/msw/planning";
import { server } from "../../test/msw/server";
import { renderWithRouter } from "../../test/render";
import { TodayPanel } from "./TodayPanel";

const DAY = "2026-03-09";
const READ = "*/v1/plan/:day";

async function openPanel(withTask = false) {
  const items = withTask
    ? [makeTask({ status: "today", title: "Today task" })]
    : [];
  const result = await renderWithRouter(
    <TodayPanel
      items={items}
      total={items.length}
      projectNames={{}}
      planDay={DAY}
    />,
  );
  return {
    ...result,
    panel: within(screen.getByRole("region", { name: "Today" })),
  };
}

test("[P1-11][FR-1.2] T-P1-11-28 audit 07 page through every live manual item in order", async () => {
  const items = [6, 4, 3, 7, 2, 5, 1].map((n) =>
    planItem(n, {
      removed_at: n === 2 ? "2026-03-09T12:32:00Z" : null,
    }),
  );
  server.use(
    http.get(READ, () =>
      HttpResponse.json(mondayPlan({ items, source: "manual" })),
    ),
  );
  const { user, panel } = await openPanel();
  await panel.findByText("Task 1");
  const titles = () =>
    panel.getAllByRole("listitem").map((el) => el.getAttribute("aria-label"));
  expect(titles()).toEqual(["Task 1", "Task 3", "Task 4", "Task 5", "Task 6"]);
  const next = panel.getByRole("button", { name: "Next" });
  next.focus();
  await user.keyboard("{Enter}");
  expect(titles()).toEqual(["Task 7"]);
  expect(panel.getByRole("button", { name: "Next" })).toBeDisabled();
  await user.click(panel.getByRole("button", { name: "Previous" }));
  expect(titles()).toHaveLength(5);
});

for (const status of [404, 503]) {
  test(`[P1-11][FR-1.2] T-P1-11-29 audit 07 failed plan read (${String(status)}) offers a read retry`, async () => {
    let failed = true;
    server.use(
      http.get(READ, () =>
        failed
          ? HttpResponse.json(makeProblem({ status, code: "unavailable" }), {
              status,
            })
          : HttpResponse.json(mondayPlan()),
      ),
    );
    const { user, panel } = await openPanel(status === 503);
    const retry = await panel.findByRole(
      "button",
      { name: "Retry plan" },
      { timeout: 5000 },
    );
    expect(panel.queryByText("Nothing planned for today.")).toBeNull();
    expect(panel.queryByRole("button", { name: "Re-plan" })).toBeNull();
    if (status === 503) {
      expect(panel.getByText("Showing Today tasks instead.")).toBeVisible();
      expect(panel.getByText("Today task")).toBeVisible();
    }
    failed = false;
    await user.click(retry);
    expect(await panel.findByText("Send logo drafts")).toBeVisible();
    expect(panel.queryByText("Today task")).toBeNull();
    expect(panel.queryByText(/could not be loaded/)).toBeNull();
  });
}

test("[P1-11][FR-1.2] T-P1-11-30 audit 07 offline plan read explains the wait and resumes", async () => {
  server.use(http.get(READ, () => HttpResponse.json(mondayPlan())));
  onlineManager.setOnline(false);
  try {
    const { panel } = await openPanel();
    expect(panel.getByText(/offline/i)).toBeVisible();
    expect(panel.queryByText("Nothing planned for today.")).toBeNull();
    onlineManager.setOnline(true);
    expect(await panel.findByText("Send logo drafts")).toBeVisible();
  } finally {
    onlineManager.setOnline(true);
  }
});
