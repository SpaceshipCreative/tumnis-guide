import { Link } from "@tanstack/react-router";

import { Card } from "../common/Card";
import { Icon } from "../common/icons";
import { BUTTON_QUIET, ERROR_TEXT, HINT } from "../common/ui";
import {
  replyStatusLabels,
  type useCommunicationDigest,
} from "../messages/useCommunicationDigest";

export function CommunicationSummary({
  digest,
}: {
  digest: ReturnType<typeof useCommunicationDigest>;
}) {
  const { data } = digest;
  return (
    <Card
      title="Communication"
      icon="messages"
      className="shrink-0"
      bodyClassName=""
      action={
        <Link
          to="/messages"
          search={{ digest: "all" }}
          className={`${BUTTON_QUIET} -mr-2 shrink-0 gap-1`}
        >
          Daily digest <Icon name="arrow" className="size-4" />
        </Link>
      }
    >
      {digest.isError ? (
        <p role="alert" className={`${ERROR_TEXT} px-4 py-2`}>
          Could not load the digest.{" "}
          <button
            className={BUTTON_QUIET}
            type="button"
            onClick={() => void digest.refetch()}
          >
            Try again
          </button>
        </p>
      ) : !data ? (
        <p role="status" className={`${HINT} p-4`}>
          Loading digest…
        </p>
      ) : (
        <div className="grid grid-cols-[1fr_1.3fr_1fr] divide-x divide-border text-center text-xs font-medium text-muted">
          {(
            [
              ["promises", "Promises due", data.promises.length],
              ["check-ins", "Check in with clients", data.check_ins.length],
            ] as const
          ).map(([key, label, count]) => (
            <Link
              key={key}
              to="/messages"
              search={{ digest: key }}
              className="flex min-h-20 flex-col-reverse items-center justify-end gap-1 px-1 py-3 text-balance hover:bg-accent-soft hover:text-accent"
            >
              {label}
              <span className="text-xl font-semibold text-accent tabular-nums">
                {count}
              </span>
            </Link>
          ))}
          <div className="flex flex-col-reverse items-center justify-end gap-1 px-1 py-3 text-balance">
            Needs my reply
            <span className="leading-7 font-semibold">
              {replyStatusLabels[data.reply_status]}
            </span>
          </div>
        </div>
      )}
    </Card>
  );
}
