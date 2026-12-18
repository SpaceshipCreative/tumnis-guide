// P5-09: the plan as seen from Now, including days with no current task.
import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { act } from "react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import type { PlanItemViewOut, PlanOut } from "../../api/types.gen";
import { taskQueryOptions } from "../../lib/optimistic";
import { uiStore } from "../../stores/uiStore";
import { focusCurrent, quietFocus } from "../../test/msw/focus";
import { guardrailTasks } from "../../test/msw/guardrail";
import {
  mondayPlan,
  ninetyMinuteIssue,
  planItem,
} from "../../test/msw/planning";
import { server } from "../../test/msw/server";
import {
  createTestQueryClient,
  renderRoute,
  renderWithRouter,
} from "../../test/render";
import { GuardrailDashboard } from "./GuardrailDashboard";
import { planKey } from "./planWrites";

const DAY = "2026-03-09";
const AT = "2026-03-09T12:40:00Z";
const FINISHED = "You finished what you chose.";
const EMPTY = "Nothing planned. Re-plan?";
const PLAN = "*/v1/plan/:day";
const ACCEPT = "*/v1/plan/:day/items/:taskId/accept";
const done = planItem(1, {
  accepted_at: AT,
  status: "done",
  title: "Check the proof",
});
const suggestion = planItem(2, {
  title: "Choose a cover",
  first_action: "Open the sample pack",
  reason: "Printing starts tomorrow",
  estimate_minutes: 25,
});

const writes: string[] = [];
function record({ request }: { request: Request }) {
  const path = new URL(request.url).pathname;
  // The signed-in shell sends its existing app-open ping on every route.
  if (request.method !== "GET" && path !== "/v1/metrics/open") {
    writes.push(`${request.method} ${path}`);
  }
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-03-09T14:00:00Z")); // 10:00 New York
  uiStore.trigger.clearConflict();
  uiStore.trigger.clearNotice();
  writes.length = 0;
  server.events.on("request:start", record);
  server.use(
    focusCurrent({
      ...quietFocus(),
      level: "guardrail",
      workspace_level: "guardrail",
    }),
  );
});

afterEach(() => {
  server.events.removeListener("request:start", record);
  vi.useRealTimers();
});

function serve(items: PlanItemViewOut[], extras: Partial<PlanOut> = {}) {
  const plan = { current: mondayPlan({ items, ...extras }) };
  const reads = guardrailTasks(plan);
  server.use(
    http.get(PLAN, () => HttpResponse.json(plan.current)),
    ...reads.handlers,
  );
  return { plan, counts: reads.counts };
}

function holdResponse() {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { gate, release };
}

function now() {
  return screen.getByRole("region", { name: "Now" });
}

function button(name: string) {
  return within(now()).getByRole("button", { name });
}

test.fails(
  "[P5-09][FR-10.10] T-P5-09-01 all live choices done shows a finish at any hour",
  async () => {
    const removed = planItem(2, {
      accepted_at: AT,
      removed_at: AT,
      status: "today",
    });
    serve([done, removed]);
    await renderRoute("/", { viewport: "phone" });

    expect(screen.queryByRole("button", { name: "Close the day" })).toBeNull();
    expect(now()).toHaveTextContent(FINISHED);
    expect(now()).toHaveTextContent(done.title);
    expect(now()).not.toHaveTextContent(removed.title);
    expect(now()).not.toHaveTextContent(EMPTY);
    expect(
      within(now()).queryByRole("button", { name: /re-plan|start|accept/i }),
    ).toBeNull();
    expect(writes).toEqual([]);
  },
);

test.fails(
  "[P5-09][FR-10.10] T-P5-09-02 a finish keeps issues reachable and suggestions optional",
  async () => {
    const issue = ninetyMinuteIssue();
    if (!issue.review_item_id) throw new Error("Missing fit review");
    serve([suggestion, done], { issues: [issue] });
    const { user } = await renderRoute("/", { viewport: "laptop" });

    expect(now()).toHaveTextContent(FINISHED);
    expect(now()).not.toHaveTextContent(suggestion.title);
    expect(within(now()).queryByRole("button", { name: "Accept" })).toBeNull();
    expect(
      within(now()).getByRole("link", { name: /fit|review|proposal/i }),
    ).toHaveAttribute("href", `/review?item=${issue.review_item_id}`);
    const more = button("See other suggestions");
    more.focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByText(suggestion.title)).toBeVisible();
    expect(writes).toEqual([]);
  },
);

test.fails(
  "[P5-09][FR-10.10] T-P5-09-03 waiting choices keep the decision ahead of a finish or a proposal",
  async () => {
    const waiting = planItem(3, {
      title: "Approve the proof",
      status: "waiting_on_human",
      blocked: true,
      accepted_at: AT,
    });
    for (const items of [[done, waiting, suggestion], [waiting]]) {
      serve(items);
      const view = await renderRoute("/", { viewport: "phone" });
      expect(now()).toHaveTextContent("A decision is waiting for you.");
      expect(now()).toHaveTextContent(waiting.title);
      expect(within(now()).getByRole("link")).toHaveAttribute(
        "href",
        `/?task=${waiting.task_id}`,
      );
      expect(now()).not.toHaveTextContent(FINISHED);
      expect(now()).not.toHaveTextContent(suggestion.title);
      expect(
        within(now()).queryByRole("button", { name: /accept|start|done/i }),
      ).toBeNull();
      view.unmount();
    }
    expect(writes).toEqual([]);
  },
);

function acceptedSuggestion() {
  return { ...suggestion, accepted_at: AT, status: "today" };
}

function problem(status: number, code: string) {
  return HttpResponse.json(
    { type: "about:blank", title: code, status, code },
    { status, headers: { "Content-Type": "application/problem+json" } },
  );
}

const acceptWrite = `POST /v1/plan/${DAY}/items/${suggestion.task_id}/accept`;

test.fails(
  "[P5-09][FR-10.10][FR-4.3][REL-2] T-P5-09-04 one suggestion by position and Start only after confirmed acceptance",
  async () => {
    const later = planItem(3);
    const removed = planItem(1, { removed_at: AT });
    const { plan } = serve([later, removed, suggestion], {
      source: "fallback",
      notice: "agent_offline",
    });
    const { gate, release } = holdResponse();
    let key: string | null = null;
    server.use(
      http.post(ACCEPT, async ({ request }) => {
        key = request.headers.get("Idempotency-Key");
        await gate;
        plan.current = {
          ...plan.current,
          items: [removed, acceptedSuggestion(), later],
        };
        return HttpResponse.json(plan.current);
      }),
    );
    const queryClient = createTestQueryClient();
    await queryClient.query(taskQueryOptions(suggestion.task_id));
    const { user } = await renderRoute("/", { queryClient, viewport: "phone" });
    expect(now()).toHaveTextContent(suggestion.title);
    expect(now()).toHaveTextContent(/proposed|suggestion/i);
    expect(now()).toHaveTextContent(suggestion.reason);
    expect(now()).toHaveTextContent("Open the sample pack");
    expect(now()).toHaveTextContent("25 min");
    expect(now()).toHaveTextContent(/agent is offline/i);
    expect(now()).not.toHaveTextContent(later.title);
    expect(now()).not.toHaveTextContent(removed.title);
    expect(button("See other suggestions")).toBeEnabled();
    expect(within(now()).queryByRole("button", { name: "Start" })).toBeNull();
    expect(writes).toEqual([]);
    try {
      await user.click(button("Accept"));
      await waitFor(() => {
        expect(key).toBeTruthy();
      });
      const cached = queryClient.getQueryData<PlanOut>(planKey(DAY));
      expect(
        cached?.items.find((i) => i.task_id === suggestion.task_id)
          ?.accepted_at,
      ).toEqual(expect.any(String));
      // Even a cached task version cannot authorize a start on a pending acceptance.
      expect(
        within(now())
          .queryByRole("button", { name: "Start" })
          ?.matches(":enabled"),
      ).not.toBe(true);
      expect(
        within(now())
          .queryByRole("button", { name: "Accept" })
          ?.matches(":enabled"),
      ).not.toBe(true);
    } finally {
      release();
    }
    await waitFor(() => expect(button("Start")).toBeEnabled());
    expect(writes).toEqual([acceptWrite]);
    expect(now()).not.toHaveTextContent(later.title);
  },
);

test.fails(
  "[P5-09][FR-10.10][REL-2] T-P5-09-05 timeout and conflict restore a retryable suggestion",
  async () => {
    for (const status of [504, 409]) {
      const { plan } = serve([suggestion]);
      let attempts = 0;
      server.use(
        http.post(ACCEPT, () => {
          if (++attempts === 1)
            return problem(status, status === 409 ? "conflict" : "timeout");
          plan.current = mondayPlan({ items: [acceptedSuggestion()] });
          return HttpResponse.json(plan.current);
        }),
      );
      const view = await renderRoute("/", { viewport: "laptop" });
      await view.user.click(button("Accept"));
      expect(
        await screen.findByText(
          status === 409 ? /changed elsewhere/i : /try again/i,
        ),
      ).toBeVisible();
      expect(button("Accept")).toBeEnabled();
      expect(within(now()).queryByRole("button", { name: "Start" })).toBeNull();
      expect(
        view.queryClient.getQueryData<PlanOut>(planKey(DAY))?.items[0]
          ?.accepted_at,
      ).toBeNull();
      await view.user.click(button("Accept"));
      await waitFor(() => expect(button("Start")).toBeEnabled());
      view.unmount();
    }
    expect(writes).toEqual([
      acceptWrite,
      acceptWrite,
      acceptWrite,
      acceptWrite,
    ]);
  },
);

test.fails(
  "[P5-09][FR-10.10][REL-2] T-P5-09-06 a removed suggestion is reconciled after a 404",
  async () => {
    const { plan } = serve([suggestion]);
    server.use(
      http.post(ACCEPT, () => {
        plan.current = mondayPlan({
          items: [{ ...suggestion, removed_at: AT }],
        });
        return problem(404, "not_found");
      }),
    );
    const { user } = await renderRoute("/", { viewport: "phone" });
    await user.click(button("Accept"));
    await waitFor(() => expect(now()).toHaveTextContent(EMPTY));
    expect(now()).not.toHaveTextContent(suggestion.title);
    expect(
      within(now()).queryByRole("button", { name: /accept|start/i }),
    ).toBeNull();
    expect(writes).toEqual([acceptWrite]);
  },
);

test.fails(
  "[P5-09][FR-10.10][FR-10.6] T-P5-09-07 In progress wins and the next context loads once through the last Done",
  async () => {
    const first = planItem(1, { status: "today", accepted_at: AT });
    const running = planItem(2, { status: "in_progress", accepted_at: AT });
    const last = planItem(3, { status: "today", accepted_at: AT });
    const { counts } = serve([last, first, running]);
    const { user } = await renderRoute("/", { viewport: "laptop" });
    expect(now()).toHaveTextContent(running.title);
    expect(now()).toHaveTextContent("2 more today");
    expect(now()).not.toHaveTextContent(first.title);
    expect(now()).not.toHaveTextContent(last.title);
    await waitFor(() => {
      expect(counts.packet.get(last.task_id)).toBe(1);
    });
    expect(counts.task.get(last.task_id)).toBe(1);
    expect(writes).toEqual([]);

    await waitFor(() => expect(button("Done")).toBeEnabled());
    await user.click(button("Done"));
    for (const item of [first, last]) {
      await waitFor(() => expect(now()).toHaveTextContent(item.title));
      await waitFor(() => expect(button("Start")).toBeEnabled());
      await user.click(button("Start"));
      await waitFor(() => expect(button("Done")).toBeEnabled());
      await user.click(button("Done"));
    }
    await waitFor(() => {
      expect(within(now()).queryByRole("button", { name: "Done" })).toBeNull();
    });
    expect(counts.packet.get(last.task_id)).toBe(1);
    expect(now()).toHaveTextContent(FINISHED);
    expect(writes).toEqual(
      [running, first, first, last, last].map(
        (item) => `POST /v1/tasks/${item.task_id}/status`,
      ),
    );
  },
);

test.fails(
  "[P5-09][FR-10.10][FR-5.8] T-P5-09-08 agent work links to details and review without completing it",
  async () => {
    for (const label of ["ai", "hybrid"]) {
      for (const status of ["in_review", "in_progress"]) {
        const task = planItem(2, {
          accepted_at: AT,
          label,
          status,
          estimate_minutes: label === "ai" ? null : 30,
        });
        serve([done, task]);
        const view = await renderRoute("/", { viewport: "phone" });
        expect(now()).toHaveTextContent(task.title);
        expect(now()).toHaveTextContent(
          status === "in_review" ? /in review/i : /in progress/i,
        );
        if (status === "in_review") {
          // The plan gives a task ID, not the result's review item ID.
          expect(
            within(now()).getByRole("link", { name: /review/i }),
          ).toHaveAttribute("href", "/review?kind=result");
        } else {
          expect(
            within(now()).getByRole("link", { name: /task|open/i }),
          ).toHaveAttribute("href", `/?task=${task.task_id}`);
        }
        expect(
          within(now()).queryByRole("button", { name: /accept|start|done/i }),
        ).toBeNull();
        expect(now()).not.toHaveTextContent(FINISHED);
        view.unmount();
      }
    }
    expect(writes).toEqual([]);
  },
);

test.fails(
  "[P5-09][FR-10.10] T-P5-09-09 pending, blocked and unsupported work points to details",
  async () => {
    for (const [item, explanation] of [
      [
        planItem(1, { label: null, accepted_at: AT, status: "today" }),
        /label/i,
      ],
      [
        planItem(2, { status: "waiting_on_human", blocked: true }),
        /blocked|waiting/i,
      ],
      [planItem(3, { status: "unrecognized" }), /status|attention/i],
    ] as const) {
      serve([item]);
      const view = await renderRoute("/", { viewport: "laptop" });
      expect(now()).toHaveTextContent(item.title);
      expect(now()).toHaveTextContent(explanation);
      expect(within(now()).getByRole("link")).toHaveAttribute(
        "href",
        `/?task=${item.task_id}`,
      );
      expect(
        within(now()).queryByRole("button", { name: /accept|start|done/i }),
      ).toBeNull();
      expect(now()).not.toHaveTextContent(FINISHED);
      view.unmount();
    }
    expect(writes).toEqual([]);
  },
);

test.fails(
  "[P5-09][FR-10.10][FR-4.3] T-P5-09-10 no publication offers Today and a deliberate Re-plan",
  async () => {
    let body: unknown;
    server.use(
      http.get(PLAN, () => HttpResponse.json(null)),
      http.post("*/v1/plan/replan", async ({ request }) => {
        body = await request.json();
        return HttpResponse.json(
          { day: DAY, workflow_id: "build_plan:replan" },
          { status: 202 },
        );
      }),
    );
    const { user } = await renderRoute("/", { viewport: "phone" });
    expect(now()).toHaveTextContent(/Today['’]s plan isn['’]t ready yet\./);
    expect(now()).not.toHaveTextContent(EMPTY);
    expect(within(now()).getByRole("link", { name: /today/i })).toHaveAttribute(
      "href",
      "/tasks?status=today",
    );
    expect(writes).toEqual([]);
    await user.click(button("Re-plan"));
    await waitFor(() => {
      expect(body).toEqual({ day: DAY });
    });
    expect(writes).toEqual(["POST /v1/plan/replan"]);
  },
);

test.fails(
  "[P5-09][FR-10.10][FR-4.3] T-P5-09-11 only an empty published day without open issues offers the empty state",
  async () => {
    const removed = { ...done, removed_at: AT };
    for (const items of [[], [removed]]) {
      serve(items, { issues: [ninetyMinuteIssue({ resolved_at: AT })] });
      const view = await renderRoute("/", { viewport: "laptop" });
      expect(now()).toHaveTextContent(EMPTY);
      expect(button("Re-plan")).toBeEnabled();
      expect(now()).not.toHaveTextContent(FINISHED);
      view.unmount();
    }
    const issue = ninetyMinuteIssue();
    if (!issue.review_item_id) throw new Error("Missing fit review");
    serve([removed], { issues: [issue] });
    await renderRoute("/", { viewport: "laptop" });
    expect(now()).not.toHaveTextContent(EMPTY);
    expect(now()).not.toHaveTextContent(FINISHED);
    expect(now()).toHaveTextContent(issue.title);
    expect(
      within(now()).getByRole("link", { name: /fit|review|proposal/i }),
    ).toHaveAttribute("href", `/review?item=${issue.review_item_id}`);
    expect(writes).toEqual([]);
  },
);

test.fails(
  "[P5-09][FR-10.10] T-P5-09-12 pending reads hold space and an unavailable plan retries the read only",
  async () => {
    const { gate: pending, release: finishRead } = holdResponse();
    server.use(
      http.get(PLAN, async () => {
        await pending;
        return HttpResponse.json(null);
      }),
    );
    try {
      for (const day of [undefined, DAY]) {
        const view = await renderWithRouter(
          <GuardrailDashboard planDay={day} />,
        );
        expect(now()).not.toHaveTextContent(EMPTY);
        expect(now()).not.toHaveTextContent(FINISHED);
        expect(within(now()).queryByRole("button")).toBeNull();
        view.unmount();
      }
    } finally {
      finishRead();
    }

    server.use(http.get(PLAN, () => problem(500, "internal")));
    const { user } = await renderRoute("/", { viewport: "laptop" });
    expect(now()).toHaveTextContent("Today's plan could not be loaded.");
    expect(now()).not.toHaveTextContent(EMPTY);
    const { gate, release } = holdResponse();
    server.use(
      http.get(PLAN, async () => {
        await gate;
        return HttpResponse.json(mondayPlan({ items: [done] }));
      }),
    );
    try {
      await user.click(button("Retry"));
      expect(now()).not.toHaveTextContent(EMPTY);
      expect(now()).not.toHaveTextContent(FINISHED);
    } finally {
      release();
    }
    await waitFor(() => expect(now()).toHaveTextContent(FINISHED));
    expect(writes).toEqual([]);
  },
);

test.fails(
  "[P5-09][FR-10.10] T-P5-09-13 a failed refresh discloses stale data and withholds completion",
  async () => {
    serve([done]);
    const { queryClient, user } = await renderRoute("/", { viewport: "phone" });
    await waitFor(() => {
      expect(queryClient.isFetching({ queryKey: planKey(DAY) })).toBe(0);
    });
    server.use(http.get(PLAN, () => problem(503, "unavailable")));
    await act(() => queryClient.invalidateQueries({ queryKey: planKey(DAY) }));
    expect(queryClient.getQueryData<PlanOut>(planKey(DAY))?.items).toEqual([
      done,
    ]);
    await waitFor(() => {
      expect(now()).toHaveTextContent(
        /stale|out of date|could not|last known/i,
      );
    });
    expect(now()).toHaveTextContent(
      /stale|out of date|could not (refresh|update)|last known/i,
    );
    expect(now()).not.toHaveTextContent(FINISHED);
    expect(now()).not.toHaveTextContent(EMPTY);
    serve([done]);
    await user.click(button("Retry"));
    await waitFor(() => expect(now()).toHaveTextContent(FINISHED));
    expect(writes).toEqual([]);
  },
);

test.fails(
  "[P5-09][FR-10.10] T-P5-09-14 reopening and local midnight clear an obsolete finish",
  async () => {
    vi.useRealTimers();
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    vi.setSystemTime(new Date("2026-03-10T03:59:30Z")); // Monday 23:59 in New York
    const { plan } = serve([done]);
    const days: string[] = [];
    server.use(
      http.get(PLAN, ({ params }) => {
        days.push(String(params.day));
        return HttpResponse.json(params.day === DAY ? plan.current : null);
      }),
    );
    const { queryClient } = await renderRoute("/", { viewport: "laptop" });
    expect(days[0]).toBe(DAY);
    expect(now()).toHaveTextContent(FINISHED);
    plan.current = mondayPlan({ items: [{ ...done, status: "backlog" }] });
    await act(() => queryClient.invalidateQueries({ queryKey: planKey(DAY) }));
    await waitFor(() => expect(button("Start")).toBeEnabled());
    expect(now()).not.toHaveTextContent(FINISHED);
    plan.current = mondayPlan({ items: [done] });
    await act(() => queryClient.invalidateQueries({ queryKey: planKey(DAY) }));
    await waitFor(() => expect(now()).toHaveTextContent(FINISHED));
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    await waitFor(() => expect(now()).toHaveTextContent(/isn['’]t ready yet/));
    expect(days.at(-1)).toBe("2026-03-10");
    expect(now()).not.toHaveTextContent(FINISHED);
    expect(writes).toEqual([]);
  },
);

test.fails(
  "[P5-09][FR-10.10][REL-2] T-P5-09-15 failed Done keeps the current task and a retry",
  async () => {
    const running = { ...done, status: "in_progress" };
    serve([running]);
    let body: unknown;
    server.use(
      http.post("*/v1/tasks/:taskId/status", async ({ request }) => {
        body = await request.json();
        return problem(503, "unavailable");
      }),
    );
    const { user, queryClient } = await renderRoute("/", { viewport: "phone" });
    await waitFor(() => expect(button("Done")).toBeEnabled());
    await user.click(button("Done"));
    await waitFor(() => {
      expect(queryClient.isMutating()).toBe(0);
    });
    // guardrailTasks returns task version 3. The plan item has its own version 1.
    expect(body).toEqual({ to: "done", version: 3 });
    expect(writes).toEqual([`POST /v1/tasks/${running.task_id}/status`]);
    expect(now()).toHaveTextContent(running.title);
    expect(now()).not.toHaveTextContent(FINISHED);
    expect(button("Done")).toBeEnabled();
    expect(
      screen.getByText(/try again|could not (save|complete|mark)/i),
    ).toBeVisible();
  },
);
