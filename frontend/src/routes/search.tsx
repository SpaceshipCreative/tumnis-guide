// Search (P0-22 route and search schema; the screen, FR-3.9: APP-02). `q` and `scope` live
// in the URL (replaced, not pushed, as the search changes), so a search can be linked
// and reloaded.
import { createFileRoute } from "@tanstack/react-router";
import { useCallback } from "react";
import * as z from "zod";

import { KnowledgeDocument } from "../components/search/KnowledgeDocument";
import { SearchPage, type SearchScope } from "../components/search/SearchPage";

export const searchSearch = z.object({
  document: z.uuid().optional().catch(undefined),
  page: z.number().int().positive().max(999999).optional().catch(undefined),
  q: z.string().max(200).catch(""),
  scope: z.enum(["all", "tasks", "projects", "knowledge"]).catch("all"),
});

export const Route = createFileRoute("/search")({
  validateSearch: searchSearch,
  component: SearchRoute,
});

function SearchRoute() {
  const { q, scope, document: documentId, page } = Route.useSearch();
  const navigate = Route.useNavigate();
  const onSearch = useCallback(
    (next: { q: string; scope: SearchScope }) => {
      void navigate({ search: next, replace: true });
    },
    [navigate],
  );
  if (documentId)
    return (
      <KnowledgeDocument id={documentId} q={q} scope={scope} page={page} />
    );
  return <SearchPage q={q} scope={scope} onSearch={onSearch} />;
}
