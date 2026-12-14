import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import * as z from "zod";

import {
  planningGetCommunicationDigestOptions,
  tasksListMessagesInfiniteOptions,
} from "../api/@tanstack/react-query.gen";
import type { ClientMessage } from "../api/types.gen";
import { Icon } from "../components/common/icons";
import { BUTTON_QUIET, CARD, ERROR_TEXT, HINT } from "../components/common/ui";
import { localDay } from "../components/dashboard/format";
import { DailyDigest } from "../components/messages/DailyDigest";
import { FeedFooter } from "../components/messages/FeedFooter";
import { MeetingNotes } from "../components/messages/MeetingNotes";
import { MessageRow } from "../components/messages/MessageRow";
import { FollowUpForm } from "../components/project/ClientForms";
import { workspaceQuery } from "../components/settings/queries";
import { loaderRead } from "../lib/loader";

export const Route = createFileRoute("/messages")({
  validateSearch: z.object({
    digest: z
      .enum(["all", "promises", "check-ins"])
      .optional()
      .catch(undefined),
    view: z.enum(["unread", "meetings"]).optional().catch(undefined),
  }),
  loaderDeps: ({ search }) => ({ digest: !!search.digest }),
  loader: async ({ deps, context: { queryClient } }) => {
    if (deps.digest)
      await loaderRead(queryClient, planningGetCommunicationDigestOptions());
  },
  component: Messages,
});

const views = [
  ["all", "All", {}],
  ["unread", "Unread", { view: "unread" }],
  ["meetings", "Meeting notes", { view: "meetings" }],
  ["digest", "Daily digest", { digest: "all" }],
] as const;

function Messages() {
  const { digest, view } = Route.useSearch();
  const navigate = Route.useNavigate();
  const active = digest ? "digest" : (view ?? "all");
  const timezone = useQuery(workspaceQuery()).data?.timezone ?? "UTC";
  return (
    <section className="mx-auto flex max-w-4xl flex-col gap-5">
      <div className="flex flex-col gap-1">
        <h1 className="text-2xl font-semibold tracking-tight">Messages</h1>
        <p className={HINT}>
          Client messages, meeting notes and follow-ups across your projects.
        </p>
      </div>
      <div className={CARD}>
        <div
          className="flex flex-wrap justify-between gap-x-1 border-b border-border px-3 sm:justify-start sm:gap-x-4 sm:px-4"
          role="group"
          aria-label="Show messages"
        >
          {views.map(([key, label, search]) => (
            <button
              type="button"
              key={label}
              aria-pressed={key === active}
              onClick={() => {
                void navigate({ search });
              }}
              className="min-h-12 border-b-2 border-transparent px-1 text-sm font-medium text-muted hover:text-accent aria-pressed:border-accent aria-pressed:font-semibold aria-pressed:text-accent"
            >
              {label}
            </button>
          ))}
        </div>
        {digest ? (
          <DailyDigest filter={digest} />
        ) : view === "meetings" ? (
          <MeetingNotes timezone={timezone} />
        ) : (
          <MailList key={view} unread={view === "unread"} timezone={timezone} />
        )}
      </div>
    </section>
  );
}

function MailList({ unread, timezone }: { unread: boolean; timezone: string }) {
  const navigate = useNavigate();
  const [follow, setFollow] = useState<ClientMessage>();
  // Keep the opened reader in place while the server removes it from the unread results.
  const [pinned, setPinned] = useState<{
    message: ClientMessage;
    index: number;
  }>();
  const query = { limit: 20, unread_only: unread };
  const messages = useInfiniteQuery({
    ...tasksListMessagesInfiniteOptions({ query }),
    initialPageParam: { query },
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchOnMount: "always",
  });
  const items = messages.data?.pages.flatMap((page) => page.items) ?? [];
  if (pinned && !items.some((m) => m.id === pinned.message.id)) {
    items.splice(pinned.index, 0, pinned.message);
  }
  return (
    <div className="px-4 pb-2 sm:px-5">
      {messages.isPending ? (
        <p role="status" className={`${HINT} py-6`}>
          Loading messages…
        </p>
      ) : messages.isError && !messages.isFetchNextPageError ? (
        <p role="alert" className={`${ERROR_TEXT} py-6`}>
          Could not load messages. Refresh to try again.
        </p>
      ) : items.length === 0 ? (
        <div className="mx-auto flex max-w-sm flex-col items-center gap-2 py-10 text-center">
          <Icon
            name={unread ? "check" : "messages"}
            className="mb-1 size-8 text-accent"
          />
          <h2 className="font-semibold">
            {unread ? "No unread messages" : "No client messages yet"}
          </h2>
          <p className={HINT}>
            {unread
              ? "You’re caught up on incoming client messages."
              : "Add a person or company in a project’s Inbox. Messages saved in Tumnis from matching addresses will appear here."}
          </p>
          {!unread && (
            <Link to="/projects" className={BUTTON_QUIET}>
              View projects
            </Link>
          )}
        </div>
      ) : (
        <ul className="divide-y divide-border">
          {items.map((message, index) => (
            <MessageRow
              key={message.id}
              workspace
              message={message}
              timezone={timezone}
              onExpand={(open) => {
                if (unread)
                  setPinned(
                    open
                      ? { message: { ...message, is_read: true }, index }
                      : undefined,
                  );
              }}
              onFollow={setFollow}
              onTask={(task) => {
                if (message.project_id)
                  void navigate({
                    to: "/projects/$projectId",
                    params: { projectId: message.project_id },
                    search: { view: "inbox", task },
                  });
              }}
            />
          ))}
        </ul>
      )}
      <FeedFooter feed={messages} label="messages" />
      {follow?.project_id && (
        <FollowUpForm
          projectId={follow.project_id}
          onCreated={(taskId) => {
            if (pinned?.message.id === follow.id) {
              setPinned({
                ...pinned,
                message: { ...pinned.message, task_id: taskId },
              });
            }
          }}
          message={follow}
          clients={[
            {
              kind: follow.contact.includes("@") ? "person" : "domain",
              value: follow.contact,
            },
          ]}
          today={localDay(new Date(), timezone)}
          onClose={() => {
            setFollow(undefined);
          }}
        />
      )}
    </div>
  );
}
