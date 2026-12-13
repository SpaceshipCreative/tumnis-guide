// Active projects in board order (P0-23, FR-1.1). On a laptop the grid scrolls inside its
// own region as needed, so the page itself never does (UX 1).
import { Link } from "@tanstack/react-router";
import { useId } from "react";

import { Icon } from "../common/icons";
import type { AppDeployStatus } from "../project/DeployStatus";
import { ProjectCard } from "./ProjectCard";
import type { DashboardProject } from "./types";

export function ProjectCardGrid({
  projects,
  timeZone,
  deploy = {},
  unavailable = false,
  pending = false,
  className = "",
}: {
  projects: readonly DashboardProject[];
  timeZone: string;
  /** Linked Coolify applications' deploy status by project id (P2-14). */
  deploy?: Readonly<Record<string, readonly AppDeployStatus[]>>;
  /** The project list failed to load. */
  unavailable?: boolean;
  /** No answer yet (a retry after a failure): claim nothing. */
  pending?: boolean;
  className?: string;
}) {
  const headingId = useId();
  return (
    <section
      aria-labelledby={headingId}
      className={`flex min-h-0 min-w-0 flex-col gap-2 lg:flex-1 ${className}`}
    >
      <div className="flex min-h-11 items-center justify-between">
        <h2
          id={headingId}
          className="flex items-center gap-2 text-lg font-semibold tracking-tight"
        >
          <Icon name="projects" className="size-5 text-accent" /> Projects
        </h2>
        <Link
          to="/projects"
          className="inline-flex min-h-11 items-center gap-1 text-sm font-medium text-accent hover:underline"
        >
          View all <Icon name="arrow" className="size-4" />
        </Link>
      </div>
      {pending ? null : unavailable ? (
        <p className="text-sm text-muted">Projects could not be loaded.</p>
      ) : projects.length === 0 ? (
        <p className="text-sm text-muted">
          No active projects yet.{" "}
          <Link to="/projects" className="font-medium text-accent underline">
            Add one
          </Link>
        </p>
      ) : (
        <ul className="grid min-h-0 grid-cols-1 content-start gap-3 sm:grid-cols-2 lg:-mx-1 lg:grid-cols-1 lg:overflow-y-auto lg:p-1 2xl:grid-cols-[repeat(auto-fit,minmax(min(100%,23rem),1fr))]">
          {projects.map((project) => (
            <li key={project.id}>
              <ProjectCard
                project={project}
                timeZone={timeZone}
                deploy={deploy[project.id]}
              />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
