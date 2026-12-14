import type { QueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { useForm } from "react-hook-form";

import {
  planningGetCommunicationDigestQueryKey,
  tasksListClientExpectationsInfiniteQueryKey,
} from "../../api/@tanstack/react-query.gen";
import type {
  ClientExpectationChange,
  ClientExpectationCreate,
  ClientExpectationOut,
} from "../../api/types.gen";
import {
  zClientExpectationCreate,
  zClientExpectationOut,
} from "../../api/zod.gen";
import { ApiError, apiWrite, useWrite } from "../../lib/fetch";
import { addDays } from "../../lib/time";
import { FIELD, FIELD_LABEL, HINT } from "../common/ui";
import { type ClientLink, InboxForm } from "./ClientForms";
import type { Task } from "./types";

export type ReminderEditor =
  | { kind: "add"; task?: Task }
  | { kind: ClientExpectationChange["action"]; item: ClientExpectationOut };

const labels = {
  add: ["Waiting for client", "Save reminder"],
  check_later: ["Check later", "Save date"],
  receive: ["Received from client?", "Mark received"],
  cancel: ["Cancel this reminder?", "Cancel reminder"],
} as const;

interface Write {
  idempotencyKey?: string;
  body: ClientExpectationCreate | Omit<ClientExpectationChange, "version">;
}

export function ReminderForm({
  projectId,
  today,
  clients,
  editor,
  onClose,
}: {
  projectId: string;
  today: string;
  clients: ClientLink[];
  editor: ReminderEditor;
  onClose: () => void;
}) {
  const [error, setError] = useState<string | null>(null);
  const clientId = useId();
  const [title, action] = labels[editor.kind];
  const task = editor.kind === "add" ? editor.task : undefined;
  const { register, handleSubmit, watch } = useForm<ClientExpectationCreate>({
    defaultValues: {
      contact:
        task?.client_contact ??
        (clients.length === 1 ? clients[0]?.value.toLowerCase() : "") ??
        "",
      requested_on: today,
      check_in_on: "",
    },
  });
  const path = `/projects/${projectId}/client-expectations`;
  const queryKey = tasksListClientExpectationsInfiniteQueryKey({
    path: { project_id: projectId },
  });
  const refresh = (client: QueryClient) =>
    Promise.all([
      client.invalidateQueries({ queryKey }),
      client.invalidateQueries({
        queryKey: planningGetCommunicationDigestQueryKey(),
      }),
    ]);
  const save = useWrite<Write, unknown>({
    mutationFn: (v) =>
      editor.kind === "add"
        ? apiWrite({
            kind: "create",
            method: "POST",
            path,
            body: v.body,
            idempotencyKey: v.idempotencyKey,
            schema: zClientExpectationOut,
          })
        : apiWrite({
            kind: "update",
            method: "PATCH",
            path: `${path}/${editor.item.id}`,
            version: editor.item.version,
            body: v.body,
            idempotencyKey: v.idempotencyKey,
            schema: zClientExpectationOut,
          }),
    onSuccess: async (_item, _vars, _snap, ctx) => {
      await refresh(ctx.client);
      onClose();
    },
    onError: (err, _vars, _snap, ctx) => {
      if (
        err instanceof ApiError &&
        (err.status === 409 || err.status === 404)
      ) {
        void refresh(ctx.client);
        setError(
          "This request or its client changed. Close this form and review the latest details.",
        );
      } else {
        setError(
          "Could not save this reminder. Check the details and try again.",
        );
      }
    },
  });

  const submit = handleSubmit((values) => {
    setError(null);
    if (editor.kind !== "add") {
      save.mutate({
        body: {
          action: editor.kind,
          ...(editor.kind === "check_later" && {
            check_in_on: values.check_in_on,
          }),
        },
      });
      return;
    }
    const link = values.source_url?.trim();
    if (link) {
      if (!URL.canParse(link)) {
        setError("Enter a complete HTTPS link.");
        return;
      }
      const url = new URL(link);
      if (url.protocol !== "https:" || url.username || url.password) {
        setError("Use an HTTPS link without a username or password.");
        return;
      }
    }
    const body = {
      contact: task?.client_contact ?? values.contact,
      expected_response: values.expected_response.trim(),
      requested_on: values.requested_on,
      check_in_on: values.check_in_on,
      ...(task && { task_id: task.id }),
      ...(link && { source_url: link }),
    };
    if (!zClientExpectationCreate.safeParse(body).success) {
      setError("Choose a client, describe what you need and enter both dates.");
      return;
    }
    save.mutate({ body });
  });
  const current =
    editor.kind === "check_later" ? editor.item.check_in_on : null;
  return (
    <InboxForm
      title={title}
      action={action}
      busy={save.isPending}
      error={error}
      removing={editor.kind === "cancel"}
      dismissLabel={editor.kind === "cancel" ? "Keep waiting" : "Cancel"}
      onClose={onClose}
      onSubmit={(event) => {
        void submit(event);
      }}
    >
      {editor.kind === "add" ? (
        <>
          {task && (
            <p className="text-sm wrap-anywhere">
              Linked to <strong>{task.title}</strong>
            </p>
          )}
          <div className={FIELD_LABEL}>
            <label htmlFor={clientId}>Client</label>
            <select
              id={clientId}
              {...register("contact")}
              disabled={!!task}
              className={FIELD}
              required
            >
              {!task && clients.length > 1 && (
                <option value="">Choose a client</option>
              )}
              {clients.map((client) => (
                <option key={client.value} value={client.value.toLowerCase()}>
                  {client.name
                    ? `${client.name} · ${client.value}`
                    : client.value}
                </option>
              ))}
            </select>
          </div>
          <label className={FIELD_LABEL}>
            What are you waiting for?
            <textarea
              className={FIELD}
              {...register("expected_response")}
              required
              maxLength={500}
              placeholder="Approval of the final proof"
            />
          </label>
        </>
      ) : (
        <div className="text-sm wrap-anywhere">
          <p className="font-semibold">{editor.item.expected_response}</p>
          <p className={HINT}>{editor.item.contact}</p>
        </div>
      )}
      {(editor.kind === "add" || editor.kind === "check_later") && (
        <div
          className={
            editor.kind === "add" ? "grid gap-3 sm:grid-cols-2" : undefined
          }
        >
          {editor.kind === "add" && (
            <label className={FIELD_LABEL}>
              Requested on
              <input
                type="date"
                className={FIELD}
                {...register("requested_on")}
                max={today}
                required
              />
            </label>
          )}
          <label className={FIELD_LABEL}>
            Check in on
            <input
              type="date"
              className={FIELD}
              {...register("check_in_on")}
              min={
                current
                  ? current < today
                    ? today
                    : addDays(current, 1)
                  : watch("requested_on")
              }
              required
            />
          </label>
        </div>
      )}
      {editor.kind === "add" && (
        <label className={FIELD_LABEL}>
          Source link (optional)
          <input
            type="url"
            className={FIELD}
            {...register("source_url")}
            maxLength={2048}
            placeholder="https://…"
          />
        </label>
      )}
      <p className={HINT}>
        {editor.kind === "add"
          ? "This reminder stays in your project Inbox. Nothing is sent to the client."
          : editor.kind === "check_later"
            ? "Only the next check-in changes. The original request date stays the same."
            : "This removes the reminder from your Inbox. Any linked task stays unchanged."}
      </p>
    </InboxForm>
  );
}
