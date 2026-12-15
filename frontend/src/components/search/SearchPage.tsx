// The Search page (P0-22's route and search schema, FR-3.9; APP-02): a search box bound to
// `?q=`, the scope (`?scope=`) and independently ranked work and knowledge results,
// best first, a page at a time ("Load more"). A task result opens that task on its project
// page, a project result the project, as in the Mod+K palette (SearchPalette).
import { useInfiniteQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useCallback, useEffect, useId, useRef, useState } from "react";

import { searchSearchInfiniteOptions } from "../../api/@tanstack/react-query.gen";
import type { SearchHit } from "../../api/types.gen";
import { useDebounced } from "../../lib/debounce";
import { KnowledgeResults, useKnowledgeSearch } from "./KnowledgeResults";
import { Card } from "../common/Card";
import { BUTTON_SECONDARY, FIELD, HINT } from "../common/ui";

type WorkScope = "all" | "tasks" | "projects";
export type SearchScope = WorkScope | "knowledge";

const SCOPES: readonly { value: SearchScope; text: string }[] = [
  { value: "all", text: "All" },
  { value: "tasks", text: "Tasks" },
  { value: "projects", text: "Projects" },
  { value: "knowledge", text: "Knowledge" },
];
const PAGE_SIZE = 20;

// A snippet marks each match with <b> and </b> (ts_headline's defaults) and has "…"
// where text was left out (APP-F07). The matches show as <mark>, built as React nodes:
// the snippet is never parsed as HTML.
const MATCH = /<b>(.*?)<\/b>/gs;

function snippetText(snippet: string): string {
  return snippet.replace(MATCH, "$1").replaceAll("…", "").trim();
}

function Snippet({ snippet }: { snippet: string }) {
  const parts = snippet.split(MATCH);
  return (
    <>
      {parts.map((part, i) =>
        i % 2 === 1 ? (
          <mark key={i} className="rounded-sm bg-accent-soft text-text">
            {part}
          </mark>
        ) : (
          part
        ),
      )}
    </>
  );
}

function Hit({ hit }: { hit: SearchHit }) {
  const shown = snippetText(hit.snippet);
  const body = (
    <>
      <span className="flex items-baseline justify-between gap-2">
        <span className="min-w-0 font-medium break-words">{hit.title}</span>
        <span className="shrink-0 text-xs text-muted">
          {hit.entity_type === "task" ? "Task" : "Project"}
        </span>
      </span>
      {shown !== "" && !hit.title.includes(shown) && (
        <span className="block text-sm break-words text-muted">
          <Snippet snippet={hit.snippet} />
        </span>
      )}
    </>
  );
  const className =
    "block min-h-12 rounded-md px-2 py-3 hover:bg-surface-muted focus-visible:bg-surface-muted";
  if (hit.entity_type === "task" && hit.project_id === null) {
    return (
      <Link to="/tasks" className={className}>
        {body}
      </Link>
    );
  }
  if (hit.entity_type === "project" || hit.project_id === null) {
    return (
      <Link
        to="/projects/$projectId"
        params={{ projectId: hit.project_id ?? hit.entity_id }}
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
      className={className}
    >
      {body}
    </Link>
  );
}

function Results({ q, scope }: { q: string; scope: SearchScope }) {
  const withKnowledge = scope === "all" || scope === "knowledge";
  const knowledge = useKnowledgeSearch(q, withKnowledge);
  const hasPassages = !!knowledge.data?.pages[0]?.items.length;
  return (
    <>
      {scope !== "knowledge" && (
        <WorkResults
          q={q}
          scope={scope}
          showEmpty={!withKnowledge || (!knowledge.isPending && !hasPassages)}
        />
      )}
      {withKnowledge && (
        <KnowledgeResults q={q} scope={scope} results={knowledge} />
      )}
    </>
  );
}

function WorkResults({
  q,
  scope,
  showEmpty,
}: {
  q: string;
  scope: WorkScope;
  showEmpty: boolean;
}) {
  const results = useInfiniteQuery({
    ...searchSearchInfiniteOptions({
      query: { q, scope, limit: PAGE_SIZE },
    }),
    // An object page param merges into the request; later pages pass the cursor.
    initialPageParam: {},
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    retry: false,
  });
  if (results.isPending) {
    return <p className={HINT}>Searching…</p>;
  }
  // A failed first page has nothing to show; a failed later page keeps the pages already
  // loaded and offers to try that page again.
  if (results.data === undefined) {
    return (
      <p role="alert" className="text-sm text-danger">
        Task and project search is unavailable.
      </p>
    );
  }
  const hits = results.data.pages.flatMap((page) => page.items);
  if (hits.length === 0 && !showEmpty) return null;
  return (
    <Card title="Results" bodyClassName="px-2 py-1">
      {hits.length === 0 ? (
        <p className={`${HINT} px-2 py-2`}>Nothing found</p>
      ) : (
        <ul
          aria-label="Results"
          className="flex flex-col divide-y divide-border"
        >
          {hits.map((hit) => (
            <li key={`${hit.entity_type}:${hit.entity_id}`}>
              <Hit hit={hit} />
            </li>
          ))}
        </ul>
      )}
      {results.isFetchNextPageError && !results.isFetchingNextPage ? (
        <p
          role="alert"
          className="mx-2 my-2 flex items-center gap-3 text-sm text-danger"
        >
          More results could not be loaded.
          <button
            type="button"
            className={`${BUTTON_SECONDARY} px-3`}
            onClick={() => {
              void results.fetchNextPage();
            }}
          >
            Try again
          </button>
        </p>
      ) : (
        results.hasNextPage && (
          <button
            type="button"
            className={`${BUTTON_SECONDARY} my-2 ml-2 px-3`}
            disabled={results.isFetchingNextPage}
            onClick={() => {
              void results.fetchNextPage();
            }}
          >
            {results.isFetchingNextPage ? "Loading…" : "Load more"}
          </button>
        )
      )}
    </Card>
  );
}

export function SearchPage({
  q,
  scope,
  onSearch,
}: {
  q: string;
  scope: SearchScope;
  /** A new query or scope, for the URL (`q` trimmed, after a pause in typing). */
  onSearch: (next: { q: string; scope: SearchScope }) => void;
}) {
  const boxId = useId();
  // The box's own text belongs to the `q` it was typed against (`for`): when the URL's `q`
  // changes from outside (back, forward, a link), the box shows the new `q` instead. A
  // search the box asks for itself rebinds the text to the `q` it asks for at once, and
  // `from` keeps the `q` the URL still holds until that navigation lands, so the box's own
  // URL write never takes back what is being typed (a trailing space, or keys pressed
  // before the URL changed).
  const [draft, setDraft] = useState({ for: q, from: q, text: q });
  const own = draft.for === q || draft.from === q;
  if (draft.for === q && draft.from !== q) setDraft({ ...draft, from: q }); // it landed
  const text = own ? draft.text : q;
  const setText = (next: string) => {
    setDraft(own ? { ...draft, text: next } : { for: q, from: q, text: next });
  };
  const search = useCallback(
    (next: string, nextScope: SearchScope) => {
      setDraft((d) => ({
        for: next,
        from: q,
        text: d.for === q || d.from === q ? d.text : q,
      }));
      onSearch({ q: next, scope: nextScope });
    },
    [q, onSearch],
  );
  const settled = useDebounced(text.trim());
  // Only a change of the settled text searches, so text left over from before an outside
  // change never puts the old search back in the URL.
  const lastSettled = useRef(settled);
  useEffect(() => {
    if (settled === lastSettled.current) return;
    lastSettled.current = settled;
    if (settled !== q) search(settled, scope);
  }, [settled, q, scope, search]);

  return (
    <section className="flex max-w-3xl flex-col gap-5">
      <h1 className="text-2xl font-semibold">Search</h1>
      <form
        role="search"
        className="flex flex-col gap-3 rounded-xl border border-border bg-surface p-4 shadow-card"
        onSubmit={(event) => {
          event.preventDefault();
          if (text.trim() !== q) search(text.trim(), scope);
        }}
      >
        <label htmlFor={boxId} className="sr-only">
          Search tasks, projects and knowledge
        </label>
        <input
          id={boxId}
          type="search"
          placeholder="Search tasks, projects and knowledge"
          maxLength={200}
          value={text}
          onChange={(event) => {
            setText(event.target.value);
          }}
          className={`${FIELD} w-full`}
        />
        <fieldset className="grid grid-cols-2 items-center gap-x-4 sm:flex sm:flex-wrap">
          <legend className="sr-only">Search in</legend>
          {SCOPES.map((option) => (
            <label
              key={option.value}
              className="flex min-h-11 cursor-pointer items-center gap-2 text-sm font-medium md:min-h-8"
            >
              <input
                className="size-4"
                type="radio"
                name="scope"
                value={option.value}
                checked={scope === option.value}
                onChange={() => {
                  search(text.trim(), option.value);
                }}
              />
              {option.text}
            </label>
          ))}
        </fieldset>
      </form>
      {q === "" ? (
        <p className={HINT}>
          Search tasks, first actions, comments, projects and document passages.
        </p>
      ) : (
        <Results q={q} scope={scope} />
      )}
    </section>
  );
}
