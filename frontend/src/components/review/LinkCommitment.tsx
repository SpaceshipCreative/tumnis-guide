// Reconcile two pieces of evidence without creating a second task. Selection
// only changes this form. The versioned decision is sent by Link task alone.
import { useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";

import { tasksGetCommitmentsOptions } from "../../api/@tanstack/react-query.gen";
import type { CommitmentCandidate, ReviewItemOut } from "../../api/types.gen";
import {
  BUTTON_PRIMARY,
  BUTTON_QUIET,
  BUTTON_SECONDARY,
  FIELD,
  FIELD_LABEL,
  HINT,
} from "../common/ui";
import { ContextItemPanel } from "../task/ContextItemPanel";
import { LABELS } from "./slots";
import type { DecideAction } from "./ReviewItemCard";

const REASON: Record<CommitmentCandidate["reason"], string> = {
  source: "Already cites this source",
  suggested: "Possible duplicate",
  title: "Matching title",
  contact: "Same contact",
  other: "",
};

function owner(value: unknown) {
  return LABELS.find((option) => option.value === value)?.text ?? "Unknown";
}

export function deadline(value: string | null) {
  if (!value) return "No date";
  return new Intl.DateTimeFormat("en-US", {
    dateStyle: "medium",
    timeZone: "UTC",
  }).format(new Date(value + "T00:00:00Z"));
}

interface Props {
  item: ReviewItemOut;
  busy: boolean;
  onDecide: (decision: DecideAction) => void;
  onCancel: () => void;
}

type DateChoice = "task" | "proposal";

export function LinkCommitment({ item, busy, onDecide, onCancel }: Props) {
  const name = useId();
  const [query, setQuery] = useState("");
  const [source, setSource] = useState(false);
  const [picked, setPicked] = useState<CommitmentCandidate>();
  const [choice, setChoice] = useState<DateChoice | null>(null);
  const options = useQuery({
    ...tasksGetCommitmentsOptions({ path: { id: item.id } }),
    refetchOnMount: "always",
    gcTime: 0,
  });
  const due =
    typeof item.payload.due_on === "string" ? item.payload.due_on : null;
  const needle = query.trim().toLowerCase();
  const candidates =
    options.data?.items.filter((candidate) =>
      [candidate.title, candidate.client_contact].some((field) =>
        field?.toLowerCase().includes(needle),
      ),
    ) ?? [];
  // A live refresh can replace or remove a candidate while the chooser is open.
  // A newer version requires a fresh selection, including the date decision.
  const task = candidates.find(
    (row) => row.id === picked?.id && row.version === picked.version,
  );
  const conflict = task && due && due !== task.due_on;
  const dateChoice = conflict ? choice : null;
  const ready =
    task &&
    !options.isError &&
    !options.isFetching &&
    !busy &&
    (!conflict || choice !== null);
  return (
    <div className="flex min-w-0 flex-col gap-3 rounded-lg bg-surface-muted p-3 text-sm wrap-anywhere">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold">Link to an open task</h3>
        {typeof item.payload.context_item_id === "string" && (
          <button
            type="button"
            className={BUTTON_QUIET}
            aria-expanded={source}
            onClick={() => {
              setSource(!source);
            }}
          >
            {source ? "Hide source" : "View source"}
          </button>
        )}
      </div>
      {source && typeof item.payload.context_item_id === "string" && (
        <ContextItemPanel id={item.payload.context_item_id} />
      )}
      {options.isError ? (
        <div role="alert" className="flex flex-wrap items-center gap-2">
          <span className="text-danger">
            {options.error.code === "source_changed"
              ? "This source changed. Review the latest request before linking."
              : "Unable to load the available tasks."}
          </span>
          <button
            type="button"
            className={BUTTON_SECONDARY}
            onClick={() => {
              void options.refetch();
            }}
          >
            Retry
          </button>
        </div>
      ) : options.isPending ? (
        <p role="status" className={HINT}>
          Loading open tasks…
        </p>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <p className="text-xs font-semibold text-muted">Proposal</p>
              <p>{owner(item.payload.label)}</p>
              <p>{deadline(due)}</p>
              <p className={HINT}>
                {options.data.contact ?? "Unknown contact"}
              </p>
            </div>
            <div>
              <p className="text-xs font-semibold text-muted">Existing task</p>
              {task ? (
                <>
                  <p>{owner(task.label)}</p>
                  <p>{deadline(task.due_on)}</p>
                  <p className={HINT}>
                    {task.client_contact ?? "Unknown contact"}
                  </p>
                </>
              ) : (
                <p className={HINT}>Choose a task to compare.</p>
              )}
            </div>
          </div>
          {options.data.items.length > 0 && (
            <label className={FIELD_LABEL}>
              Find a task
              <input
                autoFocus
                type="search"
                className={FIELD}
                disabled={busy}
                value={query}
                placeholder="Search by title or contact"
                onChange={(event) => {
                  setQuery(event.target.value);
                  setPicked(undefined);
                  setChoice(null);
                }}
              />
            </label>
          )}
          {picked && !task && (
            <p role="status" className="text-danger">
              That task changed. Choose a task again to review the latest
              details.
            </p>
          )}
          {candidates.length > 0 ? (
            <fieldset className="min-w-0" disabled={busy}>
              <legend className="sr-only">Open tasks in this project</legend>
              <div className="max-h-48 divide-y divide-border overflow-y-auto rounded-lg border border-border bg-surface">
                {candidates.map((row) => (
                  <label
                    key={row.id}
                    className="flex min-h-11 cursor-pointer items-center gap-3 px-3 py-2 hover:bg-surface-muted has-checked:bg-accent-soft"
                  >
                    <input
                      type="radio"
                      name={name}
                      className="size-4 shrink-0 accent-accent"
                      checked={row.id === task?.id}
                      aria-label={row.title}
                      onChange={() => {
                        setPicked(row);
                        setChoice(null);
                      }}
                    />
                    <span className="flex min-w-0 flex-col gap-1">
                      <span className="font-medium">{row.title}</span>
                      <span className="text-xs text-muted">
                        {[
                          REASON[row.reason],
                          owner(row.label),
                          deadline(row.due_on),
                        ]
                          .filter(Boolean)
                          .join(" · ")}
                      </span>
                    </span>
                  </label>
                ))}
              </div>
            </fieldset>
          ) : (
            <p role="status" className={HINT}>
              {options.data.items.length
                ? "No tasks match this search."
                : "This project has no open tasks to link."}
            </p>
          )}
          {task && (
            <>
              <p className={HINT}>
                Linking keeps the task’s title, owner and client.
              </p>
              {conflict && (
                <fieldset className="min-w-0" disabled={busy}>
                  <legend className="font-semibold">
                    Which deadline should the task use?
                  </legend>
                  {(["task", "proposal"] as const).map((option) => {
                    const label =
                      option === "task"
                        ? "Keep task date"
                        : "Use proposed date";
                    return (
                      <label
                        key={option}
                        className="flex min-h-11 cursor-pointer items-center gap-3 py-1"
                      >
                        <input
                          type="radio"
                          name={name + "-date"}
                          className="size-4 shrink-0 accent-accent"
                          checked={choice === option}
                          aria-label={label}
                          onChange={() => {
                            setChoice(option);
                          }}
                        />
                        <span>
                          {label} ·{" "}
                          {deadline(option === "task" ? task.due_on : due)}
                        </span>
                      </label>
                    );
                  })}
                </fieldset>
              )}
            </>
          )}
        </>
      )}
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          className={BUTTON_PRIMARY}
          disabled={!ready}
          onClick={() => {
            if (ready)
              onDecide({
                action: "edit",
                payload: {
                  link: {
                    task_id: task.id,
                    version: task.version,
                    date_choice: dateChoice,
                  },
                },
              });
          }}
        >
          Link task
        </button>
        <button
          type="button"
          className={BUTTON_SECONDARY}
          onClick={onCancel}
          disabled={busy}
        >
          Cancel
        </button>
      </div>
    </div>
  );
}
