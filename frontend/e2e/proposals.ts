import { randomUUID } from "node:crypto";
import type { Page } from "@playwright/test";

import { expect, listTasks, projectIdByName } from "./fixtures";
import { ACME } from "./phase1";

interface Scenario {
  source_key: string;
  titles: string[];
  project_id: string;
  before: Set<string>;
}

export async function proposals(
  page: Page,
  scenario: "email" | "meeting" | "single",
): Promise<Scenario> {
  const project_id = await projectIdByName(page.request, ACME);
  const { cookies } = await page.request.storageState();
  const csrf = cookies.find((c) => c.name === "__Host-tumnis_csrf")?.value;
  if (!csrf) throw new Error("Missing signed-in CSRF cookie");
  const response = await page.request.post("/v1/test/fixtures/proposals", {
    headers: { "Idempotency-Key": randomUUID(), "X-CSRF-Token": csrf },
    data: { project_id, scenario },
  });
  if (response.status() !== 200)
    throw new Error(`Proposal fixture returned ${String(response.status())}`);
  const fixture = (await response.json()) as Omit<Scenario, "before">;
  // The worker signs the run, posts suggestions and checks each one for duplicates.
  await expect
    .poll(
      async () => {
        const reply = await page.request.get("/v1/review?kind=proposal");
        if (!reply.ok()) return 0;
        const queue = (await reply.json()) as {
          items: { payload: { source_key: string } }[];
        };
        return queue.items.filter(
          (item) => item.payload.source_key === fixture.source_key,
        ).length;
      },
      { timeout: 15000 },
    )
    .toBe(fixture.titles.length);
  const before = new Set(
    (await listTasks(page.request, project_id)).map((task) => task.id),
  );
  return { ...fixture, before };
}

export async function addedTasks(page: Page, scenario: Scenario) {
  const tasks = await listTasks(page.request, scenario.project_id);
  return Promise.all(
    tasks
      .filter((task) => !scenario.before.has(task.id))
      .map(async (task) => {
        const response = await page.request.get(
          `/v1/tasks/${task.id}/context-items`,
        );
        if (!response.ok())
          throw new Error(`Task sources returned ${String(response.status())}`);
        const sources = (await response.json()) as {
          items: { source_key: string }[];
        };
        return {
          ...task,
          sources: sources.items.map((source) => source.source_key),
        };
      }),
  );
}
