import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test } from "vitest";

import { server } from "../../test/msw/server";
import { renderRoute } from "../../test/render";

test.fails(
  "[P3-16][FR-14.1][FR-2.6][UX-11] T-P3-16-04 read saved notes and actions from Messages on a phone",
  async () => {
    const id = "00000000-0000-4000-8000-000000000055";
    const project = "00000000-0000-4000-8000-000000000066";
    const meeting = {
      id,
      title: "Weekly sync",
      provider: "granola",
      occurred_at: "2026-03-09T11:00:00Z",
      action_count: 1,
      project_id: project,
      project_name: "North Studio",
    };
    const notes = "<b>Use the large logo.</b>";
    server.use(
      http.get("/v1/messages", () =>
        HttpResponse.json({ items: [], next_cursor: null }),
      ),
      http.get("/v1/meeting-notes", () =>
        HttpResponse.json({ items: [meeting], next_cursor: null }),
      ),
      http.get(`/v1/meeting-notes/${id}`, () =>
        HttpResponse.json({
          body_text: notes,
          attendees: ["jo@example.org"],
          action_items: ["Send print proof"],
          provider_url: "javascript:alert(1)",
        }),
      ),
    );
    const { user } = await renderRoute("/messages", { viewport: "phone" });
    const main = within(screen.getByRole("main"));
    await user.click(
      await main.findByRole("button", { name: "Meeting notes" }),
    );
    await user.click(await main.findByRole("button", { name: /Weekly sync/ }));
    expect(await main.findByText(notes)).toBeVisible();
    expect(main.getByText("jo@example.org")).toBeVisible();
    expect(main.getByText("Send print proof")).toBeVisible();
    expect(main.getByRole("link", { name: /North Studio/ })).toHaveAttribute(
      "href",
      expect.stringContaining(`/projects/${project}`),
    );
    expect(main.getAllByRole("link")).toHaveLength(1);
    expect(screen.getByRole("banner")).toContainElement(
      screen.getByRole("link", { name: "Messages" }),
    );
  },
);
