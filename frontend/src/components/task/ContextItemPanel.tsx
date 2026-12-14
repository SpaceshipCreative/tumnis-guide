// Open linked material only on request. Outside text is displayed literally and
// discarded from the query cache when the reader closes (FR-14.2, SAF-1).
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  integrationsGetContextItemOptions,
  tasksGetTaskContextItemsOptions,
} from "../../api/@tanstack/react-query.gen";
import type { InlineContext } from "../../api/types.gen";
import { TaintBadge } from "../common/TaintBadge";
import { BUTTON_SECONDARY, CARD_BODY, HINT } from "../common/ui";
import { formatInstant } from "../dashboard/format";
import { workspaceQuery } from "../settings/queries";

function Context({ item }: { item: InlineContext }) {
  const workspace = useQuery(workspaceQuery());
  const zone =
    workspace.data?.timezone ??
    Intl.DateTimeFormat().resolvedOptions().timeZone;
  return (
    <section
      aria-label={item.title}
      className={`${CARD_BODY} rounded-lg bg-surface-muted text-sm wrap-anywhere`}
    >
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="font-semibold">{item.title}</h3>
        {item.tainted && <TaintBadge />}
        {item.source_at && (
          <time dateTime={item.source_at} className={HINT}>
            {formatInstant(item.source_at, zone)}
          </time>
        )}
      </div>
      <p className="max-h-72 overflow-auto whitespace-pre-wrap" tabIndex={0}>
        {item.text}
      </p>
    </section>
  );
}

function SourceStatus({ failed }: { failed: boolean }) {
  return failed ? (
    <p role="alert" className="text-sm text-danger">
      This source could not be opened. Close and reopen it to try again.
    </p>
  ) : (
    <p role="status" className={HINT}>
      Loading source…
    </p>
  );
}

export function ContextItemPanel({ id }: { id: string }) {
  const result = useQuery({
    ...integrationsGetContextItemOptions({ path: { context_item_id: id } }),
    gcTime: 0,
  });
  return result.data ? (
    <Context item={result.data} />
  ) : (
    <SourceStatus failed={result.isError} />
  );
}

function TaskSources({ taskId }: { taskId: string }) {
  const result = useQuery({
    ...tasksGetTaskContextItemsOptions({ path: { task_id: taskId } }),
    gcTime: 0,
  });
  if (!result.data) return <SourceStatus failed={result.isError} />;
  if (!result.data.items.length)
    return <p className={HINT}>No linked sources are available.</p>;
  return result.data.items.map((item) => <Context key={item.id} item={item} />);
}

export function TaskSourcePanel({ taskId }: { taskId: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <button
        type="button"
        className={`${BUTTON_SECONDARY} self-start`}
        aria-expanded={open}
        onClick={() => {
          setOpen(!open);
        }}
      >
        {open ? "Hide linked sources" : "View linked sources"}
      </button>
      {open && <TaskSources taskId={taskId} />}
    </div>
  );
}
