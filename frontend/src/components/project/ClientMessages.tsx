// Display only what the signed-in project feed returned. Source text never becomes
// markup and opening the task form never writes a message or contacts the sender.
import { useInfiniteQuery } from "@tanstack/react-query";

import { tasksListClientMessagesInfiniteOptions } from "../../api/@tanstack/react-query.gen";
import type { ClientMessage } from "../../api/types.gen";
import { Card } from "../common/Card";
import { Icon } from "../common/icons";
import { BUTTON_QUIET, ERROR_TEXT, HINT } from "../common/ui";
import { MessageRow } from "../messages/MessageRow";
import type { ClientLink } from "./ClientForms";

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
            {items.map((message) => (
              <MessageRow
                key={message.id}
                message={message}
                name={names.get(message.contact)}
                timezone={timezone}
                onTask={onTask}
                onFollow={onFollow}
              />
            ))}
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
