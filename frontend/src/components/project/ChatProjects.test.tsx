// Channel IDs stay strings, including when they exceed JavaScript's safe integers.
import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test } from "vitest";

import { makeProject } from "../../test/factories";
import { ProjectFake } from "../../test/msw/project";
import { server } from "../../test/msw/server";
import { renderRoute } from "../../test/render";

const channel = "111111111111111111";

test.fails(
  "[P3-05][FR-2.7] T-P3-05-29 link a Discord channel in the rail without changing other links",
  async () => {
    const project = makeProject({
      version: 4,
      links: [{ kind: "person", value: "jo@example.org", name: "Jo" }],
    });
    const fake = new ProjectFake({ project });
    server.use(...fake.handlers);
    const { user } = await renderRoute(`/projects/${project.id}?view=tasks`, {
      viewport: "phone",
    });
    await user.click(await screen.findByRole("button", { name: "Context" }));
    const rail = within(screen.getByRole("dialog", { name: "Context" }));
    await user.click(await rail.findByRole("button", { name: /^Connections/ }));
    const ids = rail.getByRole("textbox", { name: /Discord channel IDs/i });
    await user.type(ids, "general");
    const save = rail.getByRole("button", { name: "Save connections" });
    expect(save).toBeDisabled();
    await user.clear(ids);
    await user.type(ids, channel);
    await user.click(save);
    await waitFor(() => {
      expect(fake.recorder.sent).toHaveLength(1);
    });
    expect(fake.recorder.sent[0]?.body).toMatchObject({
      version: 4,
      links: [...project.links, { kind: "chat_channel", value: channel }],
    });
  },
);

test.fails(
  "[P3-05][FR-2.6] T-P3-05-30 project Inbox can follow up on chat without email clients",
  async () => {
    const project = makeProject({ name: "Print" });
    const fake = new ProjectFake({ project, tasks: [] });
    const path = `/v1/projects/${project.id}`;
    const message = {
      id: "00000000-0000-4000-8000-000000000002",
      contact: `discord:${channel}`,
      from_addr: "jo (333333333333333333)",
      subject: "Studio",
      preview: "Please send a proof.",
      received_at: "2026-03-09T11:00:00Z",
      provider_url: null,
      task_id: null,
    };
    server.use(
      http.get(path, () =>
        HttpResponse.json({
          ...project,
          links: [{ kind: "chat_channel", value: channel }],
        }),
      ),
      http.get(`${path}/inbox`, () =>
        HttpResponse.json({ items: [], next_cursor: null }),
      ),
      http.get(`${path}/client-messages`, () =>
        HttpResponse.json({ items: [message], next_cursor: null }),
      ),
      ...fake.handlers,
    );
    const { user } = await renderRoute(`/projects/${project.id}?view=inbox`, {
      viewport: "laptop",
    });
    await screen.findByRole("region", { name: "Clients" });
    const messages = within(screen.getByRole("region", { name: "Messages" }));
    expect(await messages.findByText(message.preview)).toBeVisible();
    await user.click(messages.getByRole("button", { name: "Follow up" }));
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByLabelText("Client")).toHaveValue(message.contact);
    expect(dialog.getByRole("option")).toHaveTextContent(/Discord/i);
  },
);
