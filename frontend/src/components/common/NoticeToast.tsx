// A plain-words notice (P0-24): why a board move was refused, or why an undo could not
// run. The separate storage warning (P0-25) stays below the header until the last
// memory-only task is safe, even if the reader dismisses the ordinary notice.
import { useSelector } from "@xstate/store-react";
import { useEffect, useSyncExternalStore } from "react";

import { hasMemoryCaptures, subscribeToStorage } from "../../lib/idb";
import { uiStore } from "../../stores/uiStore";

const SHOW_MS = 8_000; // (plan default)

export function NoticeToast() {
  const notice = useSelector(uiStore, (s) => s.context.notice);
  const atRisk = useSyncExternalStore(subscribeToStorage, hasMemoryCaptures);
  useEffect(() => {
    if (notice === null) return;
    const timer = window.setTimeout(() => {
      uiStore.trigger.clearNotice();
    }, SHOW_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [notice]);
  if (notice === null && !atRisk) return null;
  return (
    <div
      className={
        atRisk
          ? "sticky top-(--tg-header-h) z-30 flex flex-col items-center gap-2 bg-surface px-4 py-2"
          : "pointer-events-none fixed inset-x-0 top-4 z-50 flex justify-center px-4"
      }
    >
      {notice !== null && (
        <div
          role="status"
          className="pointer-events-auto flex max-w-md items-center gap-3 rounded-md border border-border bg-surface px-4 py-3 text-sm shadow-lg"
        >
          <p>{notice}</p>
          <button
            type="button"
            className="min-h-11 rounded px-2 font-medium text-accent md:min-h-8"
            onClick={() => {
              uiStore.trigger.clearNotice();
            }}
          >
            Dismiss
          </button>
        </div>
      )}
      {atRisk && (
        <p role="alert" className="text-sm font-medium text-danger">
          Keep this tab open until your tasks sync. Closing or reloading it
          could lose unsaved tasks.
        </p>
      )}
    </div>
  );
}
