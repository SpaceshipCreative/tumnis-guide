// The dashboard (P0-23, FR-1.1, FR-1.2, FR-1.4, FR-1.5, UX 1): "what now?" on one screen.
// Header with today's date in the workspace timezone and the review badge; today's
// calendar strip (P1-10), the Today panel and the activity feed beside the project cards on a laptop (no page
// scroll at 1280 x 800), one column on a phone with quick add in thumb reach. Each part is
// a card (DS-01, ADR-0012). The route loader has filled the cache, so the first render
// has data. From 16:00 local a Close the day button opens the day-close panel (P1-18, J7)
// through the `?panel=close` search param. The focus level chip (P2-15) sits beside it.
// At Guardrail (P4-01, FR-10.6) the body is the one-task view instead: the header stays.
import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import {
  lazy,
  Suspense,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import { focusGetCurrentOptions } from "../../api/@tanstack/react-query.gen";
import { useIsLaptop } from "../../lib/media";
import { BUTTON_SECONDARY } from "../common/ui";
import { useCommunicationDigest } from "../messages/useCommunicationDigest";
import { ActivityFeed } from "./ActivityFeed";
import { CalendarStrip } from "./CalendarStrip";
import { CloseDayPanel } from "./CloseDayPanel";
import { CommunicationSummary } from "./CommunicationSummary";
import { FitOfferList } from "./FitOfferRow";
import { FocusLevel } from "./FocusLevel";
import { formatToday, localDay, localHour } from "./format";
import { GuardrailDashboard } from "./GuardrailDashboard";
import { JustAdded } from "./JustAdded";
import { KillSwitch } from "./KillSwitch";
import { ProjectCardGrid } from "./ProjectCardGrid";
import {
  deployStatusQuery,
  planQuery,
  projectsQuery,
  reviewCountQuery,
  todayQuery,
  workspaceQuery,
} from "./queries";
import { ReviewBadge } from "./ReviewBadge";
import { TodayPanel } from "./TodayPanel";
import type { DashboardProject } from "./types";

const dashboardRoute = getRouteApi("/");

// The task drawer loads only when a task is open (`?task=`), so the dashboard's first
// paint does not carry its code (P0-29's blocking-time budget).
const TaskDrawer = lazy(() =>
  import("../project/drawer/TaskDrawer").then((m) => ({
    default: m.TaskDrawer,
  })),
);

/** The Close the day button shows from this hour, local time (plan default). */
export const CLOSE_DAY_FROM_HOUR = 16;

/** Keep the header, close button and plan key on the same workspace day. */
function useDashboardClock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const refresh = () => {
      setNow(new Date());
    };
    const tick = window.setInterval(refresh, 60_000);
    window.addEventListener("focus", refresh);
    return () => {
      window.clearInterval(tick);
      window.removeEventListener("focus", refresh);
    };
  }, []);
  return now;
}

/** Performance mark once the cards and Today render with data (A0.6, P0-29 reads it). */
export const DASHBOARD_READY_MARK = "tumnis:dashboard-ready";

function deviceTimeZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone;
}

function activeInBoardOrder(
  projects: readonly DashboardProject[],
): DashboardProject[] {
  return projects
    .filter(
      (p) => p.archived_at === null && (p.status ?? "active") === "active",
    )
    .sort((a, b) =>
      a.sort_key < b.sort_key ? -1 : a.sort_key > b.sort_key ? 1 : 0,
    );
}

export function DashboardPage() {
  const { panel, task: taskId, run: runId } = dashboardRoute.useSearch();
  const navigate = dashboardRoute.useNavigate();
  const laptop = useIsLaptop();
  const projects = useQuery(projectsQuery());
  const today = useQuery(todayQuery());
  const reviewCount = useQuery(reviewCountQuery());
  const workspace = useQuery(workspaceQuery());
  const deployStatus = useQuery(deployStatusQuery());
  const focus = useQuery(focusGetCurrentOptions());
  const guardrail = focus.data?.level === "guardrail";
  const digest = useCommunicationDigest(!guardrail);
  const timeZone = workspace.data?.timezone ?? deviceTimeZone();
  // The day's plan is read for the workspace's own day, once its zone is known (P1-11).
  const now = useDashboardClock();
  const closeDay = localDay(now, timeZone);
  const planDay = workspace.data ? closeDay : undefined;
  const plan = useQuery({
    ...planQuery(planDay ?? ""),
    enabled: planDay !== undefined,
  });

  const allProjects = projects.data?.items ?? [];
  const projectNames = Object.fromEntries(
    allProjects.map((p) => [p.id, p.name]),
  );

  const deploy = Object.fromEntries(
    (deployStatus.data ?? []).map((entry) => [entry.project_id, entry.apps]),
  );

  const setPanel = (next: "close" | undefined) => {
    void navigate({ search: (prev) => ({ ...prev, panel: next }) });
  };
  // Another task (or none) leaves the run behind, as on the project page.
  const openTask = (next: string | undefined) => {
    void navigate({
      search: (prev) => ({ ...prev, task: next, run: undefined }),
    });
  };

  const ready = projects.isSuccess && today.isSuccess;
  const marked = useRef(false);
  useLayoutEffect(() => {
    if (!ready || marked.current) return;
    marked.current = true;
    performance.mark(DASHBOARD_READY_MARK);
  }, [ready]);

  return (
    <div className="flex flex-col gap-5 lg:h-[calc(100dvh-3rem-var(--tg-header-h))] lg:min-h-[37rem]">
      <header className="flex shrink-0 flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-2xl font-bold lg:text-[1.75rem]">Dashboard</h1>
          <p className="mt-0.5 text-sm text-muted">
            {formatToday(now, timeZone)}
          </p>
        </div>
        <div className="contents sm:flex sm:min-w-0 sm:flex-wrap sm:items-center sm:gap-2">
          <ReviewBadge count={reviewCount.data?.count ?? 0} />
          <FocusLevel />
          <KillSwitch />
          {localHour(now, timeZone) >= CLOSE_DAY_FROM_HOUR && (
            <button
              type="button"
              className={BUTTON_SECONDARY}
              onClick={() => {
                setPanel("close");
              }}
            >
              Close the day
            </button>
          )}
        </div>
      </header>
      {guardrail ? (
        <GuardrailDashboard key={planDay} planDay={planDay} />
      ) : (
        <div className="flex flex-col gap-5 lg:grid lg:min-h-0 lg:flex-1 lg:grid-cols-[minmax(0,1.28fr)_minmax(0,1fr)]">
          <div className="flex min-h-0 min-w-0 flex-col gap-4">
            {/* On a laptop the column is one screen tall: Just added gives way down to
                its header and a row's worth, scrolling inside itself, and Today keeps
                room for its first plan item with Accept, Swap and Remove (APP-F02). */}
            <JustAdded onOpen={openTask} className="lg:min-h-28" />
            <TodayPanel
              items={today.data?.items ?? []}
              total={today.data?.total ?? 0}
              projectNames={projectNames}
              unavailable={today.isError}
              pending={today.isPending}
              {...(planDay === undefined ? {} : { planDay })}
              className="lg:min-h-64 lg:flex-1"
            />
            {plan.data && (
              <FitOfferList
                issues={plan.data.issues}
                day={plan.data.day}
                className="shrink-0"
              />
            )}
            {planDay !== undefined && <CalendarStrip day={planDay} />}
          </div>
          <div className="flex min-h-0 min-w-0 flex-col gap-4">
            <CommunicationSummary digest={digest} />
            <ProjectCardGrid
              projects={activeInBoardOrder(allProjects)}
              timeZone={timeZone}
              deploy={deploy}
              unavailable={projects.isError}
              pending={projects.isPending}
            />
            <ActivityFeed />
          </div>
        </div>
      )}
      {taskId !== undefined && (
        <Suspense fallback={null}>
          <TaskDrawer
            taskId={taskId}
            runId={runId}
            laptop={laptop}
            onRun={(next) => {
              void navigate({ search: (prev) => ({ ...prev, run: next }) });
            }}
            onClose={() => {
              openTask(undefined);
            }}
          />
        </Suspense>
      )}
      {panel === "close" && (
        <CloseDayPanel
          day={closeDay}
          onClose={() => {
            setPanel(undefined);
          }}
        />
      )}
    </div>
  );
}
