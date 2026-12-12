// The pending mark (P0-25, FR-3.10): a capture still waiting to reach the server. After
// 23 hours warn about the long delay. Only older clients' keys lack a durable receipt.
import { usePendingTasks } from "./queue";

export const STALE_AFTER_MS = 23 * 60 * 60 * 1000; // (plan default)

export function PendingMark({
  idempotencyKey,
  now = Date.now(),
}: {
  idempotencyKey: string;
  now?: number;
}) {
  const item = usePendingTasks().find(
    (i) => i.idempotencyKey === idempotencyKey,
  );
  const stale = item !== undefined && now - item.createdAt > STALE_AFTER_MS;
  return (
    <span
      data-testid="pending-mark"
      className="inline-flex items-center gap-1 rounded-full bg-surface-muted px-2 text-xs font-medium text-muted"
    >
      <span aria-hidden="true">⟳</span>
      Waiting to sync
      {stale && (
        <span className="text-danger">
          {" "}
          {idempotencyKey.startsWith("capture:")
            ? "for nearly a day or longer. Check your connection."
            : "for nearly a day or longer. Check for a duplicate before retrying."}
        </span>
      )}
    </span>
  );
}
