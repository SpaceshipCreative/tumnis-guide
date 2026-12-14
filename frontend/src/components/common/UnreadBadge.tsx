import { useQuery } from "@tanstack/react-query";

import { messagesGetUnreadCountOptions } from "../../api/@tanstack/react-query.gen";

export function UnreadBadge({ compact }: { compact: boolean }) {
  const count = useQuery(messagesGetUnreadCountOptions()).data?.count;
  if (!count) return null;
  return (
    <>
      <span className="sr-only">{count} unread</span>
      <span
        aria-hidden="true"
        className={`rounded-full bg-accent px-1 text-center font-semibold text-accent-contrast tabular-nums ${compact ? "absolute top-0.5 right-0 min-w-4 text-[0.625rem] leading-4" : "ml-auto min-w-5 text-xs leading-5"}`}
      >
        {count > 99 ? "99+" : count}
      </span>
    </>
  );
}
