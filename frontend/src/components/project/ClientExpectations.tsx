import { useInfiniteQuery } from "@tanstack/react-query";
import { useLocation } from "@tanstack/react-router";
import { useEffect, useRef } from "react";

import { tasksListClientExpectationsInfiniteOptions } from "../../api/@tanstack/react-query.gen";
import type { ClientExpectationOut } from "../../api/types.gen";
import { retryDelay, retryRateLimited } from "../../lib/retry";
import { Card } from "../common/Card";
import { Icon } from "../common/icons";
import {
  badge,
  BUTTON_QUIET,
  BUTTON_SECONDARY,
  ERROR_TEXT,
  HINT,
} from "../common/ui";
import { formatDay } from "../dashboard/format";
import { SourceLink } from "../messages/MessageRow";
import type { ClientLink } from "./ClientForms";
import { type ReminderEditor, ReminderForm } from "./ReminderForm";

function RequestDates({
  item,
  today,
}: {
  item: ClientExpectationOut;
  today: string;
}) {
  const { requested_on: requested, check_in_on: day } = item;
  // Calendar dates in the workspace. Midnight UTC keeps DST out of day differences.
  const age = (Date.parse(today) - Date.parse(requested)) / 86_400_000;
  const label = (date: string) =>
    date.slice(0, 4) === today.slice(0, 4) ? formatDay(date) : date;
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted">
      <time
        dateTime={day}
        className={badge(
          day < today ? "danger" : day === today ? "warning" : "neutral",
        )}
      >
        {day < today
          ? `Overdue · ${label(day)}`
          : day === today
            ? "Check in today"
            : `Check in ${label(day)}`}
      </time>
      <span>
        {age > 0
          ? `${String(age)} ${age === 1 ? "day" : "days"} waiting`
          : "Requested today"}
      </span>
      {age > 0 && (
        <time dateTime={requested}>Requested {label(requested)}</time>
      )}
    </div>
  );
}

export function ReminderDetails({
  item,
  today,
  onTask,
  onEdit,
}: {
  item: ClientExpectationOut;
  today: string;
  onTask: (id: string) => void;
  onEdit: (editor: Exclude<ReminderEditor, { kind: "add" }>) => void;
}) {
  return (
    <>
      <RequestDates item={item} today={today} />
      {(item.task_id ?? item.source_url) && (
        <div className="flex flex-wrap items-center gap-x-2">
          {item.task_id && (
            <button
              type="button"
              className={`${BUTTON_QUIET} gap-1`}
              onClick={() => {
                if (item.task_id) onTask(item.task_id);
              }}
            >
              <Icon name="tasks" className="size-4" /> Open follow-up
            </button>
          )}
          <SourceLink raw={item.source_url ?? null} />
        </div>
      )}
      <div
        role="group"
        aria-label={item.expected_response}
        className="flex flex-wrap items-center gap-1"
      >
        <button
          type="button"
          className={BUTTON_SECONDARY}
          onClick={() => {
            onEdit({ kind: "receive", item });
          }}
        >
          Received
        </button>
        <button
          type="button"
          className={BUTTON_QUIET}
          onClick={() => {
            onEdit({ kind: "check_later", item });
          }}
        >
          Check later
        </button>
        <button
          type="button"
          className={`${BUTTON_QUIET} text-muted hover:text-danger`}
          onClick={() => {
            onEdit({ kind: "cancel", item });
          }}
        >
          Cancel
        </button>
      </div>
    </>
  );
}

export function ClientExpectations({
  projectId,
  clients,
  today,
  onTask,
  editor,
  onEdit,
}: {
  projectId: string;
  clients: ClientLink[];
  today: string;
  onTask: (id: string) => void;
  editor: ReminderEditor | undefined;
  onEdit: (editor: ReminderEditor | undefined) => void;
}) {
  const path = { project_id: projectId };
  const reminders = useInfiniteQuery({
    ...tasksListClientExpectationsInfiniteOptions({ path }),
    initialPageParam: { path },
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchOnMount: "always",
    // Preserve the usual single read retry and honor Retry-After during reload bursts.
    retry: (failureCount, error) =>
      failureCount < 1 || retryRateLimited(failureCount, error),
    retryDelay,
  });
  // A meeting brief can link to a request beyond the first page. The router's
  // initial hash scroll runs before those rows exist. Follow it once on load.
  const hash = useLocation({ select: (location) => location.hash });
  const followed = useRef<string | undefined>(undefined);
  const { data, hasNextPage, fetchNextPage, isFetching, isError } = reminders;
  useEffect(() => {
    if (!/^request-[a-f\d-]{36}$/.test(hash)) {
      followed.current = undefined;
      return;
    }
    if (followed.current === hash || !data || isFetching || isError) return;
    const target = document.getElementById(hash);
    if (target) {
      followed.current = hash;
      target.focus({ preventScroll: true });
      target.scrollIntoView({ block: "center" });
    } else if (hasNextPage) {
      void fetchNextPage();
    }
  }, [hash, data, isFetching, isError, hasNextPage, fetchNextPage]);
  const items = reminders.data?.pages.flatMap((page) => page.items) ?? [];
  if (!clients.length && !items.length && !reminders.isError && !editor)
    return null;
  const names = new Map(clients.map((c) => [c.value.toLowerCase(), c.name]));
  return (
    <>
      <Card
        title="Waiting for client"
        action={
          clients.length > 0 && (
            <button
              type="button"
              className={`${BUTTON_QUIET} shrink-0 gap-1`}
              onClick={() => {
                onEdit({ kind: "add" });
              }}
            >
              <Icon name="plus" className="size-4" /> Add reminder
            </button>
          )
        }
      >
        {reminders.isPending ? (
          <p className={HINT} role="status">
            Loading reminders…
          </p>
        ) : !items.length && !reminders.isError ? (
          <p className={HINT}>No outstanding requests.</p>
        ) : (
          <ul className="divide-y divide-border">
            {items.map((item) => (
              <li
                key={item.id}
                id={`request-${item.id}`}
                tabIndex={-1}
                className="flex min-w-0 flex-col gap-2 py-3 text-sm wrap-anywhere first:pt-0 last:pb-0 target:bg-accent-soft"
              >
                <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                  <h3 className="font-semibold">{item.expected_response}</h3>
                  <span className="text-muted">
                    {names.get(item.contact) ?? item.contact}
                  </span>
                </div>
                <ReminderDetails
                  item={item}
                  today={today}
                  onTask={onTask}
                  onEdit={onEdit}
                />
              </li>
            ))}
          </ul>
        )}
        {reminders.isError && (
          <div className={ERROR_TEXT} role="alert">
            Could not load reminders.
            <button
              type="button"
              className={BUTTON_QUIET}
              onClick={() => {
                void reminders.refetch();
              }}
            >
              Try again
            </button>
          </div>
        )}
        {reminders.hasNextPage && (
          <button
            type="button"
            className={BUTTON_QUIET}
            disabled={reminders.isFetching}
            onClick={() => {
              void reminders.fetchNextPage();
            }}
          >
            Show more reminders
          </button>
        )}
      </Card>
      {editor && (
        <ReminderForm
          projectId={projectId}
          today={today}
          clients={clients}
          editor={editor}
          onClose={() => {
            onEdit(undefined);
          }}
        />
      )}
    </>
  );
}
