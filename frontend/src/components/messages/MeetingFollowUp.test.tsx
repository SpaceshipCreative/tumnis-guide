import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test } from "vitest";

import { makeTask } from "../../test/factories";
import { server } from "../../test/msw/server";
import { renderRoute } from "../../test/render";

test.fails(
  "[P3-17][FR-2.6][FR-14.2][J5][UX-11] T-P3-17-03 review a meeting action before tracking it and reopen the resulting task",
  async () => {
    const id = "00000000-0000-4000-8000-000000000055";
    const project = "00000000-0000-4000-8000-000000000066";
    const action = "00000000-0000-5000-8000-000000000077";
    const task = makeTask({ project_id: project });
    const title = "Send print proof";
    const meeting = {
      id,
      title: "Press check",
      provider: "granola",
      occurred_at: "2026-03-09T11:00:00Z",
      action_count: 1,
      project_id: project,
      project_name: "North Studio",
    };
    const writes: unknown[] = [];
    server.use(
      http.get("/v1/messages", () =>
        HttpResponse.json({ items: [], next_cursor: null }),
      ),
      http.get("/v1/meeting-notes", () =>
        HttpResponse.json({ items: [meeting], next_cursor: null }),
      ),
      http.get(`/v1/meeting-notes/${id}`, () =>
        HttpResponse.json({
          attendees: ["jo@example.org", "mia@example.com"],
          action_items: [title],
          body_text: "Approval pending",
          provider_url: null,
          follow_up: {
            project_id: project,
            contacts: ["jo@example.org", "example.com"],
            actions: [
              { id: action, title, task_id: writes.length ? task.id : null },
            ],
          },
        }),
      ),
      http.post(`/v1/projects/${project}/follow-ups`, async ({ request }) => {
        writes.push(await request.json());
        return HttpResponse.json(task, { status: 201 });
      }),
    );
    const { user } = await renderRoute("/messages", { viewport: "phone" });
    const main = within(screen.getByRole("main"));
    await user.click(
      await main.findByRole("button", { name: "Meeting notes" }),
    );
    await user.click(await main.findByRole("button", { name: /Press check/ }));
    const follow = await main.findByRole("button", { name: /Follow up/ });
    await user.click(follow);
    const review = within(screen.getByRole("dialog"));
    expect(review.getByText(/North Studio/)).toBeVisible();
    expect(review.getByLabelText("Request or next step")).toHaveValue(title);
    expect(review.getByLabelText("Follow up by")).toHaveValue("");
    await user.click(review.getByRole("button", { name: "Cancel" }));
    expect(writes).toEqual([]);
    await user.click(follow);
    const form = within(screen.getByRole("dialog"));
    await user.selectOptions(form.getByLabelText("Client"), "example.com");
    await user.type(form.getByLabelText("Request or next step"), " today");
    await user.type(form.getByLabelText("Follow up by"), "2026-03-18");
    await user.click(form.getByRole("button", { name: "Create task" }));
    const open = await main.findByRole("link", { name: /Open task/ });
    expect(open).toHaveAttribute(
      "href",
      expect.stringContaining(`task=${task.id}`),
    );
    expect(main.queryByRole("button", { name: /Follow up/ })).toBeNull();
    expect(writes).toEqual([
      {
        title: "Send print proof today",
        contact: "example.com",
        due_on: "2026-03-18",
        meeting: { note_id: id, action_id: action },
      },
    ]);
  },
);
