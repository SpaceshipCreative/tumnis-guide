// The Today panel (P0-23, FR-1.2): at most five tasks in the server's today order, then
// "+N more" to the full list on /tasks. A card (DS-01): the "+N more" link sits in its
// header row, and on a laptop the list scrolls inside the card, never the page.
//
// With `planDay` (P1-11, R-16) it reads that day's published plan instead: five items
// per page in plan order, each with its reason and time block, Accept, Swap and
// Remove, and a plain notice when the plan was made by due date. Re-plan, in the header,
// rebuilds the day on request; nothing re-plans on its own. A day without a plan shows the
// Today tasks as before.
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useRef, useState } from "react";

import type { PlanItemViewOut, PlanOut } from "../../api/types.gen";
import { Card } from "../common/Card";
import { BUTTON_QUIET } from "../common/ui";
import { PlanItem } from "./PlanItem";
import { accepted, removed, usePlanAction, useReplan } from "./planWrites";
import { planQuery } from "./queries";
import { SwapPicker } from "./SwapPicker";
import { TodayItem } from "./TodayItem";
import type { TodayTask } from "./types";

export const TODAY_LIMIT = 5;

/** The plain words for a plan's notice (why it was made by due date). */
export const NOTICE_TEXT: Readonly<Record<string, string>> = {
  agent_offline: "Planned by due date: your planning agent is offline",
  invalid_plan:
    "Planned by due date: your planning agent's plan did not pass the checks",
};

function shownItems(plan: PlanOut): PlanItemViewOut[] {
  return plan.items
    .filter((item) => item.removed_at === null)
    .sort((a, b) => a.position - b.position);
}

function PlanList({ plan }: { plan: PlanOut }) {
  const action = usePlanAction(plan.day);
  const [swapping, setSwapping] = useState<PlanItemViewOut | null>(null);
  // The picker stays open, its options disabled, until the swap is saved (J1 step 4).
  const [swapSaving, setSwapSaving] = useState(false);
  const items = shownItems(plan);
  const [page, setPage] = useState(0);
  const list = useRef<HTMLOListElement>(null);
  // Removing the final item on a page leaves the preceding page visible.
  const pages = Math.ceil(items.length / TODAY_LIMIT);
  const current = Math.max(0, Math.min(page, pages - 1));
  const start = current * TODAY_LIMIT;
  const visible = items.slice(start, start + TODAY_LIMIT);
  const goTo = (index: number) => {
    setPage(index);
    list.current?.focus();
  };
  const base = `/plan/${plan.day}/items`;
  const notice = plan.notice === null ? null : NOTICE_TEXT[plan.notice];
  return (
    <>
      {notice && <p className="text-sm text-muted">{notice}</p>}
      {pages > 1 && (
        <div className="flex items-center justify-between gap-1 text-sm">
          <button
            type="button"
            className={BUTTON_QUIET}
            disabled={current === 0}
            onClick={() => {
              goTo(current - 1);
            }}
          >
            Previous
          </button>
          <span aria-live="polite" className="text-muted tabular-nums">
            {start + 1}–{start + visible.length} of {items.length}
          </span>
          <button
            type="button"
            className={BUTTON_QUIET}
            disabled={current === pages - 1}
            onClick={() => {
              goTo(current + 1);
            }}
          >
            Next
          </button>
        </div>
      )}
      {items.length === 0 ? (
        <p className="text-sm text-muted">Nothing planned for today.</p>
      ) : (
        <ol
          ref={list}
          tabIndex={-1}
          start={start + 1}
          className="flex flex-col divide-y divide-border"
        >
          {visible.map((item) => (
            <PlanItem
              key={item.id}
              item={item}
              timeZone={plan.timezone}
              onAccept={() => {
                action.mutate({
                  path: `${base}/${item.task_id}/accept`,
                  optimistic: accepted(item.task_id),
                });
              }}
              onSwap={() => {
                setSwapping(item);
              }}
              onRemove={() => {
                action.mutate({
                  path: `${base}/${item.task_id}/remove`,
                  optimistic: removed(item.task_id),
                });
              }}
            />
          ))}
        </ol>
      )}
      {swapping && (
        <SwapPicker
          day={plan.day}
          title={swapping.title}
          saving={swapSaving}
          onClose={() => {
            // A pending swap keeps its picker: its answer closes that picker, and no
            // other picker can open meanwhile and be closed by it.
            if (swapSaving) return;
            setSwapping(null);
          }}
          onPick={(alternate) => {
            if (swapSaving) return;
            setSwapSaving(true);
            action.mutate(
              {
                path: `${base}/${swapping.task_id}/swap`,
                body: { with_task_id: alternate.id },
              },
              {
                onSettled: () => {
                  setSwapSaving(false);
                  setSwapping(null);
                },
              },
            );
          }}
        />
      )}
    </>
  );
}

function ReplanButton({ day }: { day: string }) {
  const replan = useReplan(day);
  return (
    <button
      type="button"
      className={`${BUTTON_QUIET} shrink-0`}
      disabled={replan.isPending}
      onClick={() => {
        replan.mutate({});
      }}
    >
      {replan.isPending ? "Re-planning…" : "Re-plan"}
    </button>
  );
}

function TaskList({
  items,
  projectNames,
}: {
  items: readonly TodayTask[];
  projectNames: Readonly<Record<string, string>>;
}) {
  return (
    <ol className="flex flex-col divide-y divide-border">
      {items.map((task) => (
        <TodayItem
          key={task.id}
          task={task}
          projectName={projectNames[task.project_id] ?? "Unknown project"}
        />
      ))}
    </ol>
  );
}

export function TodayPanel({
  items,
  total,
  projectNames,
  unavailable = false,
  pending = false,
  planDay,
  className = "",
}: {
  items: readonly TodayTask[];
  total: number;
  projectNames: Readonly<Record<string, string>>;
  /** The Today query failed: say so instead of claiming an empty day. */
  unavailable?: boolean;
  /** No answer yet (a retry after a failure): claim nothing. */
  pending?: boolean;
  /** The workspace's local day (`YYYY-MM-DD`): its published plan shows instead (P1-11). */
  planDay?: string;
  className?: string;
}) {
  const plan = useQuery({
    ...planQuery(planDay ?? ""),
    enabled: planDay !== undefined,
  });
  const planned = plan.data;
  const shown = items.slice(0, TODAY_LIMIT);
  const more = planned ? 0 : Math.max(0, total - shown.length);
  const unavailablePlan =
    planDay !== undefined && (plan.isError || plan.isPaused);
  const waiting = planDay !== undefined && plan.isPending && !plan.isPaused;
  // On an offline reload the workspace timezone may be unavailable too. No plan
  // query runs yet. The shell retries failed reads when the device reconnects.
  const offlineOpen = planDay === undefined && !navigator.onLine;
  return (
    <Card
      title="Today"
      className={`min-h-0 ${className}`}
      bodyClassName="flex min-h-0 min-w-0 flex-1 flex-col gap-2 px-4 py-2 md:overflow-y-auto"
      action={
        <div className="flex shrink-0 items-center gap-2">
          {more > 0 && (
            <Link
              to="/tasks"
              search={{ status: "today" }}
              className="shrink-0 text-sm font-medium text-accent hover:underline"
            >
              +{more} more
            </Link>
          )}
          {unavailablePlan ? (
            <button
              type="button"
              className={BUTTON_QUIET}
              disabled={plan.isFetching || plan.isPaused}
              onClick={() => {
                void plan.refetch();
              }}
            >
              Retry plan
            </button>
          ) : (
            planDay !== undefined && !waiting && <ReplanButton day={planDay} />
          )}
        </div>
      }
    >
      {unavailablePlan && (
        <div role="status" className="text-sm text-muted">
          <p>
            {plan.isPaused || !navigator.onLine
              ? "You're offline. The plan will load when you reconnect."
              : "Today's plan could not be loaded."}
          </p>
          {planned ? (
            <p>Showing the last saved plan.</p>
          ) : (
            !pending &&
            !unavailable &&
            shown.length > 0 && <p>Showing Today tasks instead.</p>
          )}
        </div>
      )}
      {waiting ? null : planned ? (
        <PlanList key={planned.id} plan={planned} />
      ) : offlineOpen && (pending || unavailable) ? (
        <p role="status" className="text-sm text-muted">
          You're offline. Today will load when you reconnect.
        </p>
      ) : pending ? null : unavailable ? (
        <p className="text-sm text-muted">Today's tasks could not be loaded.</p>
      ) : shown.length === 0 ? (
        !unavailablePlan && (
          <p className="text-sm text-muted">Nothing planned for today.</p>
        )
      ) : (
        <TaskList items={shown} projectNames={projectNames} />
      )}
    </Card>
  );
}
