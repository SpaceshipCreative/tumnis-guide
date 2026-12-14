import { screen, waitFor } from "@testing-library/react";
import { expect, test } from "vitest";

import { makeProject } from "../../test/factories";
import { projectsList } from "../../test/msw/dashboard";
import { reviewKinds } from "../../test/msw/handlers";
import { workingHoursHandlers } from "../../test/msw/planning";
import { makeReviewItem, reviewQueue } from "../../test/msw/review";
import { server } from "../../test/msw/server";
import { Recorder } from "../../test/msw/settings";
import { renderRoute } from "../../test/render";

test.fails(
  "[P3-06][FR-14.8] T-P3-06-17 choose a project for an unmatched message at phone width",
  async () => {
    const project = makeProject({ name: "Acme", archived_at: null });
    const queue = reviewQueue([
      makeReviewItem({
        kind: "project_match",
        target_type: "thread",
        target_title: null,
        project_id: null,
        actions: ["answer", "reject", "snooze"],
        primary_action: "answer",
        payload: { subject: "Print proof", sender: "Jo" },
      }),
    ]);
    server.use(
      reviewKinds(["project_match"]),
      projectsList([project]),
      ...queue.handlers,
      ...workingHoursHandlers(new Recorder()),
    );
    const { user } = await renderRoute("/review", { viewport: "phone" });
    await user.click(
      await screen.findByRole("button", { name: "Choose project" }),
    );
    const picker = await screen.findByRole("combobox", { name: "Project" });
    await user.selectOptions(
      picker,
      await screen.findByRole("option", { name: "Acme" }),
    );
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => {
      expect(
        queue.recorder.sent.find((s) => s.method === "POST")?.body,
      ).toMatchObject({
        action: "answer",
        payload: { project_id: project.id },
      });
    });
  },
);
