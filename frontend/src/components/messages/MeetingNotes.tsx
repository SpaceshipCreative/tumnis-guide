import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  meetingsGetMeetingNoteOptions,
  meetingsListMeetingNotesInfiniteOptions,
} from "../../api/@tanstack/react-query.gen";
import type { MeetingPreview } from "../../api/types.gen";
import { Icon } from "../common/icons";
import { badge, BUTTON_QUIET, ERROR_TEXT, HINT } from "../common/ui";
import { formatInstant } from "../dashboard/format";
import { FeedFooter } from "./FeedFooter";
import { ProjectLink, SourceLink } from "./MessageRow";

function NoteDetails({ id }: { id: string }) {
  const note = useQuery({
    ...meetingsGetMeetingNoteOptions({ path: { note_id: id } }),
    gcTime: 0,
    retry: false,
  });
  if (note.isPending)
    return (
      <p role="status" className={HINT}>
        Loading note…
      </p>
    );
  if (note.isError)
    return (
      <div role="alert" className={ERROR_TEXT}>
        Could not open this note.
        <button
          type="button"
          className={BUTTON_QUIET}
          onClick={() => {
            void note.refetch();
          }}
        >
          Try again
        </button>
      </div>
    );
  const { attendees, body_text, action_items, provider_url } = note.data;
  return (
    <div className="flex flex-col items-start gap-3 rounded-lg bg-surface-muted p-4 text-sm leading-relaxed">
      {attendees.length > 0 && (
        <div className="max-w-full">
          <h3 className="font-semibold">Attendees</h3>
          <p className="text-muted">{attendees.join(", ")}</p>
        </div>
      )}
      <div className="max-w-full">
        <h3 className="font-semibold">Notes</h3>
        <p className="whitespace-pre-wrap">
          {body_text?.trim() ? body_text : "No note text was saved."}
        </p>
      </div>
      {action_items.length > 0 && (
        <div className="max-w-full">
          <h3 className="font-semibold">Action items</h3>
          <ul className="list-disc space-y-1 pl-5 marker:text-accent">
            {action_items.map((action, index) => (
              <li key={index}>{action}</li>
            ))}
          </ul>
        </div>
      )}
      <SourceLink raw={provider_url} />
    </div>
  );
}

function Meeting({
  note,
  timezone,
}: {
  note: MeetingPreview;
  timezone: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <li className="flex min-w-0 flex-col gap-1 py-3 wrap-anywhere">
      <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-1 text-xs text-muted">
        <span className="inline-flex items-center gap-1">
          <Icon name="calendar" className="size-4 shrink-0" />
          <time dateTime={note.occurred_at}>
            {formatInstant(note.occurred_at, timezone)}
          </time>
          <span>·</span>
          <span className="capitalize">{note.provider}</span>
        </span>
        {note.action_count > 0 && (
          <span className={badge("accent")}>
            {note.action_count}{" "}
            {note.action_count === 1 ? "action item" : "action items"}
          </span>
        )}
      </div>
      <h2>
        <button
          type="button"
          className="flex min-h-11 w-full items-center justify-between gap-2 rounded text-left font-semibold hover:text-accent"
          aria-expanded={open}
          onClick={() => {
            setOpen(!open);
          }}
        >
          {note.title?.trim() ? note.title : "Untitled meeting"}
          <Icon
            name="down"
            className={`size-4 shrink-0 text-muted ${open ? "rotate-180" : ""}`}
          />
        </button>
      </h2>
      {open && <NoteDetails id={note.id} />}
      {note.project_id && note.project_name ? (
        <div className="flex flex-wrap items-center gap-x-2 text-xs text-muted">
          Suggested project
          <ProjectLink id={note.project_id} name={note.project_name} />
        </div>
      ) : (
        <p className="text-xs text-muted">No clear project match</p>
      )}
    </li>
  );
}

export function MeetingNotes({ timezone }: { timezone: string }) {
  const query = { limit: 20 };
  const notes = useInfiniteQuery({
    ...meetingsListMeetingNotesInfiniteOptions({ query }),
    initialPageParam: { query },
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchOnMount: "always",
  });
  const items = notes.data?.pages.flatMap((page) => page.items) ?? [];
  return (
    <div className="px-4 pb-2 sm:px-5">
      {notes.isPending ? (
        <p role="status" className={`${HINT} py-6`}>
          Loading meeting notes…
        </p>
      ) : notes.isError && !notes.isFetchNextPageError ? (
        <p role="alert" className={`${ERROR_TEXT} py-6`}>
          Could not load meeting notes. Refresh to try again.
        </p>
      ) : items.length === 0 ? (
        <div className="mx-auto flex max-w-sm flex-col items-center gap-2 py-10 text-center">
          <Icon name="calendar" className="mb-1 size-8 text-accent" />
          <h2 className="font-semibold">No meeting notes yet</h2>
          <p className={HINT}>
            This view shows meetings already saved in Tumnis. Live sync with
            Granola isn’t connected.
          </p>
        </div>
      ) : (
        <ul className="divide-y divide-border">
          {items.map((note) => (
            <Meeting key={note.id} note={note} timezone={timezone} />
          ))}
        </ul>
      )}
      <FeedFooter feed={notes} label="notes" />
    </div>
  );
}
