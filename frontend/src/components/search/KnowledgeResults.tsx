import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";

import { knowledgeSearchInfiniteOptions } from "../../api/@tanstack/react-query.gen";
import type { KnowledgeHit } from "../../api/types.gen";
import { projectsQuery } from "../dashboard/queries";
import { Card } from "../common/Card";
import { TaintBadge } from "../common/TaintBadge";
import { BUTTON_QUIET, ERROR_TEXT, HINT } from "../common/ui";

export function useKnowledgeSearch(q: string, enabled: boolean) {
  return useInfiniteQuery({
    ...knowledgeSearchInfiniteOptions({ query: { q, limit: 5 } }),
    initialPageParam: { query: { q } },
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    enabled,
    retry: false,
  });
}

// The knowledge endpoint uses ** as its ts_headline delimiters. Keep the
// rest of the passage literal, including HTML and Markdown supplied by a file.
function Passage({ snippet }: { snippet: string }) {
  return snippet.split(/\*\*(.+?)\*\*/gs).map((part, index) =>
    index % 2 === 1 ? (
      <mark key={index} className="rounded-sm bg-accent-soft text-text">
        {part}
      </mark>
    ) : (
      part
    ),
  );
}

function pageLabel(hit: KnowledgeHit) {
  if (hit.page === null) return null;
  return hit.page_to !== null && hit.page_to > hit.page
    ? `Pages ${String(hit.page)}–${String(hit.page_to)}`
    : `Page ${String(hit.page)}`;
}

interface PassageSearch {
  q: string;
  scope: "all" | "knowledge";
}
export function Passages({
  q,
  scope,
  hits,
  onPick,
}: PassageSearch & { hits: KnowledgeHit[]; onPick?: () => void }) {
  // The dashboard and project picker share this cache. No per-hit requests.
  const projects = useQuery({
    ...projectsQuery(),
    enabled: hits.some((h) => h.project_id !== null),
  });
  const names = new Map(projects.data?.items.map((p) => [p.id, p.name]));
  return (
    <ul aria-label="Knowledge" className="divide-y divide-border">
      {hits.map((hit) => {
        const project =
          hit.project_id === null
            ? "Workspace"
            : (names.get(hit.project_id) ?? "Project");
        const location = [project, ...hit.heading_path, pageLabel(hit)]
          .filter(Boolean)
          .join(" · ");
        return (
          <li key={hit.chunk_id}>
            <Link
              to="/search"
              onClick={onPick}
              search={{
                q,
                scope,
                document: hit.document_id,
                page: hit.page ?? undefined,
              }}
              className="block rounded-lg px-3 py-3 wrap-anywhere hover:bg-surface-muted focus-visible:bg-surface-muted"
            >
              <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span className="font-semibold text-accent">
                  {hit.document_title}
                </span>
                {(hit.tainted || hit.trust === "untrusted") && <TaintBadge />}
              </span>
              <span className="mt-1 block text-xs font-medium text-muted">
                {location}
              </span>
              <span
                className={
                  onPick
                    ? "mt-1 line-clamp-2 text-sm"
                    : "mt-1.5 block text-sm leading-relaxed"
                }
              >
                <Passage snippet={hit.snippet} />
              </span>
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

export function KnowledgeResults({
  q,
  scope,
  results,
}: PassageSearch & { results: ReturnType<typeof useKnowledgeSearch> }) {
  const hits = results.data?.pages.flatMap((page) => page.items) ?? [];
  const empty = hits.length === 0 && !results.isPending && !results.isError;
  if (empty && scope === "all") return null;
  return (
    <Card title="Knowledge" bodyClassName="px-2 py-1">
      {results.isPending && (
        <p role="status" className={`${HINT} p-3`}>
          Searching documents…
        </p>
      )}
      {empty && <p className={`${HINT} p-3`}>No matching passages</p>}
      {hits.length > 0 && <Passages q={q} scope={scope} hits={hits} />}
      {results.isError ? (
        <p
          role="alert"
          className={`${ERROR_TEXT} flex flex-wrap items-center gap-2 px-3 py-1`}
        >
          {results.isFetchNextPageError
            ? "Could not load more passages."
            : "Knowledge search is unavailable."}
          <button
            type="button"
            className={BUTTON_QUIET}
            disabled={results.isFetching}
            onClick={() => {
              if (results.isFetchNextPageError) void results.fetchNextPage();
              else void results.refetch();
            }}
          >
            Try again
          </button>
        </p>
      ) : (
        results.hasNextPage && (
          <button
            type="button"
            className={`${BUTTON_QUIET} my-1 ml-1`}
            disabled={results.isFetching}
            onClick={() => {
              void results.fetchNextPage();
            }}
          >
            {results.isFetchingNextPage ? "Loading…" : "Load more passages"}
          </button>
        )
      )}
    </Card>
  );
}
