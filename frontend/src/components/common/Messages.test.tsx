import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test } from "vitest";

import { server } from "../../test/msw/server";
import { renderRoute } from "../../test/render";

test.fails(
  "[P3-16][FR-2.6][UX-11] T-P3-16-02 the sidebar count follows opening and marking a client message unread",
  async () => {
    let read = false;
    const id = "00000000-0000-4000-8000-000000000055";
    const project = "00000000-0000-4000-8000-000000000066";
    const text = "<strong>Could you deliver by Tuesday?</strong>";
    const message = () => ({
      id,
      project_id: project,
      project_name: "North Studio",
      contact: "example.org",
      subject: "New delivery date",
      from_addr: "jo@example.org",
      received_at: "2026-03-09T11:00:00Z",
      preview: "Could you deliver…",
      task_id: null,
      provider_url: null,
      is_read: read,
    });
    server.use(
      http.get("/v1/messages/unread-count", () =>
        HttpResponse.json({ count: read ? 0 : 1 }),
      ),
      http.get("/v1/messages", ({ request }) =>
        HttpResponse.json({
          items:
            read &&
            new URL(request.url).searchParams.get("unread_only") === "true"
              ? []
              : [message()],
          next_cursor: null,
        }),
      ),
      http.get(`/v1/messages/${id}`, () =>
        HttpResponse.json({ ...message(), body_text: text }),
      ),
      http.post(`/v1/messages/${id}/read`, async ({ request }) => {
        read = ((await request.json()) as { is_read: boolean }).is_read;
        return HttpResponse.json({ is_read: read });
      }),
    );
    const { user, router } = await renderRoute("/", { viewport: "laptop" });
    const nav = within(screen.getByRole("navigation", { name: "Primary" }));
    const link = await nav.findByRole("link", { name: /Messages.*1 unread/i });
    await user.click(link);
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/messages");
    });
    const main = within(screen.getByRole("main"));
    const subject = await main.findByRole("button", {
      name: /New delivery date/,
    });
    expect(read).toBe(false);
    expect(main.getByRole("link", { name: /North Studio/ })).toHaveAttribute(
      "href",
      expect.stringContaining(`/projects/${project}`),
    );
    await user.click(subject);
    expect(await main.findByText(text)).toBeVisible();
    await waitFor(() => {
      expect(link).toHaveAccessibleName("Messages");
    });
    await user.click(main.getByRole("button", { name: "Mark unread" }));
    await waitFor(() => {
      expect(link).toHaveAccessibleName(/Messages.*1 unread/i);
    });
    expect(read).toBe(false);
  },
);
