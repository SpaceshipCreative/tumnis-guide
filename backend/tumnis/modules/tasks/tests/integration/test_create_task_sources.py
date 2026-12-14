"""Explicit source IDs on ordinary create_task calls stay within the target project."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from tests._mcp import SAMPLES, Callers, http_for, make_world, mcp_call, mcp_running
from tests._taint import context_item
from tumnis.core.tenancy import tenant_session
from tumnis.modules.tasks import api as tasks

if TYPE_CHECKING:
    from fastapi import FastAPI

    from tests._auth import SessionClient
    from tests.fixtures import WorkspaceHandle
    from tumnis.core.clock import FixedClock

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket, pytest.mark.wp("P3-07")]


@pytest.mark.req("FR-14.2", "SAF-1")
async def test_create_task_rejects_foreign_missing_and_purged_sources_atomically(
    workspace: WorkspaceHandle, clock: FixedClock, session_client: SessionClient
) -> None:
    """T-P3-07-53"""
    world = await make_world(workspace, clock)
    project = world.projects["A"]
    local = await context_item(workspace.ctx, project, tainted=True)
    foreign = await context_item(workspace.ctx, world.projects["B"], tainted=True)
    purged = await context_item(workspace.ctx, project, tainted=True)
    async with tenant_session(workspace.ctx) as s:
        await s.execute(
            text("UPDATE context_items SET target_purged_at = :now WHERE id = :id"),
            {"now": clock.now(), "id": purged},
        )
        before = await tasks.list_tasks(s, project_id=project)

    for invalid in (foreign, uuid4(), purged):
        response = await session_client.post(
            "/v1/tasks",
            json={
                "project_id": str(project),
                "title": "Check sources",
                "context_item_ids": [str(local), str(invalid)],
            },
        )
        assert response.status_code == 404
        assert response.json()["code"] == "not_found"

    async with tenant_session(workspace.ctx) as s:
        assert (await tasks.list_tasks(s, project_id=project)).total == before.total


@pytest.mark.req("FR-14.2", "SAF-1")
async def test_create_task_with_project_source_replays_the_same_flat_tainted_answer(
    workspace: WorkspaceHandle, clock: FixedClock, app: FastAPI
) -> None:
    """T-P3-07-54"""
    world = await make_world(workspace, clock)
    project = world.projects["A"]
    source = await context_item(workspace.ctx, project, tainted=True)
    caller = await Callers(app, world).task_token("A")
    args = await SAMPLES["create_task"](world, "A")
    args["context_item_ids"] = [str(source), str(source)]
    async with mcp_running(app), http_for(app, caller) as http:
        first = await mcp_call(http, "create_task", args)
        replay = await mcp_call(http, "create_task", args)
    assert first.ok
    assert replay.ok
    assert first.data == replay.data
    assert first.data["tainted"] is True
    assert first.data["project_id"] == str(project)
    assert first.data["layout"] is None
    async with tenant_session(workspace.ctx) as s:
        task_id = UUID(first.data["id"])
        assert (await tasks.get_task(s, task_id)).tainted is True
        assert await tasks.context_item_ids(s, task_id) == [source]
