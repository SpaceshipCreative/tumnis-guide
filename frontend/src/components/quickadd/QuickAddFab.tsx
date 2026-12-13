// A single capture action in the desktop toolbar or the phone's bottom bar.
// It stays out of the tab order while a modal task or context sheet is open.
import { useSelector } from "@xstate/store-react";

import { appHotkeys } from "../../lib/hotkeys";
import { uiStore } from "../../stores/uiStore";
import { Icon } from "../common/icons";
import { BUTTON_PRIMARY } from "../common/ui";

export function QuickAddFab() {
  const sheetOpen = useSelector(
    uiStore,
    (s) => s.context.modalSheets > 0 || s.context.contextSheetOpen,
  );
  if (sheetOpen) return null;
  return (
    <button
      type="button"
      aria-label="Quick add"
      aria-keyshortcuts="/"
      aria-haspopup="dialog"
      onClick={appHotkeys.onQuickAdd}
      className={`${BUTTON_PRIMARY} size-11 shrink-0 self-center justify-self-center rounded-2xl px-0 md:h-10 md:min-h-10 md:w-auto md:rounded-lg md:px-3`}
    >
      <Icon name="plus" className="size-6 md:size-5" />
      <span className="hidden md:inline">Quick add</span>
      <kbd
        aria-hidden="true"
        className="hidden rounded border border-current/40 px-1.5 font-sans text-xs lg:inline"
      >
        /
      </kbd>
    </button>
  );
}
