import { screen, waitFor } from "@testing-library/react";
import { expect, test } from "vitest";

import { makeProject } from "../../test/factories";
import { projectsList } from "../../test/msw/dashboard";
import { proposalQueue } from "../../test/msw/proposals";
import { makeReviewItem } from "../../test/msw/review";
import { server } from "../../test/msw/server";
import { renderRoute } from "../../test/render";

test.fails(
  "[P3-07][FR-14.8] T-P3-07-14 p then Enter answers a project_match item",
  async () => {
    const alpha = makeProject({
      name: "Alpha",
      status: "active",
      archived_at: null,
    });
    const beta = makeProject({
      name: "Beta",
      status: "active",
      archived_at: null,
    });
    const ask = (subject: string) =>
      makeReviewItem({
        kind: "project_match",
        target_type: "thread",
        target_title: null,
        project_id: null,
        actions: ["answer", "reject", "snooze"],
        primary_action: "answer",
        payload: { subject },
      });
    const first = ask("Launch details");
    const second = ask("New brief");
    const recorder = proposalQueue([first, second]);
    server.use(projectsList([alpha, beta]));
    const { user } = await renderRoute("/review");
    await waitFor(() =>
      expect(
        screen.getByRole("article", { name: /Launch details/ }),
      ).toHaveFocus(),
    );
    await user.keyboard("p");
    const field = await screen.findByRole("searchbox", { name: /project/i });
    expect(field).toHaveFocus();
    await user.type(field, "bet");
    await screen.findByRole("option", { name: "Beta" });
    await user.keyboard("{Enter}");
    await waitFor(() =>
      expect(screen.getByRole("article", { name: /New brief/ })).toHaveFocus(),
    );
    await screen.findByRole("button", { name: /1.*Alpha/ });
    await user.keyboard("1");
    await waitFor(() => {
      expect(recorder.writes()).toEqual([
        `POST /v1/review/${first.id}/decide`,
        `POST /v1/review/${second.id}/decide`,
      ]);
    });
    expect(recorder.sent.map((s) => s.body)).toEqual(
      [beta, alpha].map((project) => ({
        action: "answer",
        payload: { project_id: project.id },
        version: 1,
      })),
    );
  },
);
