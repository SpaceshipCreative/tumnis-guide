import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { knowledgeListGoogleSourcesQueryKey } from "../../api/@tanstack/react-query.gen";
import type { GoogleSourcesOut } from "../../api/types.gen";
import { apiWrite, useWrite } from "../../lib/fetch";
import { Card } from "../common/Card";
import {
  badge,
  BUTTON_DANGER,
  BUTTON_QUIET,
  ERROR_TEXT,
  HINT,
} from "../common/ui";
import { googleSourceUrl } from "./googleLinks";

export function GoogleLinks({
  data,
  projectId,
}: {
  data: GoogleSourcesOut;
  projectId: string;
}) {
  const client = useQueryClient();
  const [confirm, setConfirm] = useState<string>();
  const remove = useWrite<{ id: string; idempotencyKey?: string }, undefined>({
    mutationFn: ({ id, idempotencyKey }) =>
      apiWrite<undefined>({
        method: "DELETE",
        kind: "create",
        path: `/knowledge/sources/google/picks/${encodeURIComponent(id)}`,
        idempotencyKey,
      }),
    onSuccess: async () => {
      setConfirm(undefined);
      await client.invalidateQueries({
        queryKey: knowledgeListGoogleSourcesQueryKey({
          query: { project_id: projectId },
        }),
      });
    },
  });
  return (
    <Card title="Linked sources" icon="refresh" bodyClassName="">
      <ul className="divide-y divide-border">
        {data.links.map((link) => {
          const url = googleSourceUrl(link.provider_url);
          const account = data.accounts.find(
            (item) => item.connection_id === link.connection_id,
          );
          const pending = link.status === "pending";
          const ready = ["ready", "ok", "synced"].includes(link.status);
          return (
            <li key={link.id} className="flex flex-col gap-2 px-4 py-3">
              <div className="flex items-start justify-between gap-2">
                <p className="font-medium wrap-anywhere">{link.name}</p>
                <span
                  className={badge(
                    ready ? "success" : pending ? "neutral" : "warning",
                  )}
                >
                  {ready ? "Synced" : pending ? "Pending" : "Check sync"}
                </span>
              </div>
              <p className={`${HINT} wrap-anywhere`}>
                {link.folder ? "Folder" : "File"}
                {account && ` · ${account.google_email}`}
              </p>
              {link.status_detail && (
                <p className="text-sm wrap-anywhere">{link.status_detail}</p>
              )}
              {confirm === link.id ? (
                <div className="flex flex-col gap-2 rounded-lg bg-surface-muted p-3">
                  <p className="text-sm">
                    Unlinking moves{" "}
                    {link.folder ? "the folder’s copies" : "this copy"} to
                    Tumnis trash. The originals stay in Google Drive.
                  </p>
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      className={BUTTON_DANGER}
                      disabled={remove.isPending}
                      onClick={() => {
                        remove.mutate({ id: link.id });
                      }}
                    >
                      Confirm unlink
                    </button>
                    <button
                      type="button"
                      className={BUTTON_QUIET}
                      disabled={remove.isPending}
                      onClick={() => {
                        setConfirm(undefined);
                      }}
                    >
                      Cancel
                    </button>
                  </div>
                  {remove.isError && (
                    <p role="alert" className={ERROR_TEXT}>
                      Could not unlink. Refresh and try again.
                    </p>
                  )}
                </div>
              ) : (
                <div className="-mx-2 flex flex-wrap justify-between">
                  {url && (
                    <a
                      className={BUTTON_QUIET}
                      href={url}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      Open in source
                      <span className="sr-only"> for {link.name}</span>
                    </a>
                  )}
                  <button
                    type="button"
                    className={`${BUTTON_QUIET} ml-auto`}
                    disabled={remove.isPending}
                    aria-label={`Unlink ${link.name}`}
                    onClick={() => {
                      remove.reset();
                      setConfirm(link.id);
                    }}
                  >
                    Unlink
                  </button>
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </Card>
  );
}
