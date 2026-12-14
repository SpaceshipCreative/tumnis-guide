import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { test, expect } from "vitest";

import { ConnectionsFake, connectionRow } from "../../../test/msw/connections";
import { server } from "../../../test/msw/server";
import { Recorder } from "../../../test/msw/settings";
import { renderWithProviders } from "../../../test/render";
import { Connections } from "./Connections";

test.fails(
  "[P3-03][FR-14.4][FR-14.9] T-P3-03-18 Inbox Zero requires a self-hosted server and mailbox before read-only sign-in",
  async () => {
    const fake = new ConnectionsFake([
      connectionRow({
        provider: "inbox_zero",
        account_label: "Studio",
        status: "ok",
        settings: {
          extra: {
            mailbox: "me@example.org",
            server_url: "https://mail.example.org/mcp",
          },
        },
      }),
    ]);
    server.use(
      ...fake.handlers(new Recorder()),
      http.get("*/v1/connections/providers", () =>
        HttpResponse.json([
          {
            provider: "inbox_zero",
            kind: "email",
            label: "Inbox Zero",
            auth: "oauth",
            consent_notice: null,
            backfill_cap_days: null,
            sync_every_min: 5,
          },
        ]),
      ),
    );
    const { user } = renderWithProviders(<Connections />, {
      viewport: "phone",
    });
    const card = within(await screen.findByRole("group", { name: "Studio" }));
    await user.click(screen.getByRole("button", { name: "Connect account" }));
    const dialog = within(await screen.findByRole("dialog"));
    await user.type(
      await dialog.findByRole("textbox", { name: "Account name" }),
      "My work",
    );
    const connect = dialog.getByRole("button", { name: "Connect" });
    expect(connect).toBeDisabled();
    await user.type(
      dialog.getByRole("textbox", { name: "Inbox Zero URL" }),
      "https://mail.example.org",
    );
    await user.type(
      dialog.getByRole("textbox", { name: "Mailbox email" }),
      "team@example.com",
    );
    expect(connect).toBeEnabled();
    expect(dialog.getByText(/read-only/i)).toBeInTheDocument();
    expect(card.getByRole("button", { name: "Test connection" })).toBeEnabled();
    expect(card.getByRole("link", { name: "Messages" })).toHaveAttribute(
      "href",
      "/messages",
    );
  },
);
