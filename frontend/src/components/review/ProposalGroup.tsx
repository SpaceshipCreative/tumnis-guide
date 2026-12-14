import type { ReactNode } from "react";

import type { ReviewItemOut } from "../../api/types.gen";
import { TaintBadge } from "../common/TaintBadge";
import {
  badge,
  BUTTON_PRIMARY,
  BUTTON_SECONDARY,
  CARD,
  CARD_TITLE,
} from "../common/ui";
import { formatInstant } from "../dashboard/format";

export interface ReviewGroup {
  key: string;
  source: string | null;
  items: ReviewItemOut[];
}
export type BulkAction = "accept" | "reject";

// The queue already ranks by impact and age. A group's first appearance is
// its highest-ranked member. Keyboard navigation follows this same order.
export function groupBySource(rows: ReviewItemOut[]) {
  const groups = new Map<string, ReviewGroup>();
  for (const item of rows) {
    const source =
      item.kind === "proposal" && typeof item.payload.source_key === "string"
        ? item.payload.source_key
        : null;
    const key = source ? `${item.project_id ?? ""}/${source}` : item.id;
    const group = groups.get(key);
    if (group) group.items.push(item);
    else groups.set(key, { key, source, items: [item] });
  }
  return [...groups.values()];
}

// Never decide a proposal the person hasn't loaded. A source may extend
// beyond the current page or gain new proposals before this request arrives.
export function bulkDecision(
  group: ReviewGroup,
  action: BulkAction,
  selected?: Set<string>,
) {
  const rows = selected
    ? group.items.filter((i) => selected.has(i.id))
    : group.items;
  const ids = rows.map((i) => i.target_id);
  const exclude =
    action === "accept"
      ? rows
          .filter((i) => i.payload.duplicate_of_task_id)
          .map((i) => i.target_id)
      : [];
  if (!group.source || ids.length === exclude.length) return;
  return { action, source_key: group.source, ids, exclude };
}

export function ProposalGroup({
  group,
  selected,
  busy,
  timeZone,
  onBulk,
  children,
}: {
  group: ReviewGroup;
  selected: Set<string>;
  busy: boolean;
  timeZone: string;
  onBulk: (action: BulkAction, selection?: Set<string>) => void;
  children: ReactNode;
}) {
  const first = group.items[0];
  if (!first || !group.source) return children;
  const p = first.payload;
  const sourceType = group.source.startsWith("note:")
    ? "Meeting"
    : group.source.startsWith("thread:")
      ? "Thread"
      : "Message";
  const title =
    typeof p.source_title === "string" && p.source_title
      ? p.source_title
      : sourceType;
  const when = typeof p.source_at === "string" ? p.source_at : first.created_at;
  const count = group.items.length;
  const duplicates = group.items.some((i) => i.payload.duplicate_of_task_id);
  const picked = group.items.filter((i) => selected.has(i.id)).length;
  const selection = picked ? selected : undefined;
  return (
    <section className={CARD} aria-label={title}>
      <header className="flex min-w-0 flex-col gap-2 rounded-t-xl bg-surface-muted px-4 py-3">
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
          <span>
            {sourceType} · {formatInstant(when, timeZone)}
          </span>
          <TaintBadge source={title} />
        </div>
        <div className="flex items-start justify-between gap-2">
          <h2 className={CARD_TITLE}>{title}</h2>
          <span className={badge("accent")}>
            {count} {count === 1 ? "proposal" : "proposals"}
          </span>
        </div>
        {typeof p.event_title === "string" && p.event_title !== title && (
          <p className="text-sm wrap-anywhere text-muted">{p.event_title}</p>
        )}
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className={BUTTON_PRIMARY}
            disabled={busy || !bulkDecision(group, "accept", selection)}
            onClick={() => {
              onBulk("accept", selection);
            }}
          >
            {picked ? `Accept selected (${String(picked)})` : "Accept all"}
          </button>
          <button
            type="button"
            className={BUTTON_SECONDARY}
            disabled={busy}
            onClick={() => {
              onBulk("reject", selection);
            }}
          >
            {picked ? "Reject selected" : "Reject all"}
          </button>
        </div>
        {duplicates && (
          <p className="text-xs text-muted">
            Possible duplicates are skipped when accepting a group.
          </p>
        )}
      </header>
      <div className="divide-y divide-border border-t border-border">
        {children}
      </div>
    </section>
  );
}
