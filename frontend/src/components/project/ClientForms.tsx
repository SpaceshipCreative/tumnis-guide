import {
  type ReactNode,
  type SyntheticEvent,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import { useForm } from "react-hook-form";

import type {
  ClientMessage,
  FollowUpIn,
  MeetingActionRef,
} from "../../api/types.gen";
import { zFollowUpIn, zProjectLinkIn, zTaskOut } from "../../api/zod.gen";
import { ApiError, apiWrite, useWrite } from "../../lib/fetch";
import { dialogKeyDown } from "../../lib/focusTrap";
import {
  invalidateMeetingViews,
  invalidateTaskViews,
} from "../../lib/task-cache";
import { Icon } from "../common/icons";
import {
  BUTTON_DANGER,
  BUTTON_PRIMARY,
  BUTTON_SECONDARY,
  DIALOG_BACKDROP,
  DIALOG_PANEL,
  DIALOG_TITLE,
  ERROR_TEXT,
  FIELD,
  FIELD_LABEL,
  HINT,
} from "../common/ui";
import { useUpdateProject } from "./mutations";
import type { Project, Task } from "./types";

export type ClientLink = NonNullable<Project["links"]>[number];

export function InboxForm({
  title,
  action,
  busy,
  error,
  onClose,
  onSubmit,
  children,
  removing = false,
  dismissLabel = "Cancel",
}: {
  title: string;
  action: string;
  busy: boolean;
  error: string | null;
  onClose: () => void;
  onSubmit: (event: SyntheticEvent<HTMLFormElement>) => void;
  children: ReactNode;
  removing?: boolean;
  dismissLabel?: string;
}) {
  const id = useId();
  const form = useRef<HTMLFormElement>(null);
  useEffect(() => {
    const trigger = document.activeElement;
    form.current
      ?.querySelector<HTMLElement>(
        "select:not(:disabled), input:not([type=radio]), textarea, button",
      )
      ?.focus();
    return () => {
      if (trigger instanceof HTMLElement && trigger.isConnected)
        trigger.focus();
    };
  }, []);
  return (
    <div
      className={DIALOG_BACKDROP}
      role="dialog"
      aria-modal="true"
      aria-labelledby={id}
    >
      <form
        ref={form}
        className={DIALOG_PANEL}
        onKeyDown={(event) => {
          dialogKeyDown(event, () => {
            if (!busy) onClose();
          });
        }}
        onSubmit={(event) => {
          event.preventDefault();
          if (!busy) onSubmit(event);
        }}
      >
        <h3 className={DIALOG_TITLE} id={id}>
          {title}
        </h3>
        {children}
        {error && (
          <p role="alert" className={ERROR_TEXT}>
            {error}
          </p>
        )}
        <div className="flex flex-wrap justify-end gap-2">
          <button
            type="button"
            className={BUTTON_SECONDARY}
            disabled={busy}
            onClick={onClose}
          >
            {dismissLabel}
          </button>
          <button
            type="submit"
            className={removing ? BUTTON_DANGER : BUTTON_PRIMARY}
            disabled={busy}
          >
            {action}
          </button>
        </div>
      </form>
    </div>
  );
}

const DOMAIN = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/;

export function ClientForm({
  project,
  link,
  removing,
  onClose,
}: {
  project: Project;
  link: ClientLink | undefined;
  removing: boolean;
  onClose: () => void;
}) {
  const update = useUpdateProject();
  const [error, setError] = useState<string | null>(null);
  const { register, handleSubmit, watch } = useForm({
    defaultValues: {
      kind: link?.kind ?? "person",
      name: link?.name ?? "",
      value: link?.value ?? "",
    },
  });
  const person = watch("kind") === "person";
  const links = project.links ?? [];
  function save(next: ClientLink[]) {
    setError(null);
    update.mutate(
      { project, patch: { links: next } },
      {
        onSuccess: onClose,
        onError: () => {
          setError(
            "Could not save this change. Check the project and try again.",
          );
        },
      },
    );
  }
  if (removing && link) {
    return (
      <InboxForm
        title="Remove client?"
        action="Remove client"
        removing
        busy={update.isPending}
        onClose={onClose}
        error={error}
        onSubmit={() => {
          save(links.filter((entry) => entry !== link));
        }}
      >
        <p className="text-sm wrap-anywhere">
          Stop matching messages from <strong>{link.name ?? link.value}</strong>{" "}
          in this project? Existing tasks will stay.
        </p>
      </InboxForm>
    );
  }
  const submit = handleSubmit(({ name, kind, value: raw }) => {
    const value = raw.trim().toLowerCase();
    const parsed = zProjectLinkIn.safeParse({ name: name.trim(), kind, value });
    if (!parsed.success) {
      setError("Enter a name and a contact address.");
      return;
    }
    const [mailbox, domain, extra] = value.split("@");
    if (
      person
        ? !mailbox || !domain || extra != null || !DOMAIN.test(domain)
        : !DOMAIN.test(value)
    ) {
      setError(
        person
          ? "Enter a full email address."
          : "Use just the domain, like example.com.",
      );
      return;
    }
    if (
      links.some(
        (entry) =>
          entry !== link &&
          entry.kind === kind &&
          entry.value.toLowerCase() === value,
      )
    ) {
      setError("This address or domain is already linked to the project.");
      return;
    }
    save(
      link
        ? links.map((entry) => (entry === link ? parsed.data : entry))
        : [...links, parsed.data],
    );
  });
  return (
    <InboxForm
      title={link ? "Edit client" : "Add client"}
      action="Save client"
      busy={update.isPending}
      error={error}
      onClose={onClose}
      onSubmit={(event) => {
        void submit(event);
      }}
    >
      <fieldset className="flex flex-wrap gap-2">
        <legend className="sr-only">Client type</legend>
        {(["person", "domain"] as const).map((kind) => (
          <label
            key={kind}
            className="flex min-h-11 flex-1 cursor-pointer items-center gap-2 rounded-lg border border-border px-3 text-sm has-checked:border-accent has-checked:bg-accent-soft"
          >
            <input
              type="radio"
              {...register("kind")}
              value={kind}
              className="accent-accent"
            />
            {kind === "person" ? "Person" : "Company"}
          </label>
        ))}
      </fieldset>
      <label className={FIELD_LABEL}>
        Name
        <input
          {...register("name")}
          className={FIELD}
          required
          maxLength={120}
          placeholder={
            person ? "Full name" : (project.client ?? "Company name")
          }
        />
      </label>
      <label className={FIELD_LABEL}>
        {person ? "Email address" : "Email domain"}
        <input
          {...register("value")}
          type={person ? "email" : "text"}
          className={FIELD}
          required
          maxLength={person ? 320 : 253}
          placeholder={person ? "name@example.com" : "example.com"}
          autoCapitalize="none"
          spellCheck={false}
        />
      </label>
      <p className={HINT}>
        {person
          ? "Matches messages from this address."
          : "Matches everyone at this domain. Use a person for shared services like Gmail."}
        {link &&
          " Changing the address leaves previous tasks under the original contact."}
      </p>
    </InboxForm>
  );
}

type FollowUpSource =
  | { message: ClientMessage | undefined; today: string; meeting?: never }
  | {
      meeting: MeetingActionRef & { title: string; projectName: string };
      message?: never;
      today?: never;
    };

export function FollowUpForm({
  projectId,
  message,
  meeting,
  clients,
  today,
  onClose,
  onCreated,
}: FollowUpSource & {
  projectId: string;
  clients: ClientLink[];
  onClose: () => void;
  onCreated?: (taskId: string) => void;
}) {
  const [error, setError] = useState<string | null>(null);
  const clientId = useId();
  const chooseClient = meeting && clients.length > 1;
  const TitleField = meeting ? "textarea" : "input";
  const { register, handleSubmit } = useForm<FollowUpIn>({
    defaultValues: {
      contact: chooseClient
        ? ""
        : (message?.contact ?? clients[0]?.value.toLowerCase() ?? ""),
      title: (meeting?.title ?? message?.subject)?.slice(0, 500) ?? "",
      due_on: today ?? "",
    },
  });
  const create = useWrite<FollowUpIn & { idempotencyKey?: string }, Task>({
    mutationFn: ({ idempotencyKey, ...body }) =>
      apiWrite({
        kind: "create",
        method: "POST",
        path: `/projects/${projectId}/follow-ups`,
        idempotencyKey,
        body,
        schema: zTaskOut,
      }),
    onSuccess: (_task, _vars, _snap, ctx) => invalidateTaskViews(ctx.client),
    onError: (err, _vars, _snap, ctx) => {
      if (
        meeting &&
        err instanceof ApiError &&
        (err.status === 404 || err.problem.code === "meeting_action_tracked")
      ) {
        setError(
          err.status === 404
            ? "The meeting or its client match changed. Review the note again."
            : "This action already has a task. Open it from the note.",
        );
        void invalidateMeetingViews(ctx.client);
        return;
      }
      setError("Could not save the follow-up. Check the client and try again.");
    },
  });
  const submit = handleSubmit((values) => {
    const parsed = zFollowUpIn.safeParse({
      ...values,
      ...(message && { contact: message.contact, message_id: message.id }),
      ...(meeting && {
        meeting: { note_id: meeting.note_id, action_id: meeting.action_id },
      }),
      title: meeting
        ? values.title.trim().replace(/\s+/g, " ")
        : values.title.trim(),
    });
    if (!parsed.success) {
      setError("Enter a next step and follow-up date.");
      return;
    }
    setError(null);
    const { contact, title, due_on, message_id, meeting: source } = parsed.data;
    create.mutate(
      {
        contact,
        title,
        due_on,
        ...(message_id && { message_id }),
        ...(source && { meeting: source }),
      },
      {
        onSuccess: (task) => {
          onCreated?.(task.id);
          onClose();
        },
      },
    );
  });
  return (
    <InboxForm
      title="Add follow-up"
      action="Create task"
      busy={create.isPending}
      error={error}
      onClose={onClose}
      onSubmit={(event) => {
        void submit(event);
      }}
    >
      {meeting && (
        <p className="flex items-center gap-2 text-sm font-medium wrap-anywhere">
          <Icon name="projects" className="size-4 shrink-0 text-accent" />
          <span className="sr-only">Project</span>
          {meeting.projectName}
        </p>
      )}
      <div className={FIELD_LABEL}>
        <label htmlFor={clientId}>Client</label>
        <select
          id={clientId}
          disabled={!!message}
          {...register("contact")}
          className={FIELD}
          required
        >
          {chooseClient && <option value="">Choose a client</option>}
          {message?.contact.startsWith("discord:") ? (
            <option value={message.contact}>
              Discord · {message.from_addr}
            </option>
          ) : (
            clients.map((client, index) => (
              <option key={index} value={client.value.toLowerCase()}>
                {client.name
                  ? `${client.name} · ${client.value}`
                  : client.value}
              </option>
            ))
          )}
        </select>
      </div>
      <label className={FIELD_LABEL}>
        Request or next step
        <TitleField
          {...register("title")}
          className={FIELD}
          maxLength={500}
          required
          placeholder="Send the revised estimate"
        />
      </label>
      <label className={FIELD_LABEL}>
        Follow up by
        <input {...register("due_on")} type="date" className={FIELD} required />
      </label>
      <p className={HINT}>
        {meeting
          ? "The original meeting note will be linked to your task."
          : "This creates a task for you in this project."}{" "}
        Nothing is sent to the client.
      </p>
    </InboxForm>
  );
}
