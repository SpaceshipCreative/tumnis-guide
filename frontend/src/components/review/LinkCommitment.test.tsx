import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test } from "vitest";

import { proposal, proposalQueue } from "../../test/msw/proposals";
import { server } from "../../test/msw/server";
import { renderRoute } from "../../test/render";

test.fails(
  "[P3-21][FR-14.2][FR-14.8] T-P3-21-07 link an existing commitment only after choosing the deadline and confirming",
  async () => {
    const item = proposal(
      "Send revised proof",
      crypto.randomUUID(),
      `thread:${crypto.randomUUID()}`,
    );
    item.payload.due_on = "2026-03-18";
    const task = {
      id: crypto.randomUUID(),
      version: 4,
      title: "Prepare the print proof",
      label: "hybrid",
      client_contact: "jo@example.org",
      due_on: "2026-03-16",
      reason: "title",
    };
    const recorder = proposalQueue([item]);
    server.use(
      http.get(`*/v1/review/${item.id}/commitments`, () =>
        HttpResponse.json({
          contact: "jo@example.org",
          items: [
            task,
            {
              ...task,
              id: crypto.randomUUID(),
              title: "Schedule kickoff",
              reason: "contact",
              due_on: null,
            },
          ],
        }),
      ),
    );
    const { user } = await renderRoute("/review", { viewport: "phone" });
    const card = await screen.findByRole("article", {
      name: "Send revised proof",
    });
    const view = within(card);
    await user.click(view.getByRole("button", { name: "Link existing" }));
    const search = await view.findByRole("searchbox", { name: "Find a task" });
    expect(card).toHaveTextContent("jo@example.org");
    const submit = view.getByRole("button", { name: "Link task" });
    expect(submit).toBeDisabled();
    await user.type(search, "print{Enter}");
    expect(view.queryByRole("radio", { name: "Schedule kickoff" })).toBeNull();
    await user.click(view.getByRole("radio", { name: task.title }));
    expect(card).toHaveTextContent("Hybrid");
    expect(card).toHaveTextContent("Human");
    const keep = view.getByRole("radio", { name: "Keep task date" });
    const proposed = view.getByRole("radio", { name: "Use proposed date" });
    expect(keep).not.toBeChecked();
    expect(proposed).not.toBeChecked();
    expect(submit).toBeDisabled();
    await user.click(keep);
    expect(submit).toBeEnabled();
    await user.click(proposed);
    await user.keyboard("{Enter}{Shift>}A{/Shift}");
    expect(recorder.writes()).toEqual([]);
    await user.click(submit);
    await waitFor(() => {
      expect(recorder.writes()).toEqual([`POST /v1/review/${item.id}/decide`]);
    });
    expect(recorder.sent[0]?.idempotencyKey).toBeTruthy();
    expect(recorder.sent[0]?.body).toEqual({
      action: "edit",
      version: item.version,
      payload: {
        link: {
          task_id: task.id,
          version: task.version,
          date_choice: "proposal",
        },
      },
    });
    await waitFor(() => {
      expect(card).not.toBeInTheDocument();
    });
  },
);
