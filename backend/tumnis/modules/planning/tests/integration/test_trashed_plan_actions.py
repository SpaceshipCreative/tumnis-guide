"""Plan actions honor the same live tasks as the displayed plan (audit 06)."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID

import pytest
from sqlalchemy import text

from tumnis.core.errors import ProblemError
from tumnis.core.tenancy import tenant_session
from tumnis.modules.planning.tests.integration._plan import (
    MONDAY,
    get_task,
    new_project,
    new_task,
    outbox,
    rows,
    set_monday_hours,
    until,
    user_ctx,
)
from tumnis.modules.planning.tests.integration._week import iso, local, schedule
from tumnis.modules.tasks import api as tasks

if TYPE_CHECKING:
    from tests._auth import SessionClient
    from tests._pg import DbUrls
    from tests.fixtures import WorkspaceHandle
    from tumnis.core.clock import FixedClock

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket]
PLAN = f"/v1/plan/{MONDAY.isoformat()}"
START = local(MONDAY, "09:00")
SLOT = timedelta(minutes=30)


async def _schedule(
    client: SessionClient, workspace: WorkspaceHandle, clock: FixedClock, count: int
) -> list[tasks.TaskOut]:
    project = await new_project(workspace, clock, "Schedule")
    planned = []
    for position in range(count):
        task = await new_task(
            workspace, clock, project, f"Block {position}", label="human", estimate_minutes=30
        )
        start = START + position * SLOT
        response = await schedule(client, MONDAY, task.id, start, start + SLOT)
        assert response.status_code == 200, response.text
        planned.append(task)
    return planned


async def _trash(client: SessionClient, task: tasks.TaskOut) -> dict[str, Any]:
    response = await client.request(
        "DELETE", f"/v1/tasks/{task.id}", json={"version": task.version}
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _accepted(db: DbUrls) -> list[UUID]:
    return [
        UUID(e["payload"]["target_id"])
        for e in outbox(db, "human.decided")
        if e["payload"]["item_kind"] == "plan_item" and e["payload"]["decision"] == "accept"
    ]


@pytest.mark.req("FR-4.3", "J1")
@pytest.mark.wp("P1-11")
@pytest.mark.parametrize("count", [1, 2, 6])
async def test_audit_06_accept_all_skips_trashed_until_restored(
    session_client: SessionClient,
    workspace: WorkspaceHandle,
    clock: FixedClock,
    db: DbUrls,
    count: int,
) -> None:
    """T-P1-11-24"""
    *visible, hidden = await _schedule(session_client, workspace, clock, count)
    trashed = await _trash(session_client, hidden)
    shown = (await session_client.get(PLAN)).json()["items"]
    assert [item["task_id"] for item in shown] == [str(task.id) for task in visible]

    for _ in range(2):
        result = await session_client.post(f"{PLAN}/accept-all", json={})
        assert result.status_code == 200, result.text
        assert len(result.json()["items"]) == len(visible)
        assert all(
            item["accepted_at"] and item["status"] == "today" for item in result.json()["items"]
        )
        assert _accepted(db) == [task.id for task in visible]

    restored = await session_client.post(
        f"/v1/tasks/{hidden.id}/undo",
        json={"change_id": trashed["change_id"], "version": trashed["version"]},
    )
    assert restored.status_code == 200, restored.text
    result = await session_client.post(f"{PLAN}/accept-all", json={})
    assert result.status_code == 200, result.text
    assert _accepted(db) == [task.id for task in [*visible, hidden]]
    assert (await get_task(workspace, hidden.id)).status == "today"


@pytest.mark.req("FR-4.3", "J1")
@pytest.mark.wp("P1-11")
async def test_audit_06_swap_can_reuse_trashed_time(
    session_client: SessionClient, workspace: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P1-11-25"""
    await set_monday_hours(workspace, clock, "09:00", "10:00")
    old, hidden = await _schedule(session_client, workspace, clock, 2)
    new = await new_task(
        workspace, clock, old.project_id, "Whole hour", label="human", estimate_minutes=60
    )
    await _trash(session_client, hidden)
    result = await session_client.post(
        f"{PLAN}/items/{old.id}/swap", json={"with_task_id": str(new.id)}
    )
    assert result.status_code == 200, result.text
    [item] = [item for item in result.json()["items"] if not item["removed_at"]]
    assert item["task_id"] == str(new.id)
    assert item["block"] == {"start": iso(START), "end": iso(START + 2 * SLOT)}


@pytest.mark.req("FR-4.3", "J1")
@pytest.mark.wp("P1-11")
async def test_audit_06_accept_all_during_trash(
    session_client: SessionClient, workspace: WorkspaceHandle, clock: FixedClock, db: DbUrls
) -> None:
    """T-P1-11-26
    Let a concurrent trash commit while accept-all is waiting for its row lock.
    """
    visible, hidden = await _schedule(session_client, workspace, clock, 2)
    ctx = user_ctx(workspace)
    async with asyncio.TaskGroup() as group, tenant_session(ctx) as s:
        await tasks.trash_task(s, ctx.actor, hidden.id, hidden.version, now=clock.now())
        pid = await s.scalar(text("SELECT pg_backend_pid()"))
        pending = group.create_task(session_client.post(f"{PLAN}/accept-all", json={}))
        assert await until(
            lambda: rows(
                db, "SELECT 1 FROM pg_stat_activity WHERE %s = ANY(pg_blocking_pids(pid))", pid
            ),
            timeout_s=5,
        )
    response = pending.result()
    assert response.status_code == 200, response.text
    assert _accepted(db) == [visible.id]


@pytest.mark.req("FR-4.3", "J1")
@pytest.mark.wp("P1-11")
async def test_audit_06_accept_all_rolls_back_unrelated_errors(
    session_client: SessionClient,
    workspace: WorkspaceHandle,
    clock: FixedClock,
    db: DbUrls,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-P1-11-27"""
    first, hidden, last = await _schedule(session_client, workspace, clock, 3)
    await _trash(session_client, hidden)
    change = tasks.change_status

    async def refuse_last(*args: Any, **kwargs: Any) -> tasks.TaskOut:
        if args[2] == last.id:
            raise ProblemError(409, "transition_not_allowed", "Cannot change status")
        return await change(*args, **kwargs)

    monkeypatch.setattr(tasks, "change_status", refuse_last)
    result = await session_client.post(f"{PLAN}/accept-all", json={})
    assert result.status_code == 409, result.text
    assert result.json()["code"] == "transition_not_allowed"
    assert (await get_task(workspace, first.id)).status == "backlog"
    assert _accepted(db) == []
    assert all(not i["accepted_at"] for i in (await session_client.get(PLAN)).json()["items"])
