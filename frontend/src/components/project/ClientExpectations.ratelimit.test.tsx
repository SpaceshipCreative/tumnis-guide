import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test, vi } from "vitest";

import { server } from "../../test/msw/server";
import { renderWithRouter } from "../../test/render";
import { ClientExpectations } from "./ClientExpectations";

test("[P3-07][FR-2.6][UX-11] T-P3-07-52 Waiting for client recovers when the reload and first retry are rate limited", async () => {
  const projectId = crypto.randomUUID();
  let reads = 0;
  server.use(
    http.get(`*/v1/projects/${projectId}/client-expectations`, () => {
      reads += 1;
      if (reads <= 2) {
        return HttpResponse.json(
          { title: "Rate limited", status: 429, code: "rate_limited" },
          { status: 429, headers: { "Retry-After": "0" } },
        );
      }
      return HttpResponse.json({ items: [], next_cursor: null });
    }),
  );

  await renderWithRouter(
    <ClientExpectations
      projectId={projectId}
      clients={[{ kind: "person", name: "Jo Green", value: "jo@example.org" }]}
      today="2026-03-10"
      onTask={vi.fn()}
      editor={undefined}
      onEdit={vi.fn()}
    />,
    { viewport: "phone" },
  );
  const waiting = within(
    screen.getByRole("region", { name: "Waiting for client" }),
  );
  expect(await waiting.findByText("No outstanding requests.")).toBeVisible();
  expect(reads).toBe(3);
});
