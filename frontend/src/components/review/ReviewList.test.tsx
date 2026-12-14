import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test } from "vitest";

import { proposal, proposalQueue } from "../../test/msw/proposals";
import { server } from "../../test/msw/server";
import { renderRoute } from "../../test/render";

test.fails(
  "[P3-07][UX-2] T-P3-07-12 Enter accepts the focused proposal",
  async () => {
    for (const viewport of ["phone", "laptop"] as const) {
      const item = proposal(
        "Send revised timeline",
        crypto.randomUUID(),
        `note:${crypto.randomUUID()}`,
      );
      const recorder = proposalQueue([item]);
      const view = await renderRoute("/review", { viewport });
      await waitFor(() =>
        expect(
          screen.getByRole("article", { name: /Send revised timeline/ }),
        ).toHaveFocus(),
      );
      await view.user.keyboard("{Enter}");
      expect(await screen.findByRole("button", { name: "Undo" })).toBeVisible();
      expect(
        screen.queryByRole("article", { name: /Send revised timeline/ }),
      ).toBeNull();
      expect(recorder.writes()).toEqual([`POST /v1/review/${item.id}/decide`]);
      expect(recorder.sent[0]?.idempotencyKey).toBeTruthy();
      expect(recorder.sent[0]?.body).toEqual({ action: "accept", version: 1 });
      view.unmount();
    }
  },
);

test.fails(
  "[P3-07][FR-14.2][UX-9] T-P3-07-30 inspect the source, edit and undo the resulting decision",
  async () => {
    const source = `thread:${crypto.randomUUID()}`;
    const item = proposal("Send quote", crypto.randomUUID(), source);
    const recorder = proposalQueue([item]);
    const contextId = String(item.payload.context_item_id);
    const text = "Please send a quote. <strong>Thank you!</strong>";
    server.use(
      http.get(`*/v1/integrations/context-items/${contextId}`, () =>
        HttpResponse.json({
          id: contextId,
          title: "Quote request",
          source_key: source,
          source_at: null,
          tainted: true,
          text,
        }),
      ),
      http.post("*/v1/review/undo", async ({ request }) => {
        await recorder.record(request);
        return HttpResponse.json({ items: [{ ...item, version: 3 }] });
      }),
    );
    const { user } = await renderRoute("/review");
    await screen.findByRole("article");
    const card = screen.getByRole("article", { name: /Send quote/ });
    await waitFor(() => expect(card).toHaveFocus());
    await user.keyboard("o");
    expect(await screen.findByText(text)).toBeVisible();
    await user.keyboard("e");
    const title = await screen.findByRole("textbox", { name: /title/i });
    await user.clear(title);
    await user.type(title, "Send estimate{Enter}");
    const undo = await screen.findByRole("button", { name: "Undo" });
    expect(recorder.sent[0]?.body).toMatchObject({
      action: "edit",
      version: 1,
      payload: {
        title: "Send estimate",
        label: "human",
        estimate_minutes: 20,
        first_action: "Read the client brief",
      },
    });
    await user.click(undo);
    await waitFor(() => {
      expect(recorder.writes()).toEqual([
        `POST /v1/review/${item.id}/decide`,
        "POST /v1/review/undo",
      ]);
    });
    expect(recorder.sent.at(-1)?.body).toEqual({
      items: [{ id: item.id, version: 2 }],
    });
  },
);
