import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test, vi } from "vitest";

import { connectionRow, ConnectionsFake } from "../../../test/msw/connections";
import { server } from "../../../test/msw/server";
import { Recorder } from "../../../test/msw/settings";
import { renderWithProviders } from "../../../test/render";
import { Connections } from "./Connections";

const GUILD = "100000000000000001";
const STUDIO = "100000000000000002";
const DESIGN = "100000000000000003";
const DM = "100000000000000004";
const SECRET = "synthetic-only";
const chat = connectionRow({
  account_label: "Acme chat",
  provider: "discord",
  kind: "chat",
  settings: {
    backfill_days: 2,
    sync_every_min: 10,
    allowlist: [STUDIO],
    extra: {
      guild_id: GUILD,
      conversations: [
        { id: STUDIO, name: "studio", kind: "channel" },
        { id: DESIGN, name: "design", kind: "channel" },
      ],
    },
  },
});

function setup(rows = [chat]) {
  const recorder = new Recorder();
  const fake = new ConnectionsFake(rows);
  server.use(...fake.handlers(recorder));
  const openUrl = vi.fn();
  const { user, queryClient } = renderWithProviders(
    <Connections openUrl={openUrl} />,
    { viewport: "phone" },
  );
  function checkSecret() {
    const cache = JSON.stringify([
      queryClient
        .getMutationCache()
        .getAll()
        .map((entry) => entry.state),
      queryClient
        .getQueryCache()
        .getAll()
        .map((entry) => entry.state.data),
    ]);
    expect(cache).not.toContain(SECRET);
    expect(document.body.textContent).not.toContain(SECRET);
    expect(openUrl).not.toHaveBeenCalled();
  }
  return { user, recorder, fake, checkSecret };
}

test("[P3-05][Integrations: Chat][FR-14.4] T-P3-05-08 lists channels and saves ids with the version on a phone", async () => {
  const { user, recorder } = setup();
  await user.click(await screen.findByRole("button", { name: "Details" }));
  const studio = screen.getByRole("checkbox", { name: /studio/i });
  const design = screen.getByRole("checkbox", { name: /design/i });
  expect(studio).toBeChecked();
  expect(design).not.toBeChecked();
  await user.click(studio);
  await user.click(design);
  const input = screen.getByLabelText("DM channel ID");
  const add = screen.getByRole("button", { name: "Add DM" });
  await user.type(input, "design");
  expect(add).toBeDisabled();
  await user.clear(input);
  await user.type(input, DM);
  await user.click(add);
  expect(screen.getByRole("checkbox", { name: new RegExp(DM) })).toBeChecked();
  expect(recorder.writes()).toEqual([]);
  await user.click(screen.getByRole("button", { name: "Save settings" }));
  await waitFor(() => {
    expect(recorder.writes()).toEqual([`PATCH /v1/connections/${chat.id}`]);
  });
  const patch = recorder.sent.find((sent) => sent.method === "PATCH");
  expect(patch?.idempotencyKey).toBeTruthy();
  expect(patch?.body).toMatchObject({
    settings: { ...chat.settings, allowlist: [DESIGN, DM] },
    version: chat.version,
  });
});

test("[P3-05][Integrations: Chat][FR-14.4] T-P3-05-09 the read-only wizard keeps the bot token private and discovers channels with none selected", async () => {
  const { user, recorder, fake, checkSecret } = setup([]);
  server.use(
    http.get("*/v1/connections/providers", () =>
      HttpResponse.json([
        {
          provider: "discord",
          kind: "chat",
          auth: "bot_token",
          label: "Discord",
          backfill_cap_days: 30,
          sync_every_min: 5,
          consent_notice: "Read selected conversations.",
        },
      ]),
    ),
    http.post("*/v1/connections", async ({ request }) => {
      await recorder.record(request);
      const created = {
        ...chat,
        last_success_at: null,
        settings: { allowlist: [], extra: { guild_id: GUILD } },
      };
      fake.rows.push(created);
      return HttpResponse.json(created, { status: 201 });
    }),
  );
  await user.click(screen.getByRole("button", { name: "Connect account" }));
  const dialog = within(await screen.findByRole("dialog"));
  await user.type(
    await dialog.findByLabelText("Account name"),
    chat.account_label,
  );
  const connect = dialog.getByRole("button", { name: "Connect" });
  await user.click(dialog.getByRole("checkbox", { name: /understand/i }));
  expect(connect).toBeDisabled();
  const token = dialog.getByLabelText("Bot token");
  expect(token).toHaveAttribute("type", "password");
  await user.type(token, SECRET);
  const id = dialog.getByLabelText("Server ID");
  await user.type(id, "studio");
  expect(connect).toBeDisabled();
  await user.clear(id);
  await user.type(id, GUILD);
  await user.click(connect);
  await waitFor(() => {
    expect(recorder.writes()).toEqual([
      "POST /v1/connections",
      `POST /v1/connections/${chat.id}/sync`,
    ]);
  });
  const body = recorder.sent.find(
    (sent) => sent.path === "/v1/connections" && sent.method === "POST",
  )?.body;
  expect(body).toMatchObject({
    provider: "discord",
    account_label: chat.account_label,
    bot_token: SECRET,
    consent_acknowledged: true,
    settings: { extra: { guild_id: GUILD } },
  });
  expect(
    JSON.stringify((body as { settings: unknown }).settings),
  ).not.toContain(SECRET);
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
  checkSecret();
});

test("[P3-05][Integrations: Chat][FR-14.4] T-P3-05-18 replace an expired bot token without changing the selected channels", async () => {
  const { user, recorder, checkSecret } = setup([
    { ...chat, status: "auth_required" },
  ]);
  await user.click(await screen.findByRole("button", { name: "Details" }));
  const input = screen.getByLabelText("New bot token");
  expect(input).toHaveAttribute("type", "password");
  await user.type(input, SECRET);
  await user.click(screen.getByRole("button", { name: "Replace token" }));
  await waitFor(() => {
    expect(recorder.sent.find((s) => s.method === "PATCH")?.body).toEqual({
      bot_token: SECRET,
      version: chat.version,
    });
    expect(input).toHaveValue("");
  });
  expect(screen.getByRole("checkbox", { name: /studio/i })).toBeChecked();
  checkSecret();
});

test("[P3-05][Integrations: Chat][FR-14.4] T-P3-05-36 prevent DM IDs from being misclassified as server channels before discovery", async () => {
  const other = "100000000000000005";
  const { user, recorder } = setup([
    {
      ...chat,
      settings: {
        ...chat.settings,
        allowlist: [STUDIO, other],
        extra: { ...chat.settings.extra, dm_ids: [other] },
      },
    },
  ]);
  await user.click(await screen.findByRole("button", { name: "Details" }));
  const input = screen.getByLabelText("DM channel ID");
  await user.type(input, DESIGN);
  expect(screen.getByRole("button", { name: "Add DM" })).toBeDisabled();
  await user.clear(input);
  await user.type(input, DM + "{Enter}");
  expect(recorder.writes()).toEqual([]);
  const old = screen.getByRole("checkbox", { name: new RegExp(other) });
  expect(old).toBeChecked();
  await user.click(old);
  await user.click(screen.getByRole("button", { name: "Save settings" }));
  await screen.findByText("Saved Acme chat.");
  expect(
    recorder.sent.find((sent) => sent.method === "PATCH")?.body,
  ).toMatchObject({
    settings: { allowlist: [STUDIO, DM], extra: { dm_ids: [DM] } },
    version: chat.version,
  });
});

test("[P3-05][FR-2.7] T-P3-05-38 a synced Discord account has a direct way to open Messages", async () => {
  setup([{ ...chat, last_success_at: "2026-03-09T11:00:00Z" }]);
  expect(await screen.findByRole("link", { name: "Messages" })).toHaveAttribute(
    "href",
    "/messages",
  );
});
