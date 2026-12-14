import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test } from "vitest";

import { connectionRow, ConnectionsFake } from "../../../test/msw/connections";
import { server } from "../../../test/msw/server";
import { Recorder } from "../../../test/msw/settings";
import { renderWithProviders } from "../../../test/render";
import { Connections } from "./Connections";

test.fails(
  "[P3-04][SAAS-2] T-P3-04-11 Granola explains what will sync, requires consent and offers a connection test",
  async () => {
    const fake = new ConnectionsFake([
      connectionRow({
        provider: "granola",
        account_label: "Studio",
        kind: "notes",
        status: "ok",
      }),
    ]);
    server.use(
      ...fake.handlers(new Recorder()),
      http.get("*/v1/connections/providers", () =>
        HttpResponse.json([
          {
            provider: "granola",
            label: "Granola",
            kind: "notes",
            auth: "oauth",
            backfill_cap_days: 30,
            consent_notice: "Granola records and summarizes meetings.",
            sync_every_min: 30,
          },
        ]),
      ),
    );
    const { user } = renderWithProviders(<Connections />, {
      viewport: "phone",
    });
    const card = await screen.findByRole("group", { name: "Studio" });
    await user.click(screen.getByRole("button", { name: "Connect account" }));
    const box = within(await screen.findByRole("dialog"));
    await box.findByText(/Granola records and summarizes meetings/);
    await user.type(
      box.getByRole("textbox", { name: "Account name" }),
      "Client calls",
    );
    const connect = box.getByRole("button", { name: "Connect" });
    expect(connect).toBeDisabled();
    await user.click(box.getByRole("checkbox"));
    expect(connect).toBeEnabled();
    expect(box.getByText(/transcripts/i)).toBeInTheDocument();
    expect(within(card).getByText(/recording consent/i)).toBeInTheDocument();
    expect(
      within(card).getByRole("button", { name: "Test connection" }),
    ).toBeEnabled();
  },
);
