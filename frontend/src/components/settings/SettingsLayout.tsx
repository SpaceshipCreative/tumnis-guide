// The Settings frame (P0-26, UX 11): on a laptop the section list sits beside the open
// section; on a phone the open section fills the screen and "All settings" goes back to
// the list.
import { useState, type ReactNode } from "react";

import { Icon } from "../common/icons";
import { CARD } from "../common/ui";
import { SettingsNav } from "./SettingsNav";

export function SettingsLayout({ children }: { children: ReactNode }) {
  const [listOpen, setListOpen] = useState(false);
  return (
    <div className="flex min-w-0 flex-col gap-5">
      <h1 className="text-2xl font-semibold">Settings</h1>
      <div className="min-w-0 md:grid md:grid-cols-[11rem_minmax(0,1fr)] md:items-start md:gap-4 lg:grid-cols-[13rem_minmax(0,1fr)] lg:gap-6">
        <div
          className={`md:sticky md:top-[calc(var(--tg-header-h)+1.5rem)] md:max-h-[calc(100dvh-var(--tg-header-h)-3rem)] md:overflow-y-auto ${listOpen ? "block" : "hidden md:block"}`}
        >
          <SettingsNav
            onPick={() => {
              setListOpen(false);
            }}
          />
        </div>
        <div
          className={`${CARD} gap-4 p-4 lg:p-6 ${listOpen ? "max-md:hidden" : ""}`}
        >
          <div className="-mt-2 border-b border-border pb-1 md:hidden">
            <button
              type="button"
              className="inline-flex min-h-11 items-center gap-1 rounded-md px-2 font-medium text-accent"
              onClick={() => {
                setListOpen(true);
              }}
            >
              <Icon name="collapse" className="size-4" /> All settings
            </button>
          </div>
          {children}
        </div>
      </div>
    </div>
  );
}
