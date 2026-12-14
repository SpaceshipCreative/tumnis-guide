import { Link, useNavigate } from "@tanstack/react-router";
import { useState } from "react";

import type { DueCheckIn, DuePromise } from "../../api/types.gen";
import { Icon } from "../common/icons";
import { badge, BUTTON_QUIET, ERROR_TEXT, HINT } from "../common/ui";
import { formatDay } from "../dashboard/format";
import { ReminderDetails } from "../project/ClientExpectations";
import { type ReminderEditor, ReminderForm } from "../project/ReminderForm";
import { ProjectLink } from "./MessageRow";
import { DueDate } from "../project/DueDate";
import {
  replyStatusLabels,
  useCommunicationDigest,
} from "./useCommunicationDigest";

function ClientLine({ item }: { item: DuePromise | DueCheckIn }) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 text-sm text-muted">
      {item.contact_name}
      <ProjectLink id={item.project_id} name={item.project_name} />
    </div>
  );
}

const groups = {
  promises: "Promises due",
  "check-ins": "Check in with clients",
};
type Group = keyof typeof groups;

function GroupHeading({
  group,
  count,
  filter,
}: {
  group: Group;
  count: number;
  filter: Group | "all";
}) {
  return (
    <div className="flex min-h-11 flex-wrap items-center justify-between gap-x-2">
      <h3 className="flex items-center gap-2 font-semibold">
        {groups[group]} <span className={badge("accent")}>{count}</span>
      </h3>
      {filter === "all" && count > 0 && (
        <Link
          to="/messages"
          search={{ digest: group }}
          className={`${BUTTON_QUIET} gap-1`}
          aria-label={
            group === "promises" ? "Filter to promises" : "Filter to check-ins"
          }
        >
          Filter <Icon name="arrow" className="size-4" />
        </Link>
      )}
    </div>
  );
}

export function DailyDigest({ filter }: { filter: Group | "all" }) {
  const navigate = useNavigate();
  const query = useCommunicationDigest();
  const [editor, setEditor] =
    useState<Exclude<ReminderEditor, { kind: "add" }>>();
  const { data } = query;
  if (query.isError)
    return (
      <p role="alert" className={`${ERROR_TEXT} p-4`}>
        Could not load the daily digest.{" "}
        <button
          type="button"
          className={BUTTON_QUIET}
          onClick={() => void query.refetch()}
        >
          Try again
        </button>
      </p>
    );
  if (!data)
    return (
      <p role="status" className={`${HINT} p-4`}>
        Loading digest…
      </p>
    );
  const { day, promises, check_ins: checkIns } = data;
  return (
    <section
      aria-label="Daily digest"
      className="divide-y divide-border wrap-anywhere"
    >
      <div className="flex min-h-12 flex-wrap items-center justify-between gap-x-2 bg-surface-muted px-4 py-1 sm:px-5">
        <h2 className="flex flex-wrap items-center gap-2 text-sm font-medium">
          <Icon name="calendar" className="size-4 text-muted" />
          <time dateTime={day}>{formatDay(day)}</time>
          {!data.is_workday && <span className="text-muted">· Day off</span>}
        </h2>
        {filter !== "all" && (
          <Link
            to="/messages"
            search={{ digest: "all" }}
            className={BUTTON_QUIET}
          >
            Show full digest
          </Link>
        )}
      </div>
      {filter !== "check-ins" && (
        <div className="px-4 py-3 sm:px-5">
          <GroupHeading
            group="promises"
            count={promises.length}
            filter={filter}
          />
          {promises.length === 0 ? (
            <p className={`${HINT} pb-2`}>No promises due through today.</p>
          ) : (
            <ul className="divide-y divide-border">
              {promises.map((item) => (
                <li
                  key={item.id}
                  className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 py-2 text-sm"
                >
                  <div className="min-w-0">
                    <Link
                      to="/projects/$projectId"
                      params={{ projectId: item.project_id }}
                      search={{ view: "inbox", task: item.id }}
                      className="inline-flex min-h-11 items-center gap-2 font-semibold hover:text-accent hover:underline md:min-h-7"
                    >
                      {item.title}{" "}
                      <Icon
                        name="arrow"
                        className="size-4 shrink-0 text-accent"
                      />
                    </Link>
                    <ClientLine item={item} />
                  </div>
                  <DueDate day={item.due_on} today={day} />
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {filter !== "promises" && (
        <div className="px-4 py-3 sm:px-5">
          <GroupHeading
            group="check-ins"
            count={checkIns.length}
            filter={filter}
          />
          {checkIns.length === 0 ? (
            <p className={`${HINT} pb-2`}>No client check-ins due.</p>
          ) : (
            <ul className="divide-y divide-border">
              {checkIns.map((item) => (
                <li
                  key={item.id}
                  className="flex min-w-0 flex-col gap-2 py-3 text-sm"
                >
                  <div>
                    <h4 className="font-semibold">{item.expected_response}</h4>
                    <ClientLine item={item} />
                  </div>
                  <ReminderDetails
                    item={item}
                    today={day}
                    onEdit={setEditor}
                    onTask={(task) => {
                      void navigate({
                        to: "/projects/$projectId",
                        params: { projectId: item.project_id },
                        search: { view: "inbox", task },
                      });
                    }}
                  />
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {filter === "all" && (
        <div className="px-4 py-5 sm:px-5">
          <h3 className="mb-1 flex flex-wrap items-center gap-2 font-semibold">
            Needs my reply{" "}
            <span className={badge("neutral")}>
              {replyStatusLabels[data.reply_status]}
            </span>
          </h3>
          <p className={HINT}>
            Reply status from Inbox Zero isn’t available yet. Unread messages
            are counted separately.
          </p>
        </div>
      )}
      {editor && (
        <ReminderForm
          projectId={editor.item.project_id}
          today={day}
          clients={[]}
          editor={editor}
          onClose={() => {
            setEditor(undefined);
          }}
        />
      )}
    </section>
  );
}
