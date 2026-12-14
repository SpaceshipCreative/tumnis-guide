import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test } from "vitest";

import { proposal, proposalQueue } from "../../test/msw/proposals";
import { server } from "../../test/msw/server";
import { renderRoute } from "../../test/render";

test.fails(
  "[P3-07][FR-6.2] T-P3-07-13 Shift+A accepts the group except duplicates",
  async () => {
    const sourceKey = `note:${crypto.randomUUID()}`;
    const project = crypto.randomUUID();
    const next = proposal("Send revised timeline", project, sourceKey);
    const duplicate = proposal(
      "Update pricing page copy",
      project,
      sourceKey,
      true,
    );
    const other = proposal(
      "Check test plan",
      project,
      `thread:${crypto.randomUUID()}`,
    );
    const recorder = proposalQueue([next, other, duplicate]);
    server.use(
      http.post("*/v1/review/bulk", async ({ request }) => {
        await recorder.record(request);
        return HttpResponse.json({
          items: [{ ...next, decision: "accept", version: 2 }],
        });
      }),
    );
    const { user } = await renderRoute("/review");
    expect(
      await screen.findByText(/Looks like .*Existing copy update/),
    ).toBeVisible();
    await waitFor(() =>
      expect(
        screen.getByRole("article", { name: /Send revised timeline/ }),
      ).toHaveFocus(),
    );
    await user.keyboard("{Shift>}A{/Shift}");
    await waitFor(() => {
      expect(recorder.writes()).toEqual(["POST /v1/review/bulk"]);
    });
    expect(recorder.sent[0]?.body).toMatchObject({
      action: "accept",
      source_key: sourceKey,
      exclude: [duplicate.target_id],
    });
    expect(recorder.sent[0]?.idempotencyKey).toBeTruthy();
    expect(screen.getByText("Check test plan")).toBeVisible();
    expect(screen.getByText("Update pricing page copy")).toBeVisible();
  },
);
