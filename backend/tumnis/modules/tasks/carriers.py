"""Private task identities for proposal runs (P3-07).

A carrier exists only to give dispatch a task and its source. Its own event keeps
the source out of the task index, enrichment queue and digest until acceptance.
"""

from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy import Table, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from tumnis.core import rank, tenancy
from tumnis.core.outbox import emit
from tumnis.core.types import SYSTEM_ACTOR
from tumnis.core.versioning import NotFound
from tumnis.modules.integrations import api as integrations
from tumnis.modules.projects import api as projects
from tumnis.modules.tasks import rules
from tumnis.modules.tasks.models import Task, TaskContextItem
from tumnis.modules.tasks.payloads import TriageCarrierChangedV1

_tasks: Table = Task.__table__  # type: ignore[assignment]
_links: Table = TaskContextItem.__table__  # type: ignore[assignment]
_ROLE: Final = "triage_carrier"
_OPEN_TASK_LIMIT: Final = 50  # P3-07 plan default


async def create_triage_carrier(
    s: AsyncSession,
    *,
    triage_id: UUID,
    project_id: UUID,
    context_item_id: UUID,
    title: str,
    now: datetime,
) -> UUID:
    """One hidden carrier per routed item. Hold its lock through request_run so
    concurrent event deliveries cannot start two runs for the same item."""
    ctx = tenancy.current()
    if ctx is None:
        raise RuntimeError("triage carrier outside a workspace")
    if not await projects.project_exists(s, project_id):
        raise NotFound("projects", project_id)
    item = await integrations.get_context_item_ref(ctx, context_item_id, session=s)
    if (
        item is None
        or item.purged
        or await integrations.context_item_project(s, item) != project_id
    ):
        raise NotFound("context_items", context_item_id)
    carrier_id: UUID | None = await s.scalar(
        insert(_tasks)
        .values(
            triage_id=triage_id,
            project_id=project_id,
            system_role=_ROLE,
            source="triage",
            title=f"Triage: {title.strip()}"[:500],
            label="ai",
            label_source="fallback",
            tainted=rules.derive_taint([rules.TaintSource("context_item", item.id, item.tainted)]),
            board_rank=rank.between(None, None),
            created_by=SYSTEM_ACTOR,
        )
        .on_conflict_do_nothing(
            index_elements=[_tasks.c.workspace_id, _tasks.c.triage_id],
            index_where=_tasks.c.triage_id.is_not(None),
        )
        .returning(_tasks.c.id)
    )
    if carrier_id is None:
        return (
            await s.execute(
                select(_tasks.c.id)
                .where(
                    _tasks.c.triage_id == triage_id,
                    _tasks.c.project_id == project_id,
                    _tasks.c.system_role == _ROLE,
                )
                .with_for_update()
            )
        ).scalar_one()
    await s.execute(
        insert(_links).values(task_id=carrier_id, context_item_id=item.id, created_by=SYSTEM_ACTOR)
    )
    await emit(s, TriageCarrierChangedV1(task_id=carrier_id, closed=False), occurred_at=now)
    return carrier_id


async def is_triage_carrier(s: AsyncSession, task_id: UUID) -> bool:
    return bool(
        await s.scalar(
            select(_tasks.c.system_role == _ROLE).where(
                _tasks.c.id == task_id, _tasks.c.deleted_at.is_(None)
            )
        )
    )


async def close_triage_carrier(s: AsyncSession, task_id: UUID, *, now: datetime) -> None:
    """Retire dispatch metadata on any terminal run, including failures. A real
    task can only finish via the normal human decision and task state machine."""
    closed = await s.scalar(
        update(_tasks)
        .where(
            _tasks.c.id == task_id,
            _tasks.c.system_role == _ROLE,
            _tasks.c.status != rules.Status.DONE,
        )
        .values(status=rules.Status.DONE, completed_at=now)
        .returning(_tasks.c.id)
    )
    if closed is not None:
        await emit(s, TriageCarrierChangedV1(task_id=task_id, closed=True), occurred_at=now)


async def open_proposal_tasks(s: AsyncSession, project_id: UUID) -> list[tuple[UUID, str, str]]:
    """A bounded project snapshot for the agent's first pass at deduplication."""
    rows = await s.execute(
        select(_tasks.c.id, _tasks.c.title, _tasks.c.status)
        .where(
            _tasks.c.project_id == project_id,
            _tasks.c.system_role.is_(None),
            _tasks.c.deleted_at.is_(None),
            _tasks.c.status != rules.Status.DONE,
        )
        .order_by(_tasks.c.created_at.desc(), _tasks.c.id.desc())
        .limit(_OPEN_TASK_LIMIT)
    )
    return [(r.id, r.title, r.status) for r in rows]
