// The Settings sections, in order (P0-26): a side list on a laptop, the section list
// behind "All settings" on a phone.
import { Link } from "@tanstack/react-router";

import type { SettingsSection } from "./sections";
import { SECTION_LABELS, SETTINGS_SECTIONS } from "./sections";

export function SettingsNav({
  onPick,
}: {
  onPick?: (section: SettingsSection) => void;
}) {
  return (
    <nav aria-label="Settings sections">
      <ul className="flex flex-col gap-0.5 rounded-xl border border-border bg-surface p-2 shadow-card">
        {SETTINGS_SECTIONS.map((section) => (
          <li key={section}>
            <Link
              to="/settings/$section"
              params={{ section }}
              className="flex min-h-11 items-center rounded-lg px-3 py-2 text-sm text-muted hover:bg-surface-muted md:min-h-10"
              activeProps={{
                className: "bg-accent-soft font-semibold text-accent",
                "aria-current": "page",
              }}
              onClick={() => onPick?.(section)}
            >
              {SECTION_LABELS[section]}
            </Link>
          </li>
        ))}
      </ul>
    </nav>
  );
}
