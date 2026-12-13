// The review badge (P0-23, FR-1.4): how many decisions wait for the human, linking to the
// review queue (P1-13). A live `review_item` message refreshes the count (LIVE_MAP).
// The count shows even at 0 (the header's bell hides it then), so the acceptance specs
// read it here (A2.1, A2.2).
import { Link } from "@tanstack/react-router";

export function ReviewBadge({ count }: { count: number }) {
  return (
    <Link
      to="/review"
      className="inline-flex min-h-11 items-center gap-2 rounded-lg border border-border bg-surface px-3 text-sm font-medium shadow-card hover:bg-surface-muted md:min-h-10"
    >
      <span
        data-testid="review-count"
        className={`rounded-full px-2 font-semibold tabular-nums ${count > 0 ? "bg-accent-soft text-accent" : "bg-surface-muted text-muted"}`}
      >
        {count}
      </span>{" "}
      to review
    </Link>
  );
}
