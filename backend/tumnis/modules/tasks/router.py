"""tasks FastAPI router: `/v1/tasks…`, `/v1/projects/{id}/columns`, `/v1/projects/{id}/board`
and `/v1/review/…`; thin calls into api.py (P0-18, FR-3.1, FR-3.2, FR-3.4, R-03, R-20).

Tasks, board and columns take a session or a key (`tasks:read` to read, `tasks:write` to
write; agents write tasks, A10). A project-limited key reaches only its projects: routes on
a task resolve the task's project (`lookup:tasks`), the others name it in the path, query
or body (R-28). Writes are idempotent; versioned ones answer 409 `stale_version` with the
current task, a refused transition 409 `transition_not_allowed`. The review queue, its
decisions, the badge and the kind registry are for the signed-in app only (P1-13).
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints

from tumnis.core import agent_surface as surface
from tumnis.core.clock import Clock
from tumnis.core.errors import ProblemError
from tumnis.core.idempotency import SessionDep
from tumnis.core.pagination import Page, PageParams, page_params
from tumnis.core.principal import principal_of
from tumnis.core.routing import RoutePolicy, route_policy, v1_router
from tumnis.core.versioning import Version
from tumnis.modules.tasks import api
from tumnis.modules.tasks import mcp as tools

router = v1_router("tasks", tags=["tasks"])

READ = frozenset({"tasks:read"})
WRITE_SCOPE = frozenset({"tasks:write"})
LIST = RoutePolicy(
    auth="session_or_key", scopes=READ, paginated=True, project_param="query:project_id"
)
READ_TASK = RoutePolicy(auth="session_or_key", scopes=READ, project_param="lookup:tasks")
WRITE_TASK = RoutePolicy(
    auth="session_or_key", scopes=WRITE_SCOPE, idempotent=True, project_param="lookup:tasks"
)
LINK_CONTEXT_ITEM = RoutePolicy(
    auth="session_or_key",
    scopes=frozenset({"tasks:write", "context:read"}),
    idempotent=True,
    project_param="lookup:tasks",
)
CREATE = RoutePolicy(
    auth="session_or_key", scopes=WRITE_SCOPE, idempotent=True, project_param="body:project_id"
)
READ_PROJECT = RoutePolicy(auth="session_or_key", scopes=READ, project_param="path:project_id")
WRITE_PROJECT = RoutePolicy(
    auth="session_or_key", scopes=WRITE_SCOPE, idempotent=True, project_param="path:project_id"
)
SESSION_READ = RoutePolicy(auth="session")
SESSION_LIST = RoutePolicy(auth="session", paginated=True)
SESSION_WRITE = RoutePolicy(auth="session", idempotent=True)
# Review decisions are for people (UX 2): a key or token gets 403 `session_required`.
DECIDE = RoutePolicy(auth="session", idempotent=True)
LIST_PULL_REQUESTS = RoutePolicy(
    auth="session_or_key",
    scopes=READ,
    project_param="lookup:tasks",
    unpaginated_reason="a task links a handful of pull requests",
)
LIST_OF_TASK = RoutePolicy(
    auth="session_or_key", scopes=READ, paginated=True, project_param="lookup:tasks"
)
# Undo is for people (R-09): a key or token gets 403 `session_required`.
UNDO = RoutePolicy(auth="session", idempotent=True)


class MoveIn(BaseModel):
    """One board drag (R-20): the target column, the rank between the new neighbours'
    ranks (core/rank.py) and the version read."""

    column_id: UUID
    board_rank: api.BoardRank
    version: Version


class TrashIn(BaseModel):
    version: Version


class UndoIn(BaseModel):
    """The change a write answered (`change_id`) and the version it left (R-09)."""

    change_id: UUID
    version: Version


class CommentIn(BaseModel):
    body_md: Annotated[str, StringConstraints(min_length=1, max_length=20_000)]


class ContextItemIn(BaseModel):
    context_item_id: UUID


class PullRequestIn(BaseModel):
    url: Annotated[str, StringConstraints(min_length=1, max_length=2048, strip_whitespace=True)]


class ColumnsIn(BaseModel):
    columns: Annotated[list[api.ColumnIn], Field(min_length=1, max_length=30)]


class DecideIn(BaseModel):
    """R-04: the action, its payload when the action takes one, the snooze end for a
    snooze, and the version read."""

    action: api.ReviewAction
    payload: dict[str, Any] | None = None
    snooze_until: AwareDatetime | None = None
    version: Version


class ReviewCountOut(BaseModel):
    count: int


class ReviewKindOut(BaseModel):
    kind: str
    owner_module: str
    actions: list[str]
    impact_scope: str
    payload_schema: dict[str, object]


class ReviewKindsOut(BaseModel):
    items: list[ReviewKindOut]


async def _written(
    request: Request, session: SessionDep, op: surface.SurfaceOp, raw: dict[str, Any]
) -> api.TaskWithLayoutOut:
    written = await surface.rest_twin(request, session, op, raw)
    assert isinstance(written, api.TaskWithLayoutOut)  # noqa: S101  # the op's output model
    return written


def _clock(request: Request) -> Clock:
    clock: Clock = request.app.state.clock
    return clock


# --- Tasks -----------------------------------------------------------------------------------


@router.get("/tasks")
@route_policy(LIST)
async def list_tasks(  # the list_tasks tool's input as query parameters
    request: Request,
    session: SessionDep,
    *,
    page: Annotated[PageParams, Depends(page_params)],
    project_id: Annotated[UUID | None, Query()] = None,
    status: Annotated[api.Status | None, Query()] = None,
    label: Annotated[api.Label | None, Query()] = None,
    parent_id: Annotated[UUID | None, Query()] = None,
    order: Annotated[api.TaskOrder, Query()] = "created",
    schema_version: Annotated[int | None, Query()] = None,
) -> api.TaskPage:
    """Tasks, optionally of one project, status, label or parent, and how many match
    (`total`). `order=created` (default) is creation order; `order=today` is the Today
    order (priority, then due date, then created time; P0-23). The `list_tasks` tool's
    twin (P2-01)."""
    raw = {
        "cursor": page.cursor,
        "limit": page.limit,
        "project_id": project_id,
        "status": status,
        "label": label,
        "parent_id": parent_id,
        "order": order,
        "schema_version": schema_version,
    }
    found = await surface.rest_twin(request, session, tools.LIST_TASKS, raw)
    assert isinstance(found, api.TaskPage)  # noqa: S101  # the op's output model
    return found


@router.post("/tasks", status_code=201)
@route_policy(CREATE)
async def create_task(
    body: tools.TaskCreate, request: Request, session: SessionDep
) -> api.TaskWithLayoutOut | api.ProposalOut:
    """A task or subtask; the `create_task` tool's twin (P2-01)."""
    result = await surface.rest_twin(request, session, tools.CREATE_TASK, body.model_dump())
    assert isinstance(result, (api.TaskWithLayoutOut, api.ProposalOut))  # noqa: S101
    return result


@router.get("/tasks/{task_id}")
@route_policy(READ_TASK)
async def get_task(task_id: UUID, session: SessionDep) -> api.TaskOut:
    return await api.get_task(session, task_id, include_system=False)


async def _direct_task_write(request: Request, session: SessionDep) -> None:
    principal = principal_of(request)
    if principal.kind == "task_token":
        caller = await surface.resolve_caller(principal, session=session)
        if caller.run_id is None:
            raise ProblemError(403, "token_revoked", "This run no longer has a valid token")
        await api.require_task_write(session, caller.run_id)


@router.patch("/tasks/{task_id}", dependencies=[Depends(_direct_task_write)])
@route_policy(WRITE_TASK)
async def update_task(
    task_id: UUID, body: api.TaskPatch, request: Request, session: SessionDep
) -> api.TaskOut:
    principal = principal_of(request)
    tainted = False
    if principal.kind != "session":
        caller = await surface.resolve_caller(principal)
        tainted = surface.caller_tainted(caller)
    return await api.update_task(
        session,
        principal.actor,
        task_id,
        body,
        body.version,
        now=_clock(request).now(),
        tainted=tainted,
    )


@router.post("/tasks/{task_id}/status")
@route_policy(WRITE_TASK)
async def change_status(
    task_id: UUID, body: tools.StatusBody, request: Request, session: SessionDep
) -> api.TaskWithLayoutOut:
    """Moves the task through the state machine (FR-3.2); the `update_task_status` tool's
    twin (P2-01)."""
    raw = {**body.model_dump(), "task_id": task_id}
    return await _written(request, session, tools.UPDATE_TASK_STATUS, raw)


@router.post("/tasks/{task_id}/estimate")
@route_policy(WRITE_TASK)
async def update_estimate(
    task_id: UUID, body: tools.EstimateBody, request: Request, session: SessionDep
) -> api.TaskWithLayoutOut:
    """Re-estimates a Human or Hybrid task with a reason (422 `estimate_not_applicable`
    otherwise); the `update_estimate` tool's twin (P2-01)."""
    raw = {**body.model_dump(), "task_id": task_id}
    return await _written(request, session, tools.UPDATE_ESTIMATE, raw)


@router.post("/tasks/{task_id}/move")
@route_policy(SESSION_WRITE)
async def move_task(
    task_id: UUID, body: MoveIn, request: Request, session: SessionDep
) -> api.TaskOut:
    """One board drag: column, rank and version in one request (R-20)."""
    return await api.move_task(
        session,
        principal_of(request).actor,
        task_id,
        body.column_id,
        body.board_rank,
        body.version,
        now=_clock(request).now(),
    )


@router.delete("/tasks/{task_id}")
@route_policy(SESSION_WRITE)
async def trash_task(
    task_id: UUID, body: TrashIn, request: Request, session: SessionDep
) -> api.TaskOut:
    """Moves the task to the trash (UX 9); `POST /undo` with the answered `change_id`
    brings it back."""
    return await api.trash_task(
        session, principal_of(request).actor, task_id, body.version, now=_clock(request).now()
    )


@router.post("/tasks/{task_id}/undo")
@route_policy(UNDO)
async def undo_task(
    task_id: UUID, body: UndoIn, request: Request, session: SessionDep
) -> api.TaskOut:
    """Puts back what one change did (R-09, UX 9): 409 `already_undone`, or
    `stale_version` when the task changed since."""
    return await api.undo_task(
        session,
        principal_of(request).actor,
        task_id,
        body.change_id,
        body.version,
        now=_clock(request).now(),
    )


@router.get("/tasks/{task_id}/unattended")
@route_policy(SESSION_READ)
async def get_unattended(task_id: UUID, session: SessionDep) -> api.UnattendedOut:
    """Whether the task is queued for the unattended window (P4-04)."""
    return await api.get_unattended(session, task_id)


@router.put("/tasks/{task_id}/unattended")
@route_policy(DECIDE)
async def put_unattended(
    task_id: UUID, body: api.UnattendedIn, request: Request, session: SessionDep
) -> api.UnattendedOut:
    """Queue the task for the unattended window or take it off (P4-04, FR-4.5): the
    person's choice, so a key or token gets 403 `session_required`; 422 `not_ai` for a
    task that is not labelled AI, 422 `task_done` for a done task."""
    return await api.queue_unattended(
        session,
        principal_of(request).actor,
        task_id,
        queued=body.queued,
        now=_clock(request).now(),
    )


@router.get("/tasks/{task_id}/comments")
@route_policy(LIST_OF_TASK)
async def list_comments(
    task_id: UUID,
    session: SessionDep,
    page: Annotated[PageParams, Depends(page_params)],
) -> Page[api.CommentOut]:
    """The task's comments, oldest first."""
    return await api.list_comments(
        session, task_id, cursor=page.cursor, limit=page.limit, include_system=False
    )


@router.get("/tasks/{task_id}/history")
@route_policy(LIST_OF_TASK)
async def list_task_history(
    task_id: UUID,
    request: Request,
    session: SessionDep,
    page: Annotated[PageParams, Depends(page_params)],
) -> Page[api.TaskChangeOut]:
    """The task's writes, newest first: the fields each changed, by whom, and whether that
    was the caller (A1.1's drawer History)."""
    return await api.task_history(
        session, principal_of(request).actor, task_id, cursor=page.cursor, limit=page.limit
    )


@router.get("/just-added")
@route_policy(SESSION_READ)
async def list_just_added(request: Request, session: SessionDep) -> api.JustAddedOut:
    """The dashboard's Just added list (A1.1, decision 83): the signed-in person's tasks
    added today and still in Backlog, newest first, at most three."""
    return await api.just_added(session, principal_of(request).actor)


@router.post(
    "/tasks/{task_id}/comments", status_code=201, dependencies=[Depends(_direct_task_write)]
)
@route_policy(WRITE_TASK)
async def add_comment(
    task_id: UUID, body: CommentIn, request: Request, session: SessionDep
) -> api.CommentOut:
    return await api.add_comment(
        session, principal_of(request).actor, task_id, body.body_md, now=_clock(request).now()
    )


@router.post(
    "/tasks/{task_id}/context-items", status_code=201, dependencies=[Depends(_direct_task_write)]
)
@route_policy(LINK_CONTEXT_ITEM)
async def link_context_item(
    task_id: UUID, body: ContextItemIn, request: Request, session: SessionDep
) -> api.TaskContextItemOut:
    """Links outside content by ContextItem id (FR-14.2); linking again keeps one link."""
    principal = principal_of(request)
    return await api.link_context_item(
        session,
        principal.actor,
        task_id,
        body.context_item_id,
        now=_clock(request).now(),
        project_ids=principal.project_ids,
    )


@router.get("/tasks/{task_id}/pull-requests")
@route_policy(LIST_PULL_REQUESTS)
async def list_pull_requests(
    task_id: UUID, request: Request, session: SessionDep
) -> list[api.PullRequestOut]:
    """The task's pull requests with their stored status. Opening the task asks for a fresh
    read: the worker's answer arrives over `/ws` as a change of the task (FR-12.1)."""
    return await api.pull_requests(session, task_id, now=_clock(request).now())


@router.post(
    "/tasks/{task_id}/pull-requests", status_code=201, dependencies=[Depends(_direct_task_write)]
)
@route_policy(WRITE_TASK)
async def link_pull_request(
    task_id: UUID, body: PullRequestIn, request: Request, session: SessionDep
) -> api.PullRequestOut:
    """Links a github.com pull request (422 `not_a_pull_request`, 422 `repo_not_allowed`
    outside Settings > GitHub's allow-list); linking again keeps one link (FR-12.1)."""
    return await api.link_pull_request(
        session, principal_of(request).actor, task_id, body.url, now=_clock(request).now()
    )


# --- Recurrence (P0-19, FR-3.5) --------------------------------------------------------------


@router.get("/tasks/{task_id}/recurrence")
@route_policy(READ_TASK)
async def get_recurrence(task_id: UUID, session: SessionDep) -> api.TaskRecurrenceOut:
    """The task's recurrence rule; 404 when it has none."""
    return await api.get_recurrence(session, task_id)


@router.put("/tasks/{task_id}/recurrence")
@route_policy(SESSION_WRITE)
async def put_recurrence(
    task_id: UUID, body: api.RecurrenceIn, request: Request, session: SessionDep
) -> api.TaskRecurrenceOut:
    """Sets or changes the recurrence at the task's version (a preset or a cron, 422
    `invalid_recurrence`); the task becomes the first instance."""
    return await api.put_recurrence(
        session, principal_of(request).actor, task_id, body, now=_clock(request).now()
    )


@router.delete("/tasks/{task_id}/recurrence", status_code=204)
@route_policy(SESSION_WRITE)
async def delete_recurrence(
    task_id: UUID,
    request: Request,
    session: SessionDep,
    *,
    version: Annotated[Version, Query()],
) -> Response:
    """Stops the recurrence at the task's version; the instances made so far stay."""
    await api.delete_recurrence(
        session, principal_of(request).actor, task_id, version, now=_clock(request).now()
    )
    return Response(status_code=204)


@router.get("/recurrence")
@route_policy(LIST)
async def list_recurrence(
    request: Request,
    session: SessionDep,
    *,
    page: Annotated[PageParams, Depends(page_params)],
    project_id: Annotated[UUID | None, Query()] = None,
) -> Page[api.RecurrenceOut]:
    """Recurrence rules, optionally of one project (the Schedule rail)."""
    return await api.list_recurrence(
        session,
        project_id=project_id,
        cursor=page.cursor,
        limit=page.limit,
        project_ids=principal_of(request).project_ids,
    )


# --- Board and columns -----------------------------------------------------------------------


@router.get("/projects/{project_id}/board")
@route_policy(READ_PROJECT)
async def get_board(project_id: UUID, session: SessionDep) -> api.BoardOut:
    """The kanban: columns, cards and each card's checklist (FR-3.4)."""
    return await api.board(session, project_id)


@router.get("/projects/{project_id}/columns")
@route_policy(READ_PROJECT)
async def get_columns(project_id: UUID, session: SessionDep) -> api.ColumnsOut:
    return await api.list_columns(session, project_id)


@router.put("/projects/{project_id}/columns")
@route_policy(SESSION_WRITE)
async def put_columns(
    project_id: UUID, body: ColumnsIn, request: Request, session: SessionDep
) -> api.ColumnsOut:
    """Renames, reorders, adds and removes columns in one request; every status keeps at
    least one column (422 `status_without_column`)."""
    return await api.put_columns(
        session, principal_of(request).actor, project_id, body.columns, now=_clock(request).now()
    )


# --- Review ----------------------------------------------------------------------------------


@router.get("/review")
@route_policy(SESSION_LIST)
async def list_review(
    request: Request,
    session: SessionDep,
    *,
    page: Annotated[PageParams, Depends(page_params)],
    kind: Annotated[str | None, Query(max_length=41)] = None,
) -> Page[api.ReviewItemOut]:
    """The review queue (FR-6.1): open, unsnoozed items by blocking impact (downstream
    tasks and human minutes, times Jev's factor when it applied), then age; `kind` keeps
    one registered kind."""
    return await api.list_review_items(
        session, now=_clock(request).now(), kind=kind, cursor=page.cursor, limit=page.limit
    )


@router.get("/messages")
@route_policy(SESSION_LIST)
async def list_messages(
    session: SessionDep,
    page: Annotated[PageParams, Depends(page_params)],
    unread_only: bool = False,
) -> Page[api.ClientMessage]:
    return await api.list_client_messages(
        session, None, cursor=page.cursor, limit=page.limit, unread_only=unread_only
    )


@router.get("/projects/{project_id}/client-messages")
@route_policy(SESSION_LIST)
async def list_client_messages(
    project_id: UUID, session: SessionDep, page: Annotated[PageParams, Depends(page_params)]
) -> Page[api.ClientMessage]:
    return await api.list_client_messages(session, project_id, cursor=page.cursor, limit=page.limit)


@router.get("/projects/{project_id}/client-expectations")
@route_policy(SESSION_LIST)
async def list_client_expectations(
    project_id: UUID, session: SessionDep, page: Annotated[PageParams, Depends(page_params)]
) -> Page[api.ClientExpectationOut]:
    return await api.list_client_expectations(
        session, project_id, cursor=page.cursor, limit=page.limit
    )


@router.post("/projects/{project_id}/client-expectations", status_code=201)
@route_policy(SESSION_WRITE)
async def create_client_expectation(
    project_id: UUID, body: api.ClientExpectationCreate, request: Request, session: SessionDep
) -> api.ClientExpectationOut:
    return await api.create_client_expectation(
        session, principal_of(request).actor, project_id, body, now=_clock(request).now()
    )


@router.patch("/projects/{project_id}/client-expectations/{client_expectation_id}")
@route_policy(SESSION_WRITE)
async def change_client_expectation(
    project_id: UUID,
    client_expectation_id: UUID,
    body: api.ClientExpectationChange,
    request: Request,
    session: SessionDep,
) -> api.ClientExpectationOut:
    return await api.change_client_expectation(
        session, project_id, client_expectation_id, body, now=_clock(request).now()
    )


@router.post("/projects/{project_id}/follow-ups", status_code=201)
@route_policy(SESSION_WRITE)
async def create_follow_up(
    project_id: UUID, body: api.FollowUpIn, request: Request, session: SessionDep
) -> api.TaskOut:
    return await api.create_follow_up(
        session, principal_of(request).actor, project_id, body, now=_clock(request).now()
    )


@router.get("/projects/{project_id}/inbox")
@route_policy(SESSION_LIST)
async def list_inbox(
    project_id: UUID,
    request: Request,
    session: SessionDep,
    page: Annotated[PageParams, Depends(page_params)],
) -> Page[api.ReviewItemOut]:
    """The project's open communication proposals and questions (FR-2.6)."""
    return await api.inbox(
        session, project_id, now=_clock(request).now(), cursor=page.cursor, limit=page.limit
    )


@router.post("/review/{id}/decide")
@route_policy(DECIDE)
async def decide_review(
    id: UUID,  # the plan's path, /v1/review/{id}/decide; the A0.3 sweep maps {id} after review
    body: DecideIn,
    request: Request,
    session: SessionDep,
) -> api.ReviewItemOut:
    """Decides one item (R-04): 422 `action_not_allowed` for an action its kind lacks,
    `invalid_review_payload` or `invalid_snooze`; 409 `already_decided` or
    `stale_version`. Emits `human.decided`; the owning module applies the effect."""
    return await api.decide_review_item(
        id,
        action=body.action,
        payload=body.payload,
        snooze_until=body.snooze_until,
        version=body.version,
        actor=principal_of(request).actor,
        now=_clock(request).now(),
        session=session,
    )


@router.get("/review/count")
@route_policy(SESSION_READ)
async def get_review_count(request: Request, session: SessionDep) -> ReviewCountOut:
    """The badge: review items waiting now (not decided, trashed or snoozed)."""
    return ReviewCountOut(count=await api.review_badge_count(session, _clock(request).now()))


@router.get("/review/kinds")
@route_policy(SESSION_READ)
async def list_review_kinds() -> ReviewKindsOut:
    """The registered review kinds and their actions (R-03, R-05)."""
    return ReviewKindsOut(
        items=[
            ReviewKindOut(
                kind=spec.kind,
                owner_module=spec.owner_module,
                actions=list(spec.actions),
                impact_scope=spec.impact_scope,
                payload_schema=spec.payload_schema.model_json_schema(),
            )
            for spec in sorted(api.review_kinds().values(), key=lambda spec: spec.kind)
        ]
    )


@router.get("/review/{id}/commitments")
@route_policy(SESSION_READ)
async def get_commitments(id: UUID, session: SessionDep) -> api.CommitmentOptions:
    """Compare an open proposal with existing work in its project."""
    return await api.get_commitments(session, id)


@router.post("/review/bulk")
@route_policy(DECIDE)
async def review_bulk(
    body: api.ProposalBatch, request: Request, session: SessionDep
) -> api.ReviewedProposals:
    return await api.review_bulk(
        session, principal_of(request).actor, body, now=_clock(request).now()
    )


@router.post("/review/undo")
@route_policy(DECIDE)
async def undo_proposals(
    body: api.ProposalUndo, request: Request, session: SessionDep
) -> api.ReviewedProposals:
    return await api.undo_proposals(
        session, principal_of(request).actor, body, now=_clock(request).now()
    )


@router.get("/tasks/{task_id}/context-items")
@route_policy(SESSION_READ)
async def get_task_context_items(task_id: UUID, session: SessionDep) -> api.TaskContextItems:
    return await api.get_task_context_items(session, task_id)


@router.post("/review/shown")
@route_policy(SESSION_WRITE)
async def mark_review_shown(
    body: api.ReviewVisibility, request: Request, session: SessionDep
) -> ReviewCountOut:
    return ReviewCountOut(
        count=await api.mark_review_shown(session, body, now=_clock(request).now())
    )


test_router = v1_router("tasks", prefix="/test", tags=["test"])


@test_router.post("/fixtures/proposals")
@route_policy(SESSION_WRITE)
async def seed_proposals(
    body: api.ProposalFixture, request: Request, session: SessionDep
) -> api.ProposalFixtureOut:
    return await api.seed_proposals(session, body, now=_clock(request).now())
