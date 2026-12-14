import { lazy, Suspense, useRef, useState } from "react";

import type { DayEventOut, WeekEventOut } from "../../api/types.gen";
import { BUTTON_QUIET } from "../common/ui";

const MeetingBriefDialog = lazy(() => import("./MeetingBriefDialog"));

export function MeetingBriefButton({
  events,
  timezone,
}: {
  events: (DayEventOut | WeekEventOut)[];
  timezone: string;
}) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  // An overnight event appears on two days of the project week. Pick it once.
  const meetings = new Map<string, DayEventOut | WeekEventOut>();
  for (const event of events) {
    if (event.id) meetings.set(event.id, event);
  }
  if (!meetings.size && !open) return null;
  return (
    <>
      <button
        type="button"
        ref={trigger}
        className={`${BUTTON_QUIET} shrink-0`}
        aria-haspopup="dialog"
        onClick={() => {
          setOpen(true);
        }}
      >
        Meeting brief
      </button>
      {open && (
        <Suspense
          fallback={
            <span role="status" className="sr-only">
              Opening brief…
            </span>
          }
        >
          <MeetingBriefDialog
            meetings={meetings}
            timezone={timezone}
            onClose={() => {
              setOpen(false);
              trigger.current?.focus();
            }}
          />
        </Suspense>
      )}
    </>
  );
}
