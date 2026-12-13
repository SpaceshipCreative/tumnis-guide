// Tasks across projects (P0-22 route, P0-24 screen, FR-3.7): one plain list sorted by due
// date (undated last), then priority, then title, each task with its project. `status`
// narrows it to one status (the dashboard's "+N more" opens `?status=today`, P0-23);
// `project` to one project.
import { queryOptions, useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import * as z from "zod";

import { tasksListTasksQueryKey } from "../api/@tanstack/react-query.gen";
import { tasksListTasks } from "../api/sdk.gen";
import { zTaskOut } from "../api/zod.gen";
import { badge, CARD, FIELD, FIELD_LABEL } from "../components/common/ui";
import { formatDay } from "../components/dashboard/format";
import { projectsQuery } from "../components/dashboard/queries";
import { STATUS_WORDS } from "../components/project/mutations";
import { TASK_PAGE_LIMIT } from "../components/project/queries";
import { sortByDue } from "../components/project/sorting";
import { STATUS_TONE } from "../components/project/TaskRow";
import type { Task } from "../components/project/types";

const STATUSES = [
  "backlog",
  "today",
  "in_progress",
  "waiting_on_human",
  "in_review",
  "done",
] as const;

export const tasksSearch = z.object({
  status: z.enum(STATUSES).optional().catch(undefined),
  project: z.uuid().optional().catch(undefined),
});

// The list reads `items` and follows `next_cursor`; it never needs `total`.
const zListPage = z.object({
  items: z.array(zTaskOut),
  next_cursor: z.string().nullable(),
});

/**
 * Every page of `GET /v1/tasks` for the filter. The key is the generated op's (so LIVE_MAP
 * refreshes it) marked `pages: "all"`: its data is a plain array, never a `TaskPage`.
 */
export function allTasksQuery(filter: z.infer<typeof tasksSearch>) {
  const query = {
    limit: TASK_PAGE_LIMIT,
    ...(filter.status ? { status: filter.status } : {}),
    ...(filter.project ? { project_id: filter.project } : {}),
  };
  return queryOptions({
    queryKey: [
      { ...tasksListTasksQueryKey({ query })[0], pages: "all" },
    ] as const,
    queryFn: async ({ signal }) => {
      const items: Task[] = [];
      let cursor: string | null = null;
      do {
        const { data } = await tasksListTasks({
          query: { ...query, ...(cursor ? { cursor } : {}) },
          signal,
          throwOnError: true,
          responseValidator: async (body) => zListPage.parseAsync(body),
        });
        const page = zListPage.parse(data);
        items.push(...page.items);
        cursor = page.next_cursor;
      } while (cursor);
      return items;
    },
  });
}

export const Route = createFileRoute("/tasks")({
  validateSearch: tasksSearch,
  component: TasksPage,
});

function TasksPage() {
  const search = Route.useSearch();
  const navigate = Route.useNavigate();
  const tasks = useQuery(allTasksQuery(search));
  const projects = useQuery(projectsQuery());
  const names = new Map(
    (projects.data?.items ?? []).map((p) => [p.id, p.name] as const),
  );
  const sorted = [...(tasks.data ?? [])].sort(sortByDue);
  return (
    <section className="flex flex-col gap-5">
      <h1 className="text-2xl font-semibold">Tasks</h1>
      <div className="flex flex-wrap items-end gap-3">
        <label className={`${FIELD_LABEL} min-w-0 flex-[1_1_9rem] lg:max-w-64`}>
          Project
          <select
            className={FIELD}
            value={search.project ?? ""}
            onChange={(event) => {
              void navigate({
                search: {
                  ...search,
                  project: event.currentTarget.value || undefined,
                },
              });
            }}
          >
            <option value="">All projects</option>
            {search.project && !names.has(search.project) && (
              <option value={search.project}>Selected project</option>
            )}
            {Array.from(names, ([id, name]) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <label className={`${FIELD_LABEL} min-w-0 flex-[1_1_9rem] lg:max-w-52`}>
          Status
          <select
            className={FIELD}
            value={search.status ?? ""}
            onChange={(event) => {
              const status = STATUSES.find(
                (value) => value === event.currentTarget.value,
              );
              void navigate({ search: { ...search, status } });
            }}
          >
            <option value="">All statuses</option>
            {STATUSES.map((status) => (
              <option key={status} value={status}>
                {STATUS_WORDS[status]}
              </option>
            ))}
          </select>
        </label>
        {(search.status ?? search.project) && (
          <Link
            to="/tasks"
            className="inline-flex min-h-11 items-center px-2 text-sm font-medium text-accent hover:underline"
          >
            Show all
          </Link>
        )}
      </div>
      {tasks.isPending ? (
        <p role="status" className="text-muted">
          Loading tasks…
        </p>
      ) : tasks.isError ? (
        <p role="alert" className="text-danger">
          The tasks could not be loaded.
        </p>
      ) : sorted.length === 0 ? (
        <p className={`${CARD} p-6 text-sm text-muted`}>
          {search.status || search.project
            ? "No tasks match this selection."
            : "No tasks here."}
        </p>
      ) : (
        <ul aria-label="Tasks" className={`${CARD} divide-y divide-border`}>
          {sorted.map((task) => (
            <li key={task.id} data-task-title={task.title}>
              <Link
                to="/projects/$projectId"
                params={{ projectId: task.project_id }}
                search={{ task: task.id }}
                aria-label={task.title}
                className="group flex min-h-12 flex-col gap-1.5 rounded-lg px-4 py-3 hover:bg-surface-muted lg:flex-row lg:items-center lg:gap-4"
              >
                <span className="min-w-0 flex-1 font-medium wrap-anywhere group-hover:text-accent">
                  {task.title}
                </span>
                <span className="flex flex-wrap items-center gap-2 text-xs text-muted lg:grid lg:w-[55%] lg:grid-cols-[minmax(0,1fr)_8rem_5.5rem] lg:gap-4 lg:text-sm">
                  <span className="wrap-anywhere">
                    {names.get(task.project_id) ?? "Project"}
                  </span>
                  <span
                    className={`${badge(STATUS_TONE[task.status])} justify-self-start`}
                  >
                    {STATUS_WORDS[task.status]}
                  </span>
                  <span className="lg:text-right lg:text-xs">
                    {task.due_on
                      ? `Due ${formatDay(task.due_on)}`
                      : "No due date"}
                  </span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
