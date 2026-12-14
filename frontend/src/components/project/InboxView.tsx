// The project Inbox shares proposal decisions, keyboard navigation and undo
// with Review. The project's own cursor keeps unrelated work out of this view.
import { useInfiniteQuery } from "@tanstack/react-query";

import { tasksListInboxInfiniteOptions } from "../../api/@tanstack/react-query.gen";
import { Card } from "../common/Card";
import { ReviewList } from "../review/ReviewQueue";

export const inboxQuery = (projectId: string) =>
  tasksListInboxInfiniteOptions({
    path: { project_id: projectId },
    query: { limit: 50 },
  });

export function InboxView({ projectId }: { projectId: string }) {
  const options = inboxQuery(projectId);
  const queue = useInfiniteQuery({
    ...options,
    initialPageParam: { path: { project_id: projectId } },
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
  if (queue.isPending) return <p className="text-muted">Loading the inbox…</p>;
  return (
    <ReviewList
      key={projectId}
      queue={queue}
      queryKey={options.queryKey}
      projectId={projectId}
      empty={
        <Card title="No proposals yet" bodyClassName="px-4 py-3">
          <p className="text-sm text-muted">
            Tasks the agent suggests from this project's email, chat and notes
            wait here.
          </p>
        </Card>
      }
    />
  );
}
