import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";

import { knowledgeGetDocumentOptions } from "../../api/@tanstack/react-query.gen";
import type { DocumentDto } from "../../api/types.gen";
import { Icon } from "../common/icons";
import { TaintBadge } from "../common/TaintBadge";
import { BUTTON_QUIET, BUTTON_SECONDARY, CARD, HINT } from "../common/ui";
import { projectsQuery } from "../dashboard/queries";
import { googleSourceUrl } from "../knowledge/googleLinks";
import type { SearchScope } from "./SearchPage";

function DocumentContent({ doc }: { doc: DocumentDto }) {
  const projects = useQuery({
    ...projectsQuery(),
    enabled: doc.project_id !== null,
  });
  const project = projects.data?.items.find((p) => p.id === doc.project_id);
  const drive = doc.source === "google_drive";
  const source = drive && googleSourceUrl(doc.provider_url);
  return (
    <article className={CARD}>
      <header className="flex flex-col gap-3 p-4 sm:p-6">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted">
          {doc.project_id ? (
            <Link
              className="inline-flex min-h-11 items-center font-medium wrap-anywhere text-accent hover:underline"
              to="/projects/$projectId"
              params={{ projectId: doc.project_id }}
            >
              {project?.name ?? "Open project"}
            </Link>
          ) : (
            <span>Workspace</span>
          )}
          {drive && <span>Google Drive · Read-only</span>}
          {(doc.tainted || doc.trust === "untrusted") && <TaintBadge />}
        </div>
        <h1 className="text-2xl font-semibold wrap-anywhere">{doc.title}</h1>
        {source && (
          <a
            className={`${BUTTON_SECONDARY} self-start`}
            href={source}
            target="_blank"
            rel="noopener noreferrer"
          >
            Open in source <Icon name="arrow" className="size-4 -rotate-45" />
          </a>
        )}
      </header>
      {/* The source text can include external Markdown and HTML. Keep it inert. */}
      <div className="border-t border-border p-4 leading-relaxed wrap-anywhere whitespace-pre-wrap sm:p-6">
        {doc.status === "ready" && doc.body_md ? (
          doc.body_md
        ) : (
          <p className={HINT}>
            No text preview is available for this document.
          </p>
        )}
      </div>
    </article>
  );
}

export function KnowledgeDocument({
  id,
  q,
  scope,
}: {
  id: string;
  q: string;
  scope: SearchScope;
}) {
  const result = useQuery({
    ...knowledgeGetDocumentOptions({ path: { document_id: id } }),
    gcTime: 0,
    staleTime: 0,
    retry: false,
  });
  return (
    <section className="flex max-w-3xl flex-col gap-3">
      <Link
        to="/search"
        search={{ q, scope }}
        replace
        className={`${BUTTON_QUIET} gap-2 self-start`}
      >
        <Icon name="arrow" className="size-4 rotate-180" /> Back to search
      </Link>
      {result.isPending ? (
        <p role="status" className={HINT}>
          Opening document…
        </p>
      ) : result.isError ? (
        <div role="alert" className={`${CARD} items-start gap-3 p-4`}>
          {result.error.status === 404 ? (
            <p>This document is no longer available.</p>
          ) : (
            <>
              <p>Could not load this document.</p>
              <button
                type="button"
                className={BUTTON_SECONDARY}
                disabled={result.isFetching}
                onClick={() => {
                  void result.refetch();
                }}
              >
                Try again
              </button>
            </>
          )}
        </div>
      ) : (
        <DocumentContent doc={result.data} />
      )}
    </section>
  );
}
