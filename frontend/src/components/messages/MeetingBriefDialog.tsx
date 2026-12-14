import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { planningGetMeetingBriefOptions } from "../../api/@tanstack/react-query.gen";
import type { DayEventOut, WeekEventOut } from "../../api/types.gen";
import { dialogKeyDown } from "../../lib/focusTrap";
import { Icon } from "../common/icons";
import {
  BUTTON_QUIET,
  DIALOG_BACKDROP,
  DIALOG_TITLE,
  HINT,
} from "../common/ui";
import { formatInstant, localDay } from "../dashboard/format";
import { MeetingSources } from "./MeetingSources";
import { SourceLink } from "./MessageRow";

type Meetings = ReadonlyMap<string, DayEventOut | WeekEventOut>;
const OPTION =
  "flex min-h-12 w-full items-center justify-between gap-3 rounded-lg border border-border bg-surface px-3 py-2 text-left text-sm font-medium hover:border-accent hover:bg-accent-soft";
const REMOVED =
  "This meeting is no longer available. Close the brief and check your calendar.";

export default function MeetingBriefDialog({
  meetings,
  timezone,
  onClose,
}: {
  meetings: Meetings;
  timezone: string;
  onClose: () => void;
}) {
  const titleId = useId();
  const closeButton = useRef<HTMLButtonElement>(null);
  const [eventId, setEventId] = useState<string | undefined>(() =>
    meetings.size === 1 ? [...meetings.keys()][0] : undefined,
  );
  const [projectId, setProjectId] = useState<string>();
  useEffect(() => {
    closeButton.current?.focus();
  }, [eventId, projectId]);
  return createPortal(
    <div className={DIALOG_BACKDROP}>
      <section
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="flex max-h-[90dvh] w-full max-w-2xl flex-col overflow-hidden rounded-xl border border-border bg-surface shadow-lg"
        onKeyDown={(event) => {
          dialogKeyDown(event, onClose);
        }}
      >
        <div className="flex min-h-14 shrink-0 items-center justify-between gap-2 border-b border-border px-4">
          <h2
            id={titleId}
            className={`${DIALOG_TITLE} flex items-center gap-2`}
          >
            <Icon name="calendar" className="size-5 text-accent" /> Meeting
            brief
          </h2>
          <button
            ref={closeButton}
            type="button"
            aria-label="Close meeting brief"
            className={`${BUTTON_QUIET} size-11`}
            onClick={onClose}
          >
            <Icon name="close" className="size-5" />
          </button>
        </div>
        <div
          key={eventId}
          className="min-h-0 overflow-y-auto overscroll-contain p-4 wrap-anywhere sm:p-5"
        >
          {meetings.size === 0 || (eventId && !meetings.has(eventId)) ? (
            <p className={HINT} role="status">
              {REMOVED}
            </p>
          ) : eventId ? (
            <>
              {meetings.size > 1 && (
                <button
                  type="button"
                  className={`${BUTTON_QUIET} mb-2 -ml-2 gap-1`}
                  onClick={() => {
                    setProjectId(undefined);
                    setEventId(undefined);
                  }}
                >
                  <Icon name="arrow" className="size-4 rotate-180" /> All
                  meetings
                </button>
              )}
              <Occurrence
                eventId={eventId}
                projectId={projectId}
                choose={setProjectId}
                onClose={onClose}
              />
            </>
          ) : (
            <div className="flex flex-col gap-2">
              <p className={`${HINT} mb-1`}>
                Choose a meeting to see its project context.
              </p>
              {[...meetings].map(([id, event]) => (
                <button
                  type="button"
                  key={id}
                  className={OPTION}
                  onClick={() => {
                    setEventId(id);
                  }}
                >
                  <span>
                    {event.title ?? "Untitled event"}
                    <span className="mt-0.5 block text-xs font-normal text-muted">
                      {formatInstant(event.start, timezone)}
                      {"account" in event && event.account
                        ? ` · ${event.account}`
                        : ""}
                    </span>
                  </span>
                  <Icon name="arrow" className="size-4 shrink-0 text-accent" />
                </button>
              ))}
            </div>
          )}
        </div>
      </section>
    </div>,
    document.body,
  );
}

function Occurrence({
  eventId,
  projectId,
  choose,
  onClose,
}: {
  eventId: string;
  projectId: string | undefined;
  choose: (id: string | undefined) => void;
  onClose: () => void;
}) {
  const query = useQuery({
    ...planningGetMeetingBriefOptions({
      path: { event_id: eventId },
      query: projectId ? { project_id: projectId } : {},
    }),
    // Never restore old source material on reopen. Recheck while visible in case
    // a purge or account disconnection occurred without a live notification.
    gcTime: 0,
    staleTime: 0,
    retry: false,
    refetchOnWindowFocus: true,
    refetchInterval: 30_000,
  });
  const { data } = query;
  if (query.isError || query.isPaused)
    return (
      <div role="alert" className={HINT}>
        <p>
          {projectId
            ? "This project or meeting is unavailable."
            : query.error?.status === 404
              ? REMOVED
              : "Could not refresh this meeting. Check your connection and try again."}
        </p>
        <button
          type="button"
          className={BUTTON_QUIET}
          onClick={() => {
            if (projectId) choose(undefined);
            else void query.refetch();
          }}
        >
          {projectId ? "Check project match" : "Try again"}
        </button>
      </div>
    );
  if (!data || !query.isFetchedAfterMount)
    return (
      <p role="status" className={HINT}>
        Loading meeting…
      </p>
    );
  const meetingDay = localDay(new Date(data.start), data.timezone);
  const overnight = meetingDay !== localDay(new Date(data.end), data.timezone);
  const end = new Intl.DateTimeFormat("en-US", {
    month: overnight ? "short" : undefined,
    day: overnight ? "numeric" : undefined,
    hour: "numeric",
    minute: "2-digit",
    timeZone: data.timezone,
    timeZoneName: "short",
  }).format(new Date(data.end));
  return (
    <>
      <div className="rounded-lg bg-surface-muted px-4 py-3">
        <h3 className="text-lg font-semibold">
          {data.title ?? "Untitled event"}
        </h3>
        <p className="mt-1 text-sm font-medium">
          <time dateTime={data.start}>
            {formatInstant(data.start, data.timezone)}
          </time>{" "}
          – <time dateTime={data.end}>{end}</time>
        </p>
        <p className={`${HINT} mt-1`}>
          {data.attendees.join(", ") || "No participants listed"}
        </p>
        <SourceLink raw={data.provider_url} />
      </div>
      {data.material ? (
        <MeetingSources
          data={data.material}
          meetingDay={meetingDay}
          timezone={data.timezone}
          onClose={onClose}
          onChange={
            projectId
              ? () => {
                  choose(undefined);
                }
              : undefined
          }
        />
      ) : (
        <div className="mt-5 flex flex-col gap-2">
          <h3 className="font-semibold">Choose a project</h3>
          <p className={`${HINT} mb-2`}>
            {data.choices.length
              ? "This choice applies only to this brief. No project details are loaded until you choose."
              : "There are no available projects for this meeting."}
          </p>
          {data.choices.map((project) => (
            <button
              key={project.id}
              type="button"
              className={OPTION}
              onClick={() => {
                choose(project.id);
              }}
            >
              {project.name}
              <Icon name="arrow" className="size-4 shrink-0 text-accent" />
            </button>
          ))}
        </div>
      )}
    </>
  );
}
