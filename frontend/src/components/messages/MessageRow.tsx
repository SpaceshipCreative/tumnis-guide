import { Link } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";

import { messagesGetMessage } from "../../api/sdk.gen";
import type { ClientMessage, ReadState } from "../../api/types.gen";
import { zReadState } from "../../api/zod.gen";
import { apiWrite, useWrite } from "../../lib/fetch";
import { invalidateMessageViews } from "../../lib/task-cache";
import { Icon } from "../common/icons";
import { BUTTON_QUIET, BUTTON_SECONDARY, ERROR_TEXT } from "../common/ui";
import { formatInstant } from "../dashboard/format";

export function SourceLink({ raw }: { raw: string | null }) {
  if (!raw) return null;
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return null;
  }
  if (url.protocol !== "https:" || url.username || url.password) return null;
  return (
    <a
      className={`${BUTTON_QUIET} max-w-full wrap-anywhere`}
      href={url.href}
      target="_blank"
      rel="noopener noreferrer"
    >
      View original on {url.hostname}
    </a>
  );
}

export function ProjectLink({ id, name }: { id: string; name: string }) {
  return (
    <Link
      to="/projects/$projectId"
      params={{ projectId: id }}
      search={{ view: "inbox" }}
      className="inline-flex min-h-11 items-center gap-1 text-sm font-medium text-accent hover:underline md:min-h-8"
    >
      <Icon name="projects" className="size-4 shrink-0" />
      {name}
    </Link>
  );
}

export function MessageRow({
  message,
  timezone,
  name,
  workspace,
  onFollow,
  onTask,
  onExpand,
}: {
  message: ClientMessage;
  timezone: string;
  name?: string | null | undefined;
  workspace?: boolean;
  onFollow: (message: ClientMessage) => void;
  onTask: (id: string) => void;
  onExpand?: (open: boolean) => void;
}) {
  const [body, setBody] = useState<string>();
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const [opening, setOpening] = useState(false);
  const [failed, setFailed] = useState(false);
  const expanded = body !== undefined;
  const read = useWrite<ReadState & { idempotencyKey?: string }, ReadState>({
    mutationFn: ({ is_read, idempotencyKey }) =>
      apiWrite({
        kind: "create",
        method: "POST",
        path: `/messages/${message.id}/read`,
        body: { is_read },
        idempotencyKey,
        schema: zReadState,
      }),
    onSuccess: (_state, _vars, _snapshot, ctx) =>
      invalidateMessageViews(ctx.client),
  });

  async function toggle() {
    if (expanded) {
      setBody(undefined);
      onExpand?.(false);
      return;
    }
    const controller = new AbortController();
    request.current = controller;
    setOpening(true);
    setFailed(false);
    try {
      const { data } = await messagesGetMessage({
        path: { message_id: message.id },
        signal: controller.signal,
        throwOnError: true,
      });
      if (controller.signal.aborted) return;
      setBody(
        data.body_text?.trim() ? data.body_text : "No plain text is available.",
      );
      onExpand?.(true);
      if (!message.is_read) read.mutate({ is_read: true });
    } catch {
      if (!controller.signal.aborted) setFailed(true);
    } finally {
      setOpening(false);
    }
  }

  return (
    <li className="flex min-w-0 flex-col gap-1 py-3 text-sm wrap-anywhere">
      <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-1">
        <span className="flex min-w-0 items-center gap-2">
          {!message.is_read && (
            <span className="size-2 shrink-0 rounded-full bg-accent">
              <span className="sr-only">Unread</span>
            </span>
          )}
          <span className={message.is_read ? "text-muted" : "font-semibold"}>
            {name ?? message.from_addr}
          </span>
        </span>
        <time className="text-xs text-muted" dateTime={message.received_at}>
          {formatInstant(message.received_at, timezone)}
        </time>
      </div>
      {name && <p className="text-xs text-muted">{message.from_addr}</p>}
      <button
        type="button"
        aria-expanded={expanded}
        disabled={opening}
        className={`flex min-h-11 w-full items-center justify-between gap-2 rounded text-left hover:text-accent md:min-h-8 ${message.is_read ? "font-medium" : "font-semibold"}`}
        onClick={() => {
          void toggle();
        }}
      >
        {message.subject?.trim() ? message.subject : "No subject"}
        <Icon
          name="down"
          className={`size-4 shrink-0 text-muted ${expanded ? "rotate-180" : ""}`}
        />
      </button>
      {opening ? (
        <p role="status">Opening message…</p>
      ) : expanded ? (
        <p className="rounded-lg bg-surface-muted p-3 leading-relaxed whitespace-pre-wrap">
          {body}
        </p>
      ) : (
        message.preview && (
          <p className="line-clamp-2 text-muted">{message.preview}</p>
        )
      )}
      {failed && (
        <p className={ERROR_TEXT} role="alert">
          Could not open this message. Select the subject to try again.
        </p>
      )}
      {read.isError && (
        <p className={ERROR_TEXT} role="alert">
          Could not save the read status. Try again.
        </p>
      )}
      <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1">
        {workspace &&
          (message.project_id && message.project_name ? (
            <ProjectLink id={message.project_id} name={message.project_name} />
          ) : (
            <span className="text-xs text-muted">
              Shared client · Multiple projects
            </span>
          ))}
        <div className="flex flex-wrap items-center gap-1 md:ml-auto">
          {(!workspace || message.project_id) && (
            <button
              type="button"
              className={BUTTON_SECONDARY}
              onClick={() => {
                if (message.task_id) onTask(message.task_id);
                else onFollow(message);
              }}
            >
              {message.task_id ? "Open task" : "Follow up"}
            </button>
          )}
          <button
            type="button"
            className={BUTTON_QUIET}
            disabled={opening || read.isPending}
            onClick={() => {
              read.mutate({ is_read: !message.is_read });
            }}
          >
            {message.is_read ? "Mark unread" : "Mark read"}
          </button>
          {(expanded || !workspace) && (
            <SourceLink raw={message.provider_url} />
          )}
        </div>
      </div>
    </li>
  );
}
