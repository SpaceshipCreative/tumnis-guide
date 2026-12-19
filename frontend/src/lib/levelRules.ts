// The focus levels as the focus bar and the dashboard read them (P2-15, P4-01; FR-10.1,
// FR-10.6): each level's name, and Guardrail's one-task rules, the client's mirror of
// `focus/rules.py` (`current_guardrail_task`, `next_guardrail_task`, `guardrail_tasks`)
// over the day's plan as `GET /v1/plan/{day}` gives it.
import type {
  FocusCurrentOut,
  PlanItemViewOut,
  PlanOut,
} from "../api/types.gen";

export type Level = FocusCurrentOut["level"];

export const LEVEL_TEXT: Record<Level, string> = {
  quiet: "Quiet",
  nudge: "Nudge",
  coach: "Coach",
  guardrail: "Guardrail",
};

interface PlanRead {
  data: PlanOut | null | undefined;
  isPending: boolean;
  isError: boolean;
}

export function canStart(item: PlanItemViewOut) {
  return (
    !item.blocked &&
    (item.status === "backlog" || item.status === "today") &&
    (item.label === "human" || item.label === "hybrid" || item.label === "ai")
  );
}

/** Only live commitments for this workspace day can establish a finish. */
export function guardrailState(day: string | undefined, plan: PlanRead) {
  if (!day || plan.isPending) return { kind: "loading" } as const;
  if (plan.isError || plan.data === undefined) {
    return { kind: "unavailable", stale: plan.data !== undefined } as const;
  }
  if (plan.data === null) return { kind: "unpublished", day } as const;
  const live = plan.data.items
    .filter((item) => item.removed_at === null)
    .sort((a, b) => a.position - b.position);
  const issues = plan.data.issues.filter((issue) => issue.resolved_at === null);
  const chosen = live.filter((item) => item.accepted_at !== null);
  const current = currentGuardrailItem(chosen);
  const nextId = nextGuardrailItem(chosen, current)?.task_id;
  if (current) {
    return {
      kind: "current",
      day,
      current,
      nextId,
      remaining: guardrailItems(chosen).length - 1,
      issues,
    } as const;
  }
  // With no current task, the only unfinished choices are waiting on a person.
  const waiting = chosen.find((item) => item.status === "waiting_on_human");
  if (waiting) return { kind: "waiting", waiting, issues } as const;
  const suggestions = live.filter(
    (item) => item.accepted_at === null && item.status !== "done",
  );
  if (chosen.length && chosen.every((item) => item.status === "done")) {
    return { kind: "finished", chosen, suggestions, issues } as const;
  }
  const proposal = suggestions.find(canStart);
  if (proposal) {
    return {
      kind: "proposed",
      proposal,
      suggestions: suggestions.filter((item) => item !== proposal),
      issues,
    } as const;
  }
  const [other] = live;
  if (other || issues.length)
    return { kind: "attention", other, issues } as const;
  return { kind: "empty", day } as const;
}

const SKIPPED = new Set(["done", "waiting_on_human"]);

/** The plan's tasks still to do, by position: accepted, live, not Done, not waiting. */
export function guardrailItems(
  items: readonly PlanItemViewOut[],
): PlanItemViewOut[] {
  return items
    .filter(
      (i) =>
        i.removed_at === null &&
        i.accepted_at !== null &&
        !SKIPPED.has(i.status),
    )
    .sort((a, b) => a.position - b.position);
}

/** The one task Guardrail shows: the In progress one, else the first still to do. */
export function currentGuardrailItem(
  items: readonly PlanItemViewOut[],
): PlanItemViewOut | undefined {
  const left = guardrailItems(items);
  return left.find((i) => i.status === "in_progress") ?? left[0];
}

/** The task after `current` by the same rule: the one prepared ahead. */
export function nextGuardrailItem(
  items: readonly PlanItemViewOut[],
  current: PlanItemViewOut | undefined,
): PlanItemViewOut | undefined {
  if (current === undefined) return undefined;
  return guardrailItems(items).find((i) => i.position > current.position);
}
