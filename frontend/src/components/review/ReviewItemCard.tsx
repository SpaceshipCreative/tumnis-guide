// One review item (P1-13, UX 7, UX 11): the generic renderer. The kind's slot says what
// the item is about and how `edit` collects its payload; the buttons are the kind's own
// actions (R-04), 44 px tall so they work by thumb. The card is focusable: the queue's
// keyboard map acts on the focused card. It is a card like the dashboard's (DS-01,
// ADR-0012): the title and the kind's name in the header row, the summary and the actions
// below; the item the `item` search param names has an accent border.
import { useId, useState, type Ref } from "react";

import { ContextItemPanel } from "../task/ContextItemPanel";
import { LinkCommitment, deadline } from "./LinkCommitment";
import { ProposalForm } from "./ProposalForm";
import { ProjectAnswer } from "./ProjectAnswer";
import type { ReviewItemOut } from "../../api/types.gen";
import {
  badge,
  BUTTON_PRIMARY,
  BUTTON_SECONDARY,
  CARD,
  CARD_BODY,
  CARD_HEADER,
  CARD_TITLE,
  FIELD,
  FIELD_LABEL,
} from "../common/ui";
import { TaintBadge } from "../common/TaintBadge";
import {
  ANSWER,
  LABELS,
  offeredActions,
  slotFor,
  unavailableActions,
  type Editor,
} from "./slots";

export type Mode =
  "idle" | "edit" | "answer" | "snooze" | "reject" | "context" | "link";
export type Action = DecideAction["action"];
export type SnoozeKey = "1" | "3" | "t";

export interface DecideAction {
  action:
    "accept" | "edit" | "reject" | "snooze" | "answer" | "approve" | "deny";
  payload?: Record<string, unknown>;
  snooze?: SnoozeKey;
}

export const SNOOZES: readonly { key: SnoozeKey; text: string }[] = [
  { key: "1", text: "1 hour" },
  { key: "3", text: "3 hours" },
  { key: "t", text: "Tomorrow" },
];

function actionText(action: string): string {
  return action.charAt(0).toUpperCase() + action.slice(1);
}

/** Whether `o` (and the Open button) can open this item's target. */
export function canOpen(item: ReviewItemOut): boolean {
  return (
    (item.kind === "proposal" &&
      typeof item.payload.context_item_id === "string") ||
    (item.target_type === "task" && item.project_id !== null) ||
    item.target_type === "project"
  );
}

export function editorFor(item: ReviewItemOut, mode: Mode): Editor | undefined {
  if (mode === "answer")
    return item.kind === "project_match" ? { type: "project" } : ANSWER;
  if (mode === "edit") return slotFor(item.kind).edit;
  return undefined;
}

/** Whether the item's `edit` is decided at once, with no payload (no form opens). */
export function editsAtOnce(item: ReviewItemOut): boolean {
  return slotFor(item.kind).edit?.type === "none";
}

function ValueForm({
  editor,
  onSubmit,
  onCancel,
  busy,
}: {
  editor: Extract<Editor, { type: "number" | "text" }>;
  onSubmit: (payload: Record<string, unknown>) => void;
  onCancel: () => void;
  busy: boolean;
}) {
  const inputId = useId();
  const [value, setValue] = useState("");
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        if (value.trim() === "") return;
        if (editor.type === "number") {
          const n = Number(value);
          if (!Number.isSafeInteger(n) || n < 1) return;
          onSubmit({ [editor.field]: n });
          return;
        }
        onSubmit({ [editor.field]: value.trim() });
      }}
      className="flex flex-wrap items-end gap-2"
    >
      <label htmlFor={inputId} className={`${FIELD_LABEL} w-full sm:w-64`}>
        {editor.label}
        <input
          id={inputId}
          type={editor.type === "number" ? "number" : "text"}
          min={editor.type === "number" ? 1 : undefined}
          value={value}
          onChange={(event) => {
            setValue(event.target.value);
          }}
          onKeyDown={(event) => {
            if (event.key === "Escape") onCancel();
          }}
          className={FIELD}
          autoFocus // the form opens on a key press: typing goes straight in
        />
      </label>
      <button type="submit" className={BUTTON_PRIMARY} disabled={busy}>
        Save
      </button>
      <button type="button" className={BUTTON_SECONDARY} onClick={onCancel}>
        Cancel
      </button>
    </form>
  );
}

/** The snooze choices (1 hour, 3 hours, tomorrow) and Cancel. */
export function SnoozeChoices({
  busy,
  onPick,
  onCancel,
}: {
  busy: boolean;
  onPick: (key: SnoozeKey) => void;
  onCancel: () => void;
}) {
  return (
    <div
      role="group"
      aria-label="Snooze until"
      className="flex flex-wrap gap-2"
    >
      {SNOOZES.map((choice) => (
        <button
          key={choice.key}
          type="button"
          className={BUTTON_SECONDARY}
          disabled={busy}
          onClick={() => {
            onPick(choice.key);
          }}
        >
          {choice.text}
        </button>
      ))}
      <button type="button" className={BUTTON_SECONDARY} onClick={onCancel}>
        Cancel
      </button>
    </div>
  );
}

export interface ReviewItemCardProps {
  item: ReviewItemOut;
  suggestions?: { id: string; name: string }[];
  selection?: { checked: boolean; toggle: () => void } | undefined;
  current: boolean;
  mode: Mode;
  busy: boolean;
  articleRef: Ref<HTMLElement>;
  onFocus: () => void;
  onMode: (mode: Mode) => void;
  onDecide: (decision: DecideAction) => void;
  onOpen: () => void;
}

export function ReviewItemCard({
  item,
  selection,
  suggestions,
  current,
  mode,
  busy,
  articleRef,
  onFocus,
  onMode,
  onDecide,
  onOpen,
}: ReviewItemCardProps) {
  const titleId = useId();
  const slot = slotFor(item.kind);
  const editor = editorFor(item, mode);
  const details = mode === "idle" || mode === "context";
  const offered = offeredActions(item);
  const notOffered = Object.values(unavailableActions(item));

  const press = (action: Action) => {
    if (item.kind === "proposal" && action === "reject") {
      onMode("reject");
      return;
    }
    if (item.kind === "proposal" && action === "snooze") {
      onDecide({ action });
      return;
    }
    if (action === "edit" && editsAtOnce(item)) {
      onDecide({ action });
      return;
    }
    if (action === "edit" || action === "answer" || action === "snooze") {
      onMode(action);
      return;
    }
    onDecide({ action });
  };

  return (
    <article
      ref={articleRef}
      tabIndex={0}
      aria-labelledby={titleId}
      aria-current={current ? "true" : undefined}
      onFocus={(event) => {
        if (event.target === event.currentTarget) onFocus();
      }}
      className={
        selection
          ? "min-w-0 rounded-xl wrap-anywhere aria-[current=true]:bg-accent-soft"
          : `${CARD} aria-[current=true]:border-accent`
      }
    >
      <header
        className={
          selection ? "flex items-center gap-1 px-3 pt-1" : CARD_HEADER
        }
      >
        {selection && (
          <label className="flex min-h-11 min-w-11 cursor-pointer items-center justify-center">
            <input
              type="checkbox"
              className="size-5 accent-accent"
              aria-label={`Select ${slot.title?.(item) ?? "proposal"}`}
              checked={selection.checked}
              onChange={selection.toggle}
              disabled={busy}
            />
          </label>
        )}
        <h2 id={titleId} className={CARD_TITLE}>
          {item.target_title ?? slot.title?.(item) ?? slot.name}
        </h2>
        {selection ? null : slot.tag === undefined ? (
          <span className={badge("neutral")}>{slot.name}</span>
        ) : (
          <span className="flex shrink-0 flex-wrap justify-end gap-1">
            <span className={badge("info")}>{slot.tag}</span>
            <span className={badge("neutral")}>{slot.name}</span>
          </span>
        )}
      </header>
      <div
        className={
          selection ? "flex min-w-0 flex-col gap-2 px-4 pt-1 pb-3" : CARD_BODY
        }
      >
        <p className="text-sm text-muted">{slot.summary(item)}</p>
        {item.kind === "proposal" &&
          mode !== "link" &&
          typeof item.payload.due_on === "string" && (
            <p className="text-sm font-medium">
              Proposed deadline · {deadline(item.payload.due_on)}
            </p>
          )}
        {selection && typeof item.payload.duplicate_of_task_id === "string" && (
          <p className={`${badge("warning", { wrap: true })} self-start`}>
            Looks like{" "}
            {typeof item.payload.duplicate_title === "string"
              ? item.payload.duplicate_title
              : "an existing task"}
          </p>
        )}
        {!selection && item.target_tainted && (
          <div>
            <TaintBadge />
          </div>
        )}

        {mode === "idle" && suggestions && suggestions.length > 0 && (
          <div
            className="flex flex-wrap gap-2"
            role="group"
            aria-label="Quick project choices"
          >
            {suggestions.map((p, index) => (
              <button
                type="button"
                key={p.id}
                className={`${BUTTON_SECONDARY} max-w-full text-left wrap-anywhere`}
                disabled={busy}
                onClick={() => {
                  onDecide({ action: "answer", payload: { project_id: p.id } });
                }}
              >
                <kbd className="text-xs text-muted">{index + 1}</kbd>
                {p.name}
              </button>
            ))}
          </div>
        )}

        {mode === "idle" && notOffered.length > 0 && (
          <p className="sr-only">{notOffered.join(" ")}</p>
        )}

        {details &&
          item.kind === "proposal" &&
          typeof item.payload.acceptance_criteria === "string" &&
          item.payload.acceptance_criteria && (
            <p className="text-sm whitespace-pre-wrap">
              <span className="text-muted">Acceptance criteria · </span>
              {item.payload.acceptance_criteria}
            </p>
          )}
        {details && (
          <div className="flex flex-wrap gap-2">
            {offered.map((action) => (
              <button
                key={action}
                type="button"
                className={
                  action === item.primary_action
                    ? BUTTON_PRIMARY
                    : BUTTON_SECONDARY
                }
                disabled={busy}
                onClick={() => {
                  press(action as Action);
                }}
              >
                {item.kind === "proposal" && action === "snooze"
                  ? "Snooze 1 day"
                  : (slot.actionWords?.[action] ?? actionText(action))}
              </button>
            ))}
            {item.kind === "proposal" && offered.includes("edit") && (
              <button
                type="button"
                className={BUTTON_SECONDARY}
                disabled={busy}
                onClick={() => {
                  onMode("link");
                }}
              >
                Link existing
              </button>
            )}
            {canOpen(item) && (
              <button
                type="button"
                className={BUTTON_SECONDARY}
                onClick={onOpen}
              >
                {item.kind === "proposal"
                  ? mode === "context"
                    ? "Hide source"
                    : "View source"
                  : "Open"}
              </button>
            )}
          </div>
        )}

        {mode === "link" && item.kind === "proposal" && (
          <LinkCommitment
            item={item}
            busy={busy}
            onDecide={onDecide}
            onCancel={() => {
              onMode("idle");
            }}
          />
        )}
        {mode === "context" &&
          typeof item.payload.context_item_id === "string" && (
            <ContextItemPanel id={item.payload.context_item_id} />
          )}
        {item.kind === "proposal" && (mode === "edit" || mode === "reject") && (
          <ProposalForm
            item={item}
            reject={mode === "reject"}
            busy={busy}
            onDecide={onDecide}
            onCancel={() => {
              onMode("idle");
            }}
          />
        )}
        {mode === "snooze" && (
          <SnoozeChoices
            busy={busy}
            onPick={(key) => {
              onDecide({ action: "snooze", snooze: key });
            }}
            onCancel={() => {
              onMode("idle");
            }}
          />
        )}

        {editor?.type === "label" && (
          <div role="group" aria-label="Label" className="flex flex-wrap gap-2">
            {LABELS.map((label) => (
              <button
                key={label.value}
                type="button"
                className={BUTTON_SECONDARY}
                disabled={busy}
                onClick={() => {
                  onDecide({ action: "edit", payload: { label: label.value } });
                }}
              >
                {label.text}
              </button>
            ))}
            <button
              type="button"
              className={BUTTON_SECONDARY}
              onClick={() => {
                onMode("idle");
              }}
            >
              Cancel
            </button>
          </div>
        )}

        {editor?.type === "project" && (
          <ProjectAnswer
            busy={busy}
            onPick={(project_id) => {
              onDecide({ action: "answer", payload: { project_id } });
            }}
            onCancel={() => {
              onMode("idle");
            }}
          />
        )}

        {(editor?.type === "number" || editor?.type === "text") && (
          <ValueForm
            editor={editor}
            busy={busy}
            onCancel={() => {
              onMode("idle");
            }}
            onSubmit={(payload) => {
              onDecide({
                action: mode === "answer" ? "answer" : "edit",
                payload,
              });
            }}
          />
        )}
      </div>
    </article>
  );
}
