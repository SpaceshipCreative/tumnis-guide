// Mod+K searches work and knowledge in parallel. Each group can finish independently.
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";

import { searchSearchOptions } from "../../api/@tanstack/react-query.gen";
import type { SearchHit } from "../../api/types.gen";
import { useDebounced } from "../../lib/debounce";
import { dialogKeyDown } from "../../lib/focusTrap";
import { Passages, useKnowledgeSearch } from "../search/KnowledgeResults";

import { Icon } from "./icons";
import { BUTTON_QUIET, FIELD } from "./ui";

const LIMIT = 10;

function Result({ hit, onPick }: { hit: SearchHit; onPick: () => void }) {
  const kind = hit.entity_type === "task" ? "Task" : "Project";
  const body = (
    <>
      <span className="block truncate font-medium">{hit.title}</span>
      <span className="text-xs text-muted">{kind}</span>
    </>
  );
  const className =
    "block rounded-md px-3 py-2 hover:bg-surface-muted focus-visible:bg-surface-muted";
  if (hit.entity_type === "project" || hit.project_id === null) {
    return (
      <Link
        to="/projects/$projectId"
        params={{ projectId: hit.project_id ?? hit.entity_id }}
        onClick={onPick}
        className={className}
      >
        {body}
      </Link>
    );
  }
  return (
    <Link
      to="/projects/$projectId"
      params={{ projectId: hit.project_id }}
      search={{ task: hit.entity_id }}
      onClick={onPick}
      className={className}
    >
      {body}
    </Link>
  );
}

export function SearchPalette({ onClose }: { onClose: () => void }) {
  const [text, setText] = useState("");
  const boxRef = useRef<HTMLInputElement>(null);
  const q = useDebounced(text.trim());
  const knowledge = useKnowledgeSearch(q, q !== "");
  const results = useQuery({
    ...searchSearchOptions({ query: { q, limit: LIMIT } }),
    enabled: q !== "",
    retry: false,
  });

  useEffect(() => {
    const opener =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    boxRef.current?.focus();
    return () => {
      opener?.focus();
    };
  }, []);

  const hits = q === "" ? [] : (results.data?.items ?? []);
  const passages = knowledge.data?.pages[0]?.items.slice(0, 3) ?? [];
  // Leave room while documents load so a late result never removes a focused link.
  const workLimit = knowledge.isPending || passages.length > 0 ? 4 : LIMIT;
  const empty = hits.length === 0 && passages.length === 0;
  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/40 p-4 sm:pt-[12dvh]"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Search"
        className="max-h-[80dvh] w-full max-w-lg overflow-y-auto rounded-2xl border border-border bg-surface p-4 shadow-xl"
        onKeyDown={(event) => {
          dialogKeyDown(event, onClose);
        }}
      >
        <div className="flex items-stretch gap-2">
          <input
            ref={boxRef}
            type="search"
            aria-label="Search"
            placeholder="Search tasks, projects and knowledge"
            maxLength={200}
            value={text}
            onChange={(event) => {
              setText(event.target.value);
            }}
            className={FIELD}
          />
          {/* Keep Tab in the empty field. Escape dismisses the palette from
              anywhere, and Cancel stays visible for pointer and touch input. */}
          <button
            type="button"
            aria-keyshortcuts="Escape"
            tabIndex={text.trim() === "" ? -1 : 0}
            onClick={onClose}
            className={BUTTON_QUIET}
          >
            Cancel
          </button>
        </div>
        {q !== "" && q === text.trim() && (
          <div className="mt-2 max-h-[50vh] overflow-auto">
            {results.isError && (
              <p role="alert" className="px-3 py-2 text-sm text-danger">
                Task and project search is unavailable.
              </p>
            )}
            {hits.length > 0 && (
              <ul aria-label="Results" className="flex flex-col">
                {hits.slice(0, workLimit).map((hit) => (
                  <li key={`${hit.entity_type}:${hit.entity_id}`}>
                    <Result hit={hit} onPick={onClose} />
                  </li>
                ))}
              </ul>
            )}
            {passages.length > 0 && (
              <>
                <h2 className="mt-2 border-t border-border px-3 pt-3 text-sm font-semibold">
                  Knowledge
                </h2>
                <Passages q={q} scope="all" hits={passages} onPick={onClose} />
              </>
            )}
            {knowledge.isError && (
              <p role="alert" className="px-3 py-2 text-sm text-danger">
                Knowledge search is unavailable.
              </p>
            )}
            {empty && !results.isError && !knowledge.isError && (
              <p role="status" className="px-3 py-2 text-sm text-muted">
                {results.isPending || knowledge.isPending
                  ? "Searching…"
                  : "Nothing found"}
              </p>
            )}
            <Link
              to="/search"
              search={{ q, scope: "all" }}
              onClick={onClose}
              className="mt-2 flex min-h-11 items-center justify-between rounded-lg bg-accent-soft px-3 text-sm font-semibold text-accent hover:underline"
            >
              View all results <Icon name="arrow" />
            </Link>
          </div>
        )}
      </div>
    </div>
  );
}
