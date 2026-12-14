import { useState } from "react";

import type { ReviewItemOut } from "../../api/types.gen";
import {
  BUTTON_PRIMARY,
  BUTTON_SECONDARY,
  FIELD,
  FIELD_LABEL,
} from "../common/ui";
import type { DecideAction } from "./ReviewItemCard";
import { LABELS } from "./slots";

export function ProposalForm({
  item,
  reject,
  busy,
  onDecide,
  onCancel,
}: {
  item: ReviewItemOut;
  reject: boolean;
  busy: boolean;
  onDecide: (decision: DecideAction) => void;
  onCancel: () => void;
}) {
  const draft = item.payload;
  const [label, setLabel] = useState(
    typeof draft.label === "string" ? draft.label : "human",
  );
  return (
    <form
      className="flex min-w-0 flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (busy) return;
        const fields = event.currentTarget.elements;
        const value = (key: string) => {
          const input = fields.namedItem(key);
          return input instanceof HTMLInputElement ||
            input instanceof HTMLTextAreaElement
            ? input.value.trim()
            : "";
        };
        if (reject) {
          onDecide({
            action: "reject",
            payload: { reason: value("reason") || null },
          });
          return;
        }
        onDecide({
          action: "edit",
          payload: {
            title: value("title"),
            label,
            first_action: value("first_action"),
            estimate_minutes:
              label === "ai" ? null : Number(value("estimate_minutes")),
            acceptance_criteria: value("acceptance_criteria"),
          },
        });
      }}
    >
      {reject ? (
        <label className={FIELD_LABEL}>
          Reason for rejecting (optional)
          <input className={FIELD} name="reason" autoFocus maxLength={1000} />
          <span className="text-xs text-muted">
            Escape rejects without a reason.
          </span>
        </label>
      ) : (
        <>
          <label className={FIELD_LABEL}>
            Title
            <input
              name="title"
              className={FIELD}
              required
              pattern=".*\S.*"
              maxLength={500}
              autoFocus
              defaultValue={typeof draft.title === "string" ? draft.title : ""}
            />
          </label>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className={FIELD_LABEL}>
              Label
              <select
                className={FIELD}
                value={label}
                onChange={(e) => {
                  setLabel(e.target.value);
                }}
              >
                {LABELS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.text}
                  </option>
                ))}
              </select>
            </label>
            {label !== "ai" && (
              <label className={FIELD_LABEL}>
                Estimate in minutes
                <input
                  className={FIELD}
                  name="estimate_minutes"
                  type="number"
                  required
                  min={1}
                  max={960}
                  defaultValue={
                    typeof draft.estimate_minutes === "number"
                      ? draft.estimate_minutes
                      : ""
                  }
                />
              </label>
            )}
          </div>
          <label className={FIELD_LABEL}>
            First action
            <input
              className={FIELD}
              name="first_action"
              required
              pattern=".*\S.*"
              maxLength={8000}
              defaultValue={
                typeof draft.first_action === "string" ? draft.first_action : ""
              }
            />
          </label>
          <label className={FIELD_LABEL}>
            Acceptance criteria (optional)
            <textarea
              name="acceptance_criteria"
              className={FIELD}
              rows={2}
              maxLength={8000}
              defaultValue={
                typeof draft.acceptance_criteria === "string"
                  ? draft.acceptance_criteria
                  : ""
              }
            />
          </label>
        </>
      )}
      <div className="flex flex-wrap gap-2">
        <button type="submit" className={BUTTON_PRIMARY} disabled={busy}>
          {reject ? "Reject" : "Save and accept"}
        </button>
        <button type="button" className={BUTTON_SECONDARY} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
