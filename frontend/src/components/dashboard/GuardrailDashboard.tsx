// Guardrail (P4-01, P5-09) offers one action at a time. Only accepted work counts
// toward the finish. Opening the dashboard and preparing the next task are read-only.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";

import { focusGetCurrentQueryKey } from "../../api/@tanstack/react-query.gen";
import type {
  FocusCurrentOut,
  PlanIssueOut,
  PlanItemViewOut,
} from "../../api/types.gen";
import { zFocusCurrentOut } from "../../api/zod.gen";
import { ApiError, apiWrite, ConflictError, useWrite } from "../../lib/fetch";
import { canStart, guardrailState } from "../../lib/levelRules";
import { taskQueryKey } from "../../lib/optimistic";
import { prefetchTaskContext, taskContextQueries } from "../../lib/prefetch";
import { uiStore } from "../../stores/uiStore";
import { Card } from "../common/Card";
import {
  badge,
  BUTTON_PRIMARY,
  BUTTON_QUIET,
  BUTTON_SECONDARY,
} from "../common/ui";
import { CalendarStrip } from "./CalendarStrip";
import { formatMinutes } from "./format";
import { NOTICE_TEXT } from "./TodayPanel";
import { accepted, usePlanAction, useReplan } from "./planWrites";
import { planQuery, todayQuery } from "./queries";

const LABEL_TEXT: Record<string, string> = {
  human: "Human",
  ai: "AI",
  hybrid: "Hybrid",
};

// The untrusted-data wrapper a packet puts around outside text (P2-08); the card shows
// only the text, which React renders as text.
const UNTRUSTED_TAG = /<\/?untrusted-data\b[^>]*>/g;

/** The linked context items' text, from the task's packet. */
function contextTexts(body: Record<string, unknown> | undefined): string[] {
  const items = body?.context_items;
  if (!Array.isArray(items)) return [];
  return items
    .map((item: unknown) => {
      const rendered = (item as { rendered?: unknown } | null)?.rendered;
      return typeof rendered === "string"
        ? rendered.replace(UNTRUSTED_TAG, "").trim()
        : "";
    })
    .filter((text) => text !== "");
}

function primaryAction(
  item: PlanItemViewOut,
): { to: "in_progress" | "done"; text: string } | null {
  if (canStart(item)) {
    return { to: "in_progress", text: "Start" };
  }
  if (
    !item.blocked &&
    item.status === "in_progress" &&
    item.label === "human"
  ) {
    return { to: "done", text: "Done" };
  }
  return null;
}

function TaskSummary({ item }: { item: PlanItemViewOut }) {
  const facts = [
    item.project_name,
    item.label === null ? null : (LABEL_TEXT[item.label] ?? item.label),
    item.estimate_minutes === null || item.label === "ai"
      ? null
      : formatMinutes(item.estimate_minutes),
  ].filter((f): f is string => f !== null);

  return (
    <>
      <div className="flex min-w-0 flex-col gap-1">
        <h3 className="text-lg font-semibold break-words">{item.title}</h3>
        <p className="text-sm text-muted">{facts.join(" · ")}</p>
      </div>
      {item.first_action !== null && (
        <p className="text-sm break-words">{`First step: ${item.first_action}`}</p>
      )}
    </>
  );
}

function attentionReason(item: PlanItemViewOut) {
  if (item.blocked || item.status === "waiting_on_human")
    return "Waiting for a decision";
  if (item.label === null) return "Choose a label to continue.";
  if (item.status === "in_progress") return "In progress";
  if (item.status === "done") return "Already done";
  return "This task needs attention.";
}

function TaskDecision({ item }: { item: PlanItemViewOut }) {
  if (item.status === "in_review") {
    return (
      <>
        <p className="text-sm">In review</p>
        <Link
          className={`${BUTTON_SECONDARY} self-start`}
          to="/review"
          search={{ kind: "result" }}
        >
          Review result
        </Link>
      </>
    );
  }
  return (
    <>
      <p className="text-sm">{attentionReason(item)}</p>
      <Link
        className={`${BUTTON_SECONDARY} self-start`}
        to="/"
        search={{ task: item.task_id }}
      >
        Open task
      </Link>
    </>
  );
}

// When a write replaces its button, keep keyboard focus in Now until the next
// action is ready. If the user moved elsewhere in the meantime, leave focus there.
function useNowFocus() {
  const container = useRef<HTMLDivElement>(null);
  function hold() {
    container.current?.focus({ preventScroll: true });
  }
  function restore(node: HTMLElement | null) {
    if (node && document.activeElement === container.current) node.focus();
  }
  return { container, hold, restore };
}

function GuardrailCard({
  item,
  day,
  focus,
}: {
  item: PlanItemViewOut;
  day: string;
  focus: ReturnType<typeof useNowFocus>;
}) {
  const queryClient = useQueryClient();
  const queries = taskContextQueries(item.task_id);
  const task = useQuery(queries.task);
  const packet = useQuery(queries.packet);
  const change = useWrite<
    { to: string; version: number; idempotencyKey?: string },
    unknown
  >({
    mutationFn: ({ to, version, idempotencyKey }) =>
      apiWrite({
        kind: "update",
        method: "POST",
        path: `/tasks/${item.task_id}/status`,
        body: { to },
        version,
        idempotencyKey,
      }),
    onError: (error) => {
      if (error instanceof ConflictError) {
        uiStore.trigger.showConflict({ entity: "task" });
      }
    },
    // The plan and Today move on; the next card's prepared reads stay as they are.
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: planQuery(day).queryKey }),
        queryClient.invalidateQueries({ queryKey: todayQuery().queryKey }),
        queryClient.invalidateQueries({ queryKey: queries.task.queryKey }),
        queryClient.invalidateQueries({ queryKey: focusGetCurrentQueryKey() }),
      ]),
  });
  const action = primaryAction(item);
  // A live refresh can arrive between focus and Enter. Keep the displayed task
  // actionable while its status matches the plan. The server checks its version.
  const version = task.data?.version;
  const disabled =
    change.isPending ||
    task.isError ||
    version === undefined ||
    task.data?.status !== item.status;
  const context = contextTexts(packet.data?.body);
  return (
    <article data-testid="today-item" className="flex min-w-0 flex-col gap-3">
      <TaskSummary item={item} />
      {context.length > 0 && (
        <ul aria-label="Linked context" className="flex flex-col gap-1 text-sm">
          {context.map((text, i) => (
            <li
              key={i}
              className="rounded border border-border px-2 py-1 break-words"
            >
              {text}
            </li>
          ))}
        </ul>
      )}
      {change.isError && !(change.error instanceof ConflictError) && (
        <p role="alert" className="text-sm text-danger">
          We could not save that change. Try again.
        </p>
      )}
      {action === null ? (
        <TaskDecision item={item} />
      ) : (
        <div className="flex gap-2">
          <button
            type="button"
            className={`${BUTTON_PRIMARY} flex-1 md:flex-none`}
            ref={disabled ? undefined : focus.restore}
            disabled={disabled}
            onClick={() => {
              if (disabled) return;
              focus.hold();
              change.mutate({ to: action.to, version });
            }}
          >
            {action.text}
          </button>
        </div>
      )}
    </article>
  );
}

function FitDecision({ issue }: { issue: PlanIssueOut }) {
  return issue.review_item_id ? (
    <Link
      className={`${BUTTON_QUIET} self-start wrap-anywhere`}
      to="/review"
      search={{ item: issue.review_item_id }}
    >
      Review fit for {issue.title}
    </Link>
  ) : (
    <Link
      className={`${BUTTON_QUIET} self-start wrap-anywhere`}
      to="/"
      search={{ task: issue.task_id }}
    >
      Check fit for {issue.title}
    </Link>
  );
}

function OtherSuggestions({
  items,
  onAccept,
}: {
  items: PlanItemViewOut[];
  onAccept: (item: PlanItemViewOut) => void;
}) {
  const [open, setOpen] = useState(false);
  if (!items.length) return null;
  return (
    <div>
      <button
        type="button"
        className={BUTTON_QUIET}
        aria-expanded={open}
        onClick={() => {
          setOpen(!open);
        }}
      >
        {open ? "Hide other suggestions" : "See other suggestions"}
      </button>
      {open && (
        <ul className="divide-y divide-border text-sm">
          {items.map((item) => (
            <li
              key={item.id}
              className="flex flex-wrap items-center justify-between gap-2 py-1"
            >
              <Link
                className={`${BUTTON_QUIET} min-w-0 wrap-anywhere`}
                to="/"
                search={{ task: item.task_id }}
              >
                {item.title}
              </Link>
              {canStart(item) && (
                <button
                  type="button"
                  className={BUTTON_SECONDARY}
                  onClick={() => {
                    onAccept(item);
                  }}
                >
                  Accept
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function PlanOptions({
  day,
  unpublished,
}: {
  day: string;
  unpublished: boolean;
}) {
  const replan = useReplan(day);
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      {unpublished ? (
        <>
          <p>Today’s plan isn’t ready yet.</p>
          <Link
            to="/tasks"
            search={{ status: "today" }}
            className={BUTTON_QUIET}
          >
            Open Today
          </Link>
        </>
      ) : (
        <p>Nothing planned. Re-plan?</p>
      )}
      <button
        type="button"
        className={BUTTON_SECONDARY}
        disabled={replan.isPending}
        onClick={() => {
          replan.mutate({});
        }}
      >
        Re-plan
      </button>
    </div>
  );
}

export function GuardrailDashboard({
  planDay,
}: {
  planDay: string | undefined;
}) {
  const queryClient = useQueryClient();
  const focus = useNowFocus();
  const plan = useQuery({
    ...planQuery(planDay ?? ""),
    enabled: planDay !== undefined,
  });
  // Keep the mutation mounted when the optimistic accept changes the selected card.
  const accept = usePlanAction(planDay ?? "");
  const acceptItem = (item: PlanItemViewOut) => {
    if (planDay === undefined || accept.isPending) return;
    focus.hold();
    accept.mutate(
      {
        path: `/plan/${planDay}/items/${item.task_id}/accept`,
        optimistic: accepted(item.task_id),
      },
      {
        // Another planner can remove the proposal before this write lands.
        onError: (error) => {
          if (error instanceof ApiError && error.status === 404)
            void plan.refetch();
        },
        // Accept may move Backlog to Today, changing the task version.
        onSuccess: () =>
          void queryClient.invalidateQueries({
            queryKey: taskQueryKey(item.task_id),
          }),
      },
    );
  };
  const state = accept.isPending
    ? ({ kind: "accepting" } as const)
    : guardrailState(planDay, plan);
  const notice = plan.data?.notice && NOTICE_TEXT[plan.data.notice];
  const nextId = state.kind === "current" ? state.nextId : undefined;
  useEffect(() => {
    if (nextId !== undefined) void prefetchTaskContext(queryClient, nextId);
  }, [queryClient, nextId]);

  // "Show everything for now" (FR-10.9): today's level one step lower, until day close.
  const less = useWrite<{ idempotencyKey?: string }, FocusCurrentOut>({
    mutationFn: ({ idempotencyKey }) =>
      apiWrite({
        kind: "create",
        method: "POST",
        path: "/focus/less",
        body: {},
        idempotencyKey,
        schema: zFocusCurrentOut,
      }),
    onSuccess: (answer) => {
      queryClient.setQueryData(focusGetCurrentQueryKey(), answer);
    },
  });

  return (
    <div className="flex min-w-0 flex-col gap-4 md:mx-auto md:w-full md:max-w-2xl">
      {planDay !== undefined && <CalendarStrip day={planDay} />}
      <Card title="Now">
        <div
          tabIndex={-1}
          ref={focus.container}
          className="flex min-w-0 flex-col gap-2 wrap-anywhere"
        >
          {state.kind === "accepting" && (
            <p role="status" className="text-sm text-muted">
              Accepting…
            </p>
          )}
          {state.kind === "proposed" && (
            <>
              <span className={`${badge("accent")} self-start`}>
                Suggestion
              </span>
              <TaskSummary item={state.proposal} />
              <p className="text-sm wrap-anywhere">{state.proposal.reason}</p>
              {notice && <p className="text-sm text-muted">{notice}</p>}
              <button
                type="button"
                className={`${BUTTON_PRIMARY} md:self-start`}
                ref={focus.restore}
                onClick={() => {
                  acceptItem(state.proposal);
                }}
              >
                Accept
              </button>
            </>
          )}
          {state.kind === "current" && (
            <GuardrailCard
              key={state.current.task_id}
              item={state.current}
              day={state.day}
              focus={focus}
            />
          )}
          {state.kind === "loading" && (
            <p role="status" className="min-h-16 text-sm text-muted">
              Loading today’s plan…
            </p>
          )}
          {state.kind === "unavailable" && (
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <p role="status">
                {state.stale
                  ? "We could not refresh today’s plan. The saved plan may be out of date."
                  : "Today's plan could not be loaded."}
              </p>
              <button
                type="button"
                className={BUTTON_SECONDARY}
                disabled={plan.isFetching}
                ref={plan.isFetching ? undefined : focus.restore}
                onClick={() => {
                  focus.hold();
                  void plan.refetch();
                }}
              >
                Retry
              </button>
            </div>
          )}
          {state.kind === "waiting" && (
            <>
              <h3 className="text-lg font-semibold">
                A decision is waiting for you.
              </h3>
              <Link
                className={`${BUTTON_SECONDARY} self-start wrap-anywhere`}
                to="/"
                search={{ task: state.waiting.task_id }}
              >
                {state.waiting.title}
              </Link>
            </>
          )}
          {state.kind === "finished" && (
            <div role="status">
              <h3
                ref={focus.restore}
                tabIndex={-1}
                className="text-lg font-semibold"
              >
                You finished what you chose.
              </h3>
              <ul className="text-sm text-muted">
                {state.chosen.map((item) => (
                  <li key={item.id} className="break-words">
                    {item.title}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {state.kind === "attention" && state.other && (
            <>
              <TaskSummary item={state.other} />
              <TaskDecision item={state.other} />
            </>
          )}
          {"issues" in state &&
            state.issues.map((issue) => (
              <FitDecision key={issue.id} issue={issue} />
            ))}
          {(state.kind === "finished" || state.kind === "proposed") && (
            <OtherSuggestions
              key={plan.data?.id}
              items={state.suggestions}
              onAccept={acceptItem}
            />
          )}
          {(state.kind === "empty" || state.kind === "unpublished") && (
            <PlanOptions
              day={state.day}
              unpublished={state.kind === "unpublished"}
            />
          )}
          {state.kind === "current" && state.remaining > 0 && (
            <p className="text-sm text-muted">{`${String(state.remaining)} more today`}</p>
          )}
        </div>
      </Card>
      <button
        type="button"
        className={`${BUTTON_QUIET} self-start`}
        disabled={less.isPending}
        onClick={() => {
          less.mutate({});
        }}
      >
        Show everything for now
      </button>
    </div>
  );
}
