import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test } from "vitest";

import { makeProject, makeTask } from "../../test/factories";
import { server } from "../../test/msw/server";
import { ProjectFake } from "../../test/msw/project";
import { renderRoute } from "../../test/render";

test.fails(
  "[P3-15][FR-2.6][SAF-1] T-P3-15-03 review an incoming request as text and explicitly link its follow-up",
  async () => {
    const project = makeProject({
      name: "Launch",
      links: [{ kind: "domain", value: "example.com" }],
    });
    const fake = new ProjectFake({ project, tasks: [] });
    const message = {
      id: "00000000-0000-4000-8000-000000000001",
      contact: "example.com",
      from_addr: "jo@example.com",
      subject: "Can we move the launch?",
      preview: "<b>Friday?</b>",
      received_at: "2026-03-09T11:00:00Z",
      provider_url: "javascript:alert(1)",
      task_id: null,
    };
    const path = `/v1/projects/${project.id}`;
    const writes: unknown[] = [];
    server.use(
      ...fake.handlers,
      http.get(`${path}/inbox`, () =>
        HttpResponse.json({ items: [], next_cursor: null }),
      ),
      http.get(`${path}/client-messages`, () =>
        HttpResponse.json({ items: [message], next_cursor: null }),
      ),
      http.post(`${path}/follow-ups`, async ({ request }) => {
        writes.push(await request.json());
        return HttpResponse.json(makeTask({ project_id: project.id }), {
          status: 201,
        });
      }),
    );
    const { user } = await renderRoute(`/projects/${project.id}?view=inbox`, {
      viewport: "phone",
    });
    const messages = within(
      await screen.findByRole("region", { name: "Messages" }),
    );
    expect(await messages.findByText(message.preview)).toBeVisible();
    expect(messages.queryByRole("link")).toBeNull();
    await user.click(messages.getByRole("button", { name: "Follow up" }));
    expect(writes).toHaveLength(0);
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByLabelText("Request or next step")).toHaveValue(
      message.subject,
    );
    await user.click(dialog.getByRole("button", { name: "Create task" }));
    expect(await screen.findByText("No proposals yet")).toBeVisible();
    expect(writes).toEqual([
      expect.objectContaining({
        title: message.subject,
        contact: message.contact,
        message_id: message.id,
        due_on: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/) as unknown,
      }),
    ]);
  },
);
