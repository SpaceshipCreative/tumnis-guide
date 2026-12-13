import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test } from "vitest";

import { makeProblem, makeTask } from "../../test/factories";
import { server } from "../../test/msw/server";
import { renderWithRouter } from "../../test/render";
import { TodayPanel } from "./TodayPanel";

test("[P0-23][FR-1.2] T-P0-23-43 Today must explain a failed Start and clear the error after retry", async () => {
  const task = makeTask({ title: "Pick a venue", status: "today" });
  let attempts = 0;
  server.use(
    http.post("*/v1/tasks/:id/status", () => {
      attempts += 1;
      if (attempts === 1) {
        return HttpResponse.json(
          makeProblem({ status: 503, code: "unavailable" }),
          { status: 503 },
        );
      }
      return HttpResponse.json({ ...task, status: "in_progress" });
    }),
  );
  const { user } = await renderWithRouter(
    <TodayPanel items={[task]} total={1} projectNames={{}} />,
  );
  const start = screen.getByRole("button", { name: "Start Pick a venue" });
  await user.click(start);
  expect(await screen.findByRole("alert")).toHaveTextContent(/try again/i);
  expect(start).toBeEnabled();
  await user.click(start);
  await waitFor(() => {
    expect(attempts).toBe(2);
  });
  await waitFor(() => expect(start).toBeEnabled());
  expect(screen.queryByRole("alert")).toBeNull();
});
