// The name and task count both open the project. Deployment links remain
// independent controls, including when several apps share a card.
import { Link } from "@tanstack/react-router";
import { useId } from "react";

import { Icon } from "../common/icons";
import { CARD } from "../common/ui";
import { type AppDeployStatus, DeployStatus } from "../project/DeployStatus";
import { formatDay, formatInstant } from "./format";
import { HealthBadge } from "./HealthBadge";
import type { DashboardProject } from "./types";

export function ProjectMark({ name }: { name: string }) {
  const initials = name
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((word) => Array.from(word)[0])
    .join("");
  return (
    <span
      aria-hidden="true"
      className="inline-flex size-10 shrink-0 items-center justify-center rounded-xl bg-accent-soft text-sm font-bold uppercase text-accent"
    >
      {initials}
    </span>
  );
}

export function ProjectCard({
  project,
  timeZone,
  deploy,
}: {
  project: DashboardProject;
  timeZone: string;
  deploy?: readonly AppDeployStatus[] | undefined;
}) {
  const nameId = useId();
  const activity = project.last_agent_activity_at;
  const params = { projectId: project.id };
  return (
    <article
      aria-labelledby={nameId}
      data-project-id={project.id}
      className={`${CARD} gap-3 px-4 py-3 transition-colors hover:border-border-strong focus-within:border-accent`}
    >
      <div className="flex items-center gap-2">
        <h3
          id={nameId}
          className="min-w-0 flex-1 text-base font-semibold tracking-tight"
        >
          <Link
            to="/projects/$projectId"
            params={params}
            aria-label={project.name}
            className="flex min-h-11 items-center gap-3 rounded-lg wrap-anywhere hover:text-accent"
          >
            <ProjectMark name={project.name} />
            <span>{project.name}</span>
          </Link>
        </h3>
        <Link
          to="/projects/$projectId"
          params={params}
          aria-label={`${String(project.open_count)} open tasks`}
          aria-describedby={nameId}
          className="inline-flex min-h-11 shrink-0 items-center gap-1 rounded-lg text-sm font-medium text-muted hover:text-accent"
        >
          <span>
            <span data-testid="open-count">{project.open_count}</span> open
          </span>
          <Icon name="expand" className="size-4" />
        </Link>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
        <HealthBadge health={project.health} />
        <span className="inline-flex items-center gap-1.5">
          <Icon name="flag" className="size-4" />
          {project.next_milestone === null
            ? "No milestone"
            : `Next milestone ${formatDay(project.next_milestone)}`}
        </span>
      </div>
      <p className="flex items-center gap-1.5 border-t border-border pt-2.5 text-xs text-muted">
        <Icon name="activity" className="size-4" />
        {activity
          ? `Agent active ${formatInstant(activity, timeZone)}`
          : "No agent activity yet"}
      </p>
      <DeployStatus apps={deploy ?? []} timeZone={timeZone} />
    </article>
  );
}
