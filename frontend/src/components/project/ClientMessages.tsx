// Display only what the signed-in project feed returned. Source text never becomes
// markup and opening the task form never writes a message or contacts the sender.
import { useInfiniteQuery } from "@tanstack/react-query";

import { tasksListClientMessagesInfiniteOptions } from "../../api/@tanstack/react-query.gen";
import type { ClientMessage } from "../../api/types.gen";
import { Card } from "../common/Card";
import { Icon } from "../common/icons";
import { BUTTON_QUIET, BUTTON_SECONDARY, ERROR_TEXT, HINT } from "../common/ui";
import { formatInstant } from "../dashboard/format";
import type { ClientLink } from "./ClientForms";

function sourceLink(raw: string | null) {
  if (!raw) return null;
  try {
    const url = new URL(raw);
    if (url.protocol === "https:" && !url.username && !url.password) return url;
  } catch {
    // A missing or malformed source URL leaves the rest of the message usable.
  }
  return null;
}

export function ClientMessages({
  projectId,
  clients,
  timezone,
  onFollow,
  onTask,
}: {
  projectId: string;
  clients: ClientLink[];
  timezone: string;
  onFollow: (message: ClientMessage) => void;
  onTask: (id: string) => void;
}) {
  const path = { project_id: projectId };
  const messages = useInfiniteQuery({
    ...tasksListClientMessagesInfiniteOptions({ path, query: { limit: 10 } }),
    initialPageParam: { path },
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchOnMount: "always",
  });
  const items = messages.data?.pages.flatMap((page) => page.items) ?? [];
  const names = new Map(
    clients.map((link) => [link.value.toLowerCase(), link.name]),
  );
  return (
    <Card
      title="Messages"
      action={
        <button
          type="button"
          className={`${BUTTON_QUIET} gap-1`}
          disabled={messages.isFetching}
          onClick={() => {
            void messages.refetch();
          }}
        >
          <Icon name="refresh" className="size-4" />
          Refresh
        </button>
      }
    >
      {messages.isPending ? (
        <p className={HINT}>Loading messages…</p>
      ) : messages.isError && !messages.isFetchNextPageError ? (
        <p className={ERROR_TEXT} role="alert">
          Messages could not be loaded. Refresh to try again.
        </p>
      ) : items.length === 0 ? (
        <p className={HINT}>
          No matching messages. Inbox Zero isn’t connected yet. You can still
          add follow-ups from calls, email or chat.
        </p>
      ) : (
        <>
          <ul className="divide-y divide-border">
            {items.map((message) => {
              const url = sourceLink(message.provider_url);
              const name = names.get(message.contact);
              const taskId = message.task_id;
              return (
                <li
                  key={message.id}
                  className="flex min-w-0 flex-col gap-1 py-2 text-sm wrap-anywhere"
                >
                  <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-1">
                    <span className="font-semibold">
                      {name ?? message.from_addr}
                    </span>
                    <time
                      className="text-xs text-muted"
                      dateTime={message.received_at}
                    >
                      {formatInstant(message.received_at, timezone)}
                    </time>
                  </div>
                  {name && (
                    <p className="text-xs text-muted">{message.from_addr}</p>
                  )}
                  <p className="font-medium">
                    {message.subject?.trim() ? message.subject : "No subject"}
                  </p>
                  {message.preview && (
                    <p className="text-muted">{message.preview}</p>
                  )}
                  <div className="mt-1 flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      className={BUTTON_SECONDARY}
                      onClick={() => {
                        if (taskId) onTask(taskId);
                        else onFollow(message);
                      }}
                    >
                      {taskId ? "Open task" : "Follow up"}
                    </button>
                    {url && (
                      <a
                        className={BUTTON_QUIET}
                        href={url.href}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        View original on {url.hostname}
                      </a>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
          {messages.isFetchNextPageError && (
            <p role="alert" className={ERROR_TEXT}>
              Older messages could not be loaded.
            </p>
          )}
          {messages.hasNextPage && (
            <button
              type="button"
              className={BUTTON_QUIET}
              disabled={messages.isFetching}
              onClick={() => {
                void messages.fetchNextPage();
              }}
            >
              Load older messages
            </button>
          )}
        </>
      )}
    </Card>
  );
}
