import { useInfiniteQuery } from "@tanstack/react-query";
import { useId, useState } from "react";

import { projectsListProjectsInfiniteOptions } from "../../api/@tanstack/react-query.gen";
import {
  BUTTON_PRIMARY,
  BUTTON_SECONDARY,
  FIELD,
  FIELD_LABEL,
} from "../common/ui";

export function ProjectAnswer({
  busy,
  onPick,
  onCancel,
}: {
  busy: boolean;
  onPick: (id: string) => void;
  onCancel: () => void;
}) {
  const id = useId();
  const [selected, setSelected] = useState("");
  const projects = useInfiniteQuery({
    ...projectsListProjectsInfiniteOptions({ query: { limit: 200 } }),
    initialPageParam: {},
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
  const choices =
    projects.data?.pages
      .flatMap((page) => page.items)
      .filter((p) => p.status === "active" && p.archived_at === null) ?? [];
  const empty = !choices.length && !projects.hasNextPage;
  return (
    <form
      className="flex flex-wrap items-end gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        if (selected && !busy) onPick(selected);
      }}
    >
      <label htmlFor={id} className={`${FIELD_LABEL} w-full min-w-0 sm:w-64`}>
        Project
        <select
          id={id}
          autoFocus
          className={`${FIELD} max-w-full`}
          value={selected}
          onChange={(event) => {
            setSelected(event.target.value);
          }}
          onKeyDown={(event) => {
            if (event.key === "Escape") onCancel();
          }}
        >
          <option value="" disabled>
            {projects.isPending ? "Loading projects…" : "Select a project"}
          </option>
          {choices.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
      </label>
      {projects.isError ? (
        <button
          type="button"
          className={BUTTON_SECONDARY}
          onClick={() => {
            void projects.refetch();
          }}
        >
          Retry loading projects
        </button>
      ) : projects.hasNextPage ? (
        <button
          type="button"
          className={BUTTON_SECONDARY}
          disabled={projects.isFetchingNextPage}
          onClick={() => {
            void projects.fetchNextPage();
          }}
        >
          Load more projects
        </button>
      ) : (
        empty &&
        !projects.isPending && (
          <span role="status" className="w-full text-sm text-muted">
            Create or resume a project to file this item.
          </span>
        )
      )}
      <button
        type="submit"
        className={BUTTON_PRIMARY}
        disabled={busy || !selected}
      >
        Save
      </button>
      <button type="button" className={BUTTON_SECONDARY} onClick={onCancel}>
        Cancel
      </button>
    </form>
  );
}
