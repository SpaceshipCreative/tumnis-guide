// One Today task (P0-23, FR-1.2, UX 3, UX 5): title, project, label, estimate (Human and
// Hybrid only, FR-3.1), the first action, and one primary action: Start a Today task, or
// Done for a Human task in progress (the only in_progress -> done edge, P0-18).
import { useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";

import { apiWrite, ConflictError, useWrite } from "../../lib/fetch";
import { uiStore } from "../../stores/uiStore";
import { Icon } from "../common/icons";
import { BUTTON_SECONDARY, badge, ERROR_TEXT } from "../common/ui";
import { formatMinutes } from "./format";
import { invalidateTaskReads } from "./queries";
import type { TaskLabel, TaskStatus, TodayTask } from "./types";

const LABEL_TEXT: Record<TaskLabel, string> = {
  human: "Human",
  ai: "AI",
  hybrid: "Hybrid",
};

interface StatusChange {
  task: TodayTask;
  to: TaskStatus;
  idempotencyKey?: string;
}

function primaryAction(
  task: TodayTask,
): { to: TaskStatus; text: string } | null {
  if (task.status === "today") return { to: "in_progress", text: "Start" };
  if (task.status === "in_progress" && task.label === "human") {
    return { to: "done", text: "Done" };
  }
  return null;
}

function useTodayStatus() {
  const queryClient = useQueryClient();
  return useWrite<StatusChange, unknown>({
    mutationFn: ({ task: t, to, idempotencyKey }) =>
      apiWrite({
        kind: "update",
        method: "POST",
        path: `/tasks/${t.id}/status`,
        body: { to },
        version: t.version,
        idempotencyKey,
      }),
    onError: (error) => {
      if (error instanceof ConflictError) {
        uiStore.trigger.showConflict({ entity: "task" });
      }
    },
    onSettled: () => invalidateTaskReads(queryClient),
  });
}

export function TodayItem({
  task,
  projectName,
}: {
  task: TodayTask;
  projectName: string;
}) {
  const action = primaryAction(task);
  const change = useTodayStatus();
  // Human and Hybrid only: an AI task's estimate is never shown (FR-3.1, FR-4.4).
  const estimate =
    task.label === "human" || task.label === "hybrid"
      ? task.estimate_minutes
      : null;
  return (
    <li className="flex flex-col gap-2 py-4 first:pt-1 last:pb-1">
      <div className="flex items-center justify-between gap-2">
        <Link
          to="/"
          search={{ task: task.id }}
          aria-label={task.title}
          className="group flex min-h-11 min-w-0 flex-1 flex-col justify-center gap-1.5 rounded-md wrap-anywhere"
        >
          <span className="font-semibold tracking-tight group-hover:text-accent group-hover:underline">
            {task.title}
          </span>
          <span className="flex flex-wrap items-center gap-2 text-xs text-muted">
            <span className="inline-flex items-center gap-1.5 font-medium">
              <Icon name="projects" className="size-4" />
              {projectName}
            </span>
            <span
              className={badge(task.label === "hybrid" ? "info" : "neutral")}
            >
              {task.label === null ? "No label yet" : LABEL_TEXT[task.label]}
            </span>
            {estimate !== null && (
              <span className="inline-flex items-center gap-1">
                <Icon name="clock" className="size-3.5" />
                {formatMinutes(estimate)}
              </span>
            )}
          </span>
        </Link>
        {action && (
          <button
            type="button"
            aria-label={`${action.text} ${task.title}`}
            disabled={change.isPending}
            onClick={() => {
              change.mutate({ task, to: action.to });
            }}
            className={`${BUTTON_SECONDARY} shrink-0 gap-1.5 px-3 text-accent hover:border-accent hover:bg-accent-soft md:min-h-9 md:py-1`}
          >
            <Icon
              name={action.text === "Start" ? "play" : "check"}
              className="hidden size-4 sm:inline"
            />
            {action.text}
          </button>
        )}
      </div>
      {action && change.isError && !(change.error instanceof ConflictError) && (
        <p role="alert" className={ERROR_TEXT}>
          Couldn’t update this task. Please try again.
        </p>
      )}
      {task.first_action === null ? (
        <p className="text-sm text-muted italic">No first action yet</p>
      ) : (
        <p className="text-sm wrap-anywhere">
          <span className="text-muted">First action: </span>
          {task.first_action}
        </p>
      )}
    </li>
  );
}
