import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState, type ReactNode } from "react";

import { messagesGetMessageOptions } from "../../api/@tanstack/react-query.gen";
import type { ClientMessage, MeetingMaterial } from "../../api/types.gen";
import { useMediaQuery } from "../../lib/media";
import { uiStore } from "../../stores/uiStore";
import { Icon, type IconName } from "../common/icons";
import { BUTTON_QUIET, HINT } from "../common/ui";
import { formatDay, formatInstant } from "../dashboard/format";
import { SourceLink } from "./MessageRow";

const SOURCE =
  "inline-flex min-h-11 items-center gap-2 text-left text-sm font-semibold hover:text-accent hover:underline md:min-h-8";
const DATE = "text-xs text-muted";

function Section({
  title,
  icon,
  children,
}: {
  title: string;
  icon: IconName;
  children: ReactNode;
}) {
  return (
    <section className="mt-4 border-t border-border pt-4">
      <h4 className="flex items-center gap-2 font-semibold">
        <Icon name={icon} className="size-4 text-accent" />
        {title}
      </h4>
      <ul className="divide-y divide-border">{children}</ul>
    </section>
  );
}

function Thread({
  message,
  timezone,
}: {
  message: ClientMessage;
  timezone: string;
}) {
  const [open, setOpen] = useState(false);
  const body = useQuery({
    ...messagesGetMessageOptions({ path: { message_id: message.id } }),
    enabled: open,
    gcTime: 0,
    retry: false,
    staleTime: 0,
  });
  return (
    <li className="py-2">
      <button
        type="button"
        className={SOURCE}
        aria-expanded={open}
        onClick={() => {
          setOpen(!open);
        }}
      >
        {message.subject ?? "No subject"}
        <Icon
          name="down"
          className={`size-4 shrink-0 text-accent ${open ? "rotate-180" : ""}`}
        />
      </button>
      <p className={DATE}>
        {message.from_addr} ·{" "}
        <time dateTime={message.received_at}>
          {formatInstant(message.received_at, timezone)}
        </time>
      </p>
      <p className={`${HINT} mt-1 whitespace-pre-wrap`}>
        {open
          ? body.isError || body.isPaused
            ? "Message unavailable."
            : body.isFetching
              ? "Loading message…"
              : (body.data?.body_text ?? "No message text.")
          : message.preview}
      </p>
      <SourceLink raw={message.provider_url} />
    </li>
  );
}

export function MeetingSources({
  data,
  meetingDay,
  timezone,
  onChange,
  onClose,
}: {
  data: MeetingMaterial;
  meetingDay: string;
  timezone: string;
  onChange: (() => void) | undefined;
  onClose: () => void;
}) {
  const {
    project_id: projectId,
    brief,
    questions,
    decisions,
    threads,
    promises,
    requests,
  } = data;
  const rail = useMediaQuery("(min-width: 1024px)");
  const params = { projectId };
  const dayLabel = (day: string) =>
    day.slice(0, 4) === meetingDay.slice(0, 4) ? formatDay(day) : day;
  const nothingOpen = !(
    questions.length ||
    decisions.length ||
    promises.length ||
    threads.length ||
    requests.length
  );
  return (
    <div className="mt-4">
      <div className="flex flex-wrap items-center justify-between gap-x-2">
        <h3 className="text-lg font-semibold">{data.project_name}</h3>
        {onChange && (
          <button type="button" className={BUTTON_QUIET} onClick={onChange}>
            Change project
          </button>
        )}
      </div>
      <div className="mt-2">
        <div className="flex flex-wrap items-center justify-between gap-x-2">
          <Link
            to="/projects/$projectId"
            params={params}
            search={{ view: "tasks" }}
            className={`${SOURCE} text-accent`}
            onClick={() => {
              onClose();
              uiStore.trigger.requestContextSection({ section: "brief" });
              if (!rail) uiStore.trigger.setContextSheet({ open: true });
            }}
          >
            Project brief <Icon name="arrow" className="size-4" />
          </Link>
          {brief && (
            <time className={DATE} dateTime={brief.updated_at}>
              Updated {formatInstant(brief.updated_at, timezone)}
            </time>
          )}
        </div>
        <p className={`${HINT} line-clamp-4 whitespace-pre-wrap`}>
          {brief?.body_md?.trim() ? brief.body_md : "No project brief yet."}
        </p>
      </div>
      {nothingOpen && (
        <p className={`${HINT} mt-5 border-t border-border pt-4`}>
          No decisions, questions, client work or conversations to show yet.
        </p>
      )}
      {questions.length > 0 && (
        <Section title="Open questions" icon="help">
          {questions.map((q) => (
            <li key={q.id} className="pt-1">
              <Link
                to="/review"
                search={{ item: q.id }}
                onClick={onClose}
                className={SOURCE}
              >
                {q.text}
                <Icon name="arrow" className="size-4 shrink-0 text-accent" />
              </Link>
              <p className={DATE}>
                Asked{" "}
                <time dateTime={q.at}>{formatInstant(q.at, timezone)}</time>
              </p>
            </li>
          ))}
        </Section>
      )}
      {promises.length > 0 && (
        <Section title="Open promises" icon="tasks">
          {promises.map((p) => (
            <li key={p.id} className="pt-1">
              <Link
                to="/projects/$projectId"
                params={params}
                search={{ view: "inbox", task: p.id }}
                onClick={onClose}
                className={SOURCE}
              >
                {p.title}
                <Icon name="arrow" className="size-4 shrink-0 text-accent" />
              </Link>
              <p className={DATE}>
                {p.contact} ·{" "}
                {p.due_on ? (
                  <time dateTime={p.due_on}>Due {dayLabel(p.due_on)}</time>
                ) : (
                  <time dateTime={p.created_at}>
                    Created {formatInstant(p.created_at, timezone)}
                  </time>
                )}
              </p>
            </li>
          ))}
        </Section>
      )}
      {requests.length > 0 && (
        <Section title="Waiting for client" icon="clock">
          {requests.map((r) => (
            <li key={r.id} className="pt-1">
              <Link
                to="/projects/$projectId"
                params={params}
                search={{ view: "inbox" }}
                hash={`request-${r.id}`}
                onClick={onClose}
                className={SOURCE}
              >
                {r.expected_response}
                <Icon name="arrow" className="size-4 shrink-0 text-accent" />
              </Link>
              <p className={`${DATE} flex flex-wrap gap-x-2 gap-y-1`}>
                <span>{r.contact}</span>
                <time dateTime={r.requested_on}>
                  Requested {dayLabel(r.requested_on)}
                </time>
                <time dateTime={r.check_in_on}>
                  Check in {dayLabel(r.check_in_on)}
                </time>
              </p>
              <SourceLink raw={r.source_url ?? null} />
            </li>
          ))}
        </Section>
      )}
      {decisions.length > 0 && (
        <Section title="Approved decisions" icon="check">
          {decisions.map((d) => (
            <li key={d.id} className="pt-1">
              <Link
                to="/projects/$projectId"
                params={params}
                search={{ task: d.task_id, run: d.run_id }}
                onClick={onClose}
                className={SOURCE}
              >
                {d.text}
                <Icon name="arrow" className="size-4 shrink-0 text-accent" />
              </Link>
              <p className={DATE}>
                Approved{" "}
                <time dateTime={d.at}>{formatInstant(d.at, timezone)}</time>
              </p>
            </li>
          ))}
        </Section>
      )}
      {threads.length > 0 && (
        <Section title="Recent conversations" icon="messages">
          {threads.map((message) => (
            <Thread key={message.id} message={message} timezone={timezone} />
          ))}
        </Section>
      )}
    </div>
  );
}
