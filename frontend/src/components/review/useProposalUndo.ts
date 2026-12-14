import { useQuery, useQueryClient } from "@tanstack/react-query";

import type { ReviewItemOut } from "../../api/types.gen";
import { ApiError, apiWrite, ConflictError, useWrite } from "../../lib/fetch";
import { invalidateTaskViews } from "../../lib/task-cache";
import { UNDO_LIMIT } from "../../lib/undo";
import { invalidateReviewReads } from "./queries";

interface UndoEntry {
  projectId: string | null;
  items: { id: string; version: number }[];
  summary: string;
}

// The stack lives for this signed-in session. Only the server keeps the before-state.
const key = ["proposal-decisions"] as const;

export function useProposalUndo(
  projectId: string | undefined,
  onError: (error: Error) => void,
) {
  const client = useQueryClient();
  const { data } = useQuery<UndoEntry[]>({
    queryKey: key,
    initialData: [],
    enabled: false,
    gcTime: Infinity,
    queryFn: () => [],
  });
  const last = data.findLast(
    (entry) => !projectId || entry.projectId === projectId,
  );
  const drop = (entry: UndoEntry) => {
    client.setQueryData<UndoEntry[]>(key, (stack) =>
      stack?.filter((row) => row !== entry),
    );
  };
  const undo = useWrite<{ entry: UndoEntry; idempotencyKey?: string }, unknown>(
    {
      mutationFn: ({ entry, idempotencyKey }) =>
        apiWrite({
          kind: "create",
          method: "POST",
          path: "/review/undo",
          body: { items: entry.items },
          idempotencyKey,
        }),
      onSuccess: (_, { entry }) => {
        drop(entry);
        void invalidateReviewReads(client);
        void invalidateTaskViews(client);
      },
      onError: (error, { entry }) => {
        if (
          error instanceof ConflictError ||
          (error instanceof ApiError && error.status === 404)
        )
          drop(entry);
        onError(error);
      },
    },
  );
  return {
    summary: last?.summary,
    pending: undo.isPending,
    undo: () => {
      if (last && !undo.isPending) undo.mutate({ entry: last });
    },
    remember: (items: ReviewItemOut[], action: string) => {
      const first = items[0];
      if (first?.kind !== "proposal") return;
      const verb =
        action === "reject"
          ? "rejected"
          : action === "snooze"
            ? "snoozed"
            : "accepted";
      const summary =
        action === "link"
          ? "Source linked to task"
          : items.length === 1
            ? `Proposal ${verb}`
            : `${String(items.length)} proposals ${verb}`;
      const entry: UndoEntry = {
        summary,
        projectId: first.project_id,
        items: items.map(({ id, version }) => ({ id, version })),
      };
      client.setQueryData<UndoEntry[]>(key, (stack) =>
        [...(stack ?? []), entry].slice(-UNDO_LIMIT),
      );
      if (verb === "accepted") void invalidateTaskViews(client);
    },
  };
}
