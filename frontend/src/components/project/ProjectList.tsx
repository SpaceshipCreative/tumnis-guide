// The project list (P0-17, FR-2.1): every project in board order with its health, and
// "New project" (name, client, goal and its agent, CreateProjectDialog). Saving opens the
// new project's page. The list is the generated `projectsListProjects`, so a live
// `project` message refreshes it. Below it, the archived projects, with Unarchive (P2-18,
// APP-13).
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";

import { projectsListProjectsOptions } from "../../api/@tanstack/react-query.gen";
import type { ProjectOut } from "../../api/types.gen";
import { BUTTON, ERROR, TITLE } from "../auth/styles";
import { Icon } from "../common/icons";
import { CARD, badge } from "../common/ui";
import { ProjectMark } from "../dashboard/ProjectCard";
import { ArchivedProjects } from "./ArchiveProject";
import { CreateProjectDialog, PROJECT_LIST } from "./CreateProjectDialog";

const LIST = PROJECT_LIST;

export const HEALTH_LABELS: Record<ProjectOut["health"], string> = {
  on_track: "On track",
  at_risk: "At risk",
  blocked: "Blocked",
};

export function ProjectList() {
  const projects = useQuery(projectsListProjectsOptions(LIST));
  const [adding, setAdding] = useState(false);
  const items = projects.data?.items ?? [];
  return (
    <section className="flex flex-col gap-4">
      <div className="flex items-center justify-between gap-2">
        <h1 className={TITLE}>Projects</h1>
        {!adding && (
          <button
            type="button"
            className={BUTTON}
            onClick={() => {
              setAdding(true);
            }}
          >
            <Icon name="plus" className="size-4" /> New project
          </button>
        )}
      </div>
      {adding && (
        <CreateProjectDialog
          onCancel={() => {
            setAdding(false);
          }}
        />
      )}
      {projects.isError && (
        <p role="alert" className={ERROR}>
          Projects could not be loaded.
        </p>
      )}
      {projects.isSuccess && items.length === 0 && !adding && (
        <p className="text-muted">No projects yet.</p>
      )}
      <ul className={`${CARD} divide-y divide-border empty:hidden`}>
        {items.map((project) => (
          <li key={project.id} data-project-id={project.id} className="min-w-0">
            <Link
              to="/projects/$projectId"
              params={{ projectId: project.id }}
              aria-label={project.name}
              className="group flex min-h-16 items-center gap-3 rounded-xl px-4 py-3 hover:bg-surface-muted md:py-4"
            >
              <ProjectMark name={project.name} />
              <span className="flex min-w-0 flex-1 flex-col gap-1 wrap-anywhere">
                <span className="font-semibold tracking-tight group-hover:text-accent">
                  {project.name}
                </span>
                <span className="text-xs text-muted">
                  {project.open_count} open tasks
                </span>
              </span>
              <span
                className={badge(
                  project.health === "blocked"
                    ? "danger"
                    : project.health === "at_risk"
                      ? "warning"
                      : "success",
                )}
              >
                {HEALTH_LABELS[project.health]}
              </span>
              <Icon name="expand" className="size-4 text-muted" />
            </Link>
          </li>
        ))}
      </ul>
      <ArchivedProjects />
    </section>
  );
}
