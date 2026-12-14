import { dialogKeyDown } from "../../lib/focusTrap";
import {
  BUTTON_SECONDARY,
  DIALOG_BACKDROP,
  DIALOG_PANEL,
  DIALOG_TITLE,
} from "../common/ui";

const HINTS: readonly { keys: string[]; text: string }[] = [
  { keys: ["Enter"], text: "primary action" },
  { keys: ["e"], text: "edit" },
  { keys: ["r"], text: "reject" },
  { keys: ["s"], text: "snooze" },
  { keys: ["o"], text: "open" },
  { keys: ["j", "k"], text: "next, previous" },
];

export function Shortcuts({ onHelp }: { onHelp: () => void }) {
  return (
    <section
      aria-label="Keyboard shortcuts"
      className="hidden flex-wrap gap-x-4 gap-y-1 text-xs text-muted md:flex"
    >
      {HINTS.map((hint) => (
        <span key={hint.text} className="inline-flex items-center gap-1">
          {hint.keys.map((key) => (
            <kbd
              key={key}
              className="rounded border border-border bg-surface px-1.5 font-mono shadow-card"
            >
              {key}
            </kbd>
          ))}
          <span>{hint.text}</span>
        </span>
      ))}
      <button
        type="button"
        className="min-h-8 text-accent hover:underline"
        onClick={onHelp}
      >
        ? All shortcuts
      </button>
    </section>
  );
}

const KEYS = [
  ...HINTS,
  { keys: ["x"], text: "Toggle proposal selection" },
  { keys: ["Shift+A"], text: "Accept group except possible duplicates" },
  { keys: ["Shift+R"], text: "Reject group" },
  { keys: ["u"], text: "Undo last proposal decision" },
  { keys: ["p"], text: "Search projects" },
  { keys: ["1–9"], text: "Choose a numbered project" },
];

export function KeyMap({ onClose }: { onClose: () => void }) {
  return (
    <div className={DIALOG_BACKDROP}>
      <section
        role="dialog"
        aria-modal="true"
        aria-label="Review shortcuts"
        className={DIALOG_PANEL}
        onKeyDown={(event) => {
          dialogKeyDown(event, onClose);
        }}
      >
        <h2 className={DIALOG_TITLE}>Review shortcuts</h2>
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
          {KEYS.map(({ keys, text }) => (
            <div className="contents" key={text}>
              <dt className="font-mono font-semibold">{keys.join(" / ")}</dt>
              <dd className="first-letter:uppercase">{text}</dd>
            </div>
          ))}
        </dl>
        <p className="text-sm text-muted">
          The arrow keys also move through the queue. Snooze a proposal for one
          day or choose a time on other items.
        </p>
        <button
          type="button"
          className={BUTTON_SECONDARY}
          autoFocus
          onClick={onClose}
        >
          Close
        </button>
      </section>
    </div>
  );
}
