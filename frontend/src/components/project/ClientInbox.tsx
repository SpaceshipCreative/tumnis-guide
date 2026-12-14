// A project owns the contact list. The task list owns its follow-ups, including
// completion and rescheduling. There is no separate copy of either in the Inbox.
import { useState } from "react";

import type { ClientMessage } from "../../api/types.gen";
import { ClientMessages } from "./ClientMessages";
import { Card } from "../common/Card";
import {
  badge,
  BUTTON_PRIMARY,
  BUTTON_QUIET,
  BUTTON_SECONDARY,
  ERROR_TEXT,
  HINT,
} from "../common/ui";
import { formatDay } from "../dashboard/format";
import { ClientForm, type ClientLink, FollowUpForm } from "./ClientForms";
import { ClientExpectations } from "./ClientExpectations";
import type { ReminderEditor } from "./ReminderForm";
import type { Project, Task } from "./types";

type Editor =
  | { kind: "follow"; message?: ClientMessage }
  | { kind: "add" | "edit" | "remove"; project: Project; link?: ClientLink };

function DueDate({ day, today }: { day: string | null; today: string }) {
  if (!day) return <span className={badge("neutral")}>No date</span>;
  const label = day.slice(0, 4) === today.slice(0, 4) ? formatDay(day) : day;
  return (
    <time
      dateTime={day}
      className={badge(
        day < today ? "danger" : day === today ? "warning" : "neutral",
      )}
    >
      {day < today ? `Overdue · ${label}` : day === today ? "Due today" : label}
    </time>
  );
}

function FollowUps({
  tasks,
  failed,
  today,
  clients,
  onTask,
  onAdd,
  onWait,
}: {
  tasks: Task[] | undefined;
  failed: boolean;
  today: string;
  clients: ClientLink[];
  onTask: (taskId: string) => void;
  onAdd: () => void;
  onWait: ((task: Task) => void) | undefined;
}) {
  const [showDone, setShowDone] = useState(false);
  const names = new Map(
    clients.map((link) => [link.value.toLowerCase(), link.name]),
  );
  const open = tasks?.filter((task) => task.status !== "done") ?? [];
  const done = tasks?.filter((task) => task.status === "done") ?? [];
  const visible =
    showDone && done.length > 0
      ? done.sort((a, b) =>
          (b.completed_at ?? "").localeCompare(a.completed_at ?? ""),
        )
      : open.sort((a, b) => (a.due_on ?? "z").localeCompare(b.due_on ?? "z"));
  return (
    <Card
      title="Follow-ups"
      action={
        clients.length > 0 && (
          <button
            type="button"
            className={BUTTON_PRIMARY}
            onClick={() => {
              setShowDone(false);
              onAdd();
            }}
          >
            Add follow-up
          </button>
        )
      }
    >
      {failed ? (
        <p role="alert" className={ERROR_TEXT}>
          Follow-ups could not be loaded.
        </p>
      ) : !tasks ? (
        <p className={HINT}>Loading follow-ups…</p>
      ) : (
        <>
          {done.length > 0 && (
            <div className="flex gap-1">
              {([false, true] as const).map((completed) => (
                <button
                  key={String(completed)}
                  type="button"
                  aria-pressed={completed === showDone}
                  className={`${BUTTON_QUIET} aria-pressed:bg-accent-soft`}
                  onClick={() => {
                    setShowDone(completed);
                  }}
                >
                  {completed
                    ? `Completed (${String(done.length)})`
                    : `Open (${String(open.length)})`}
                </button>
              ))}
            </div>
          )}
          {visible.length === 0 ? (
            <p className={HINT}>
              No open follow-ups. Record a request or plan your next check-in.
            </p>
          ) : (
            <ul className="divide-y divide-border">
              {visible.map((task) => (
                <li
                  key={task.id}
                  className="flex flex-wrap items-center gap-x-2"
                >
                  <button
                    type="button"
                    className="flex min-h-11 min-w-0 flex-1 basis-44 flex-wrap items-center justify-between gap-2 rounded-lg py-2 text-left text-sm hover:bg-surface-muted"
                    onClick={() => {
                      onTask(task.id);
                    }}
                  >
                    <span className="flex min-w-0 flex-1 basis-36 flex-col gap-0.5 wrap-anywhere">
                      <span className="font-semibold text-accent">
                        {task.title}
                      </span>
                      <span className="text-xs text-muted">
                        {task.client_contact &&
                          (names.get(task.client_contact) ??
                            task.client_contact)}
                      </span>
                    </span>
                    {task.status === "done" ? (
                      <span className={badge("success")}>Done</span>
                    ) : (
                      <DueDate day={task.due_on} today={today} />
                    )}
                  </button>
                  {onWait &&
                    task.status !== "done" &&
                    task.client_contact &&
                    names.has(task.client_contact) && (
                      <button
                        type="button"
                        className={BUTTON_QUIET}
                        aria-label={`Wait for client on ${task.title}`}
                        onClick={() => {
                          onWait(task);
                        }}
                      >
                        Wait for client
                      </button>
                    )}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </Card>
  );
}

export default function ClientInbox({
  project,
  timezone,
  tasks,
  failed,
  today,
  onTask,
}: {
  project: Project;
  timezone: string;
  tasks: Task[] | undefined;
  failed: boolean;
  today: string;
  onTask: (taskId: string) => void;
}) {
  const [editor, setEditor] = useState<Editor | null>(null);
  const [reminder, setReminder] = useState<ReminderEditor>();
  const archived = project.archived_at ?? project.archive_state;
  const [all, setAll] = useState(false);
  const clients = (project.links ?? []).filter(
    (link) => link.kind === "person" || link.kind === "domain",
  );
  const close = () => {
    setEditor(null);
  };
  return (
    <>
      {clients.length > 0 || tasks?.length || failed ? (
        <FollowUps
          tasks={tasks}
          failed={failed}
          clients={clients}
          today={today}
          onTask={onTask}
          onWait={
            archived
              ? undefined
              : (task) => {
                  setReminder({ kind: "add", task });
                }
          }
          onAdd={() => {
            setEditor({ kind: "follow" });
          }}
        />
      ) : null}
      {!archived && (
        <ClientExpectations
          projectId={project.id}
          clients={clients}
          today={today}
          onTask={onTask}
          editor={reminder}
          onEdit={setReminder}
        />
      )}
      <Card
        title="Clients"
        icon="user"
        action={
          <button
            type="button"
            className={clients.length ? BUTTON_SECONDARY : BUTTON_PRIMARY}
            onClick={() => {
              setAll(true);
              setEditor({ kind: "add", project });
            }}
          >
            Add client
          </button>
        }
      >
        {clients.length === 0 ? (
          <p className={HINT}>
            Add a person or company to track requests and schedule follow-ups
            {project.client ? (
              <>
                {" "}
                for <strong className="wrap-anywhere">{project.client}</strong>
              </>
            ) : null}
            .
          </p>
        ) : (
          <ul className="divide-y divide-border">
            {(all ? clients : clients.slice(0, 3)).map((link, index) => {
              const name = link.name ?? link.value;
              return (
                <li
                  key={`${link.kind}-${link.value}-${String(index)}`}
                  className="flex flex-wrap items-center justify-between gap-x-2 py-1 text-sm"
                >
                  <div className="min-w-0 flex-1 basis-40 wrap-anywhere">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-semibold">{name}</span>
                      <span className={badge("neutral")}>
                        {link.kind === "person" ? "Person" : "Company"}
                      </span>
                    </div>
                    {link.name && <p className="text-muted">{link.value}</p>}
                  </div>
                  <div className="flex">
                    <button
                      type="button"
                      className={BUTTON_QUIET}
                      aria-label={`Edit ${name}`}
                      onClick={() => {
                        setEditor({ kind: "edit", project, link });
                      }}
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      className={`${BUTTON_QUIET} text-muted hover:text-danger`}
                      aria-label={`Remove ${name}`}
                      onClick={() => {
                        setEditor({ kind: "remove", project, link });
                      }}
                    >
                      Remove
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
        {clients.length > 3 && (
          <button
            className={BUTTON_QUIET}
            type="button"
            aria-expanded={all}
            onClick={() => {
              setAll(!all);
            }}
          >
            {all ? "Show fewer" : `Show all ${String(clients.length)} clients`}
          </button>
        )}
      </Card>
      {clients.length > 0 && (
        <ClientMessages
          projectId={project.id}
          clients={clients}
          timezone={timezone}
          onFollow={(message) => {
            setEditor({ kind: "follow", message });
          }}
          onTask={onTask}
        />
      )}
      {editor &&
        (editor.kind === "follow" ? (
          <FollowUpForm
            projectId={project.id}
            clients={clients}
            message={editor.message}
            today={today}
            onClose={close}
          />
        ) : (
          <ClientForm
            project={editor.project}
            link={editor.link}
            removing={editor.kind === "remove"}
            onClose={close}
          />
        ))}
    </>
  );
}
