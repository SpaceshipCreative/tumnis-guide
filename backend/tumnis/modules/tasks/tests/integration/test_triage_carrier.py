"""The private task a proposal run needs must not become work for a user."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from tests._mcp import make_world
from tests._taint import context_item
from tumnis.core.tenancy import WorkspaceContext, tenant_session
from tumnis.core.types import ActorRef

if TYPE_CHECKING:
    from tests.fixtures import WorkspaceHandle
    from tumnis.core.clock import FixedClock

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket]


@pytest.mark.req("FR-14.8", "SAF-1", "REL-2")
@pytest.mark.wp("P3-07")
@pytest.mark.xfail(strict=True, reason="spec:P3-07")
async def test_carrier_is_private_even_after_replay_and_completion(
    workspace: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-07-19"""
    tasks = import_module("tumnis.modules.tasks.api")
    world = await make_world(workspace, clock)
    ctx = WorkspaceContext(workspace.id, ActorRef(f"user:{workspace.user_id}"))
    project_id, visible = world.projects["A"], world.parents["A"]
    item = await context_item(ctx, project_id, tainted=True)
    args = {
        "project_id": project_id,
        "context_item_id": item,
        "triage_id": uuid4(),
        "title": "Pricing follow-up",
        "now": clock.now(),
    }

    async with tenant_session(ctx) as s:
        carrier = await tasks.create_triage_carrier(s, **args)
    async with tenant_session(ctx) as s:
        assert await tasks.create_triage_carrier(s, **args) == carrier
        task = await tasks.get_task(s, carrier)
        assert (task.title, task.source, task.label) == (
            "Triage: Pricing follow-up",
            "triage",
            "ai",
        )
        assert task.tainted
        assert await tasks.context_item_ids(s, carrier) == [item]
        for closed in (False, True):
            if closed:
                await tasks.close_triage_carrier(s, carrier, now=clock.now())
                await tasks.close_triage_carrier(s, carrier, now=clock.now())
                assert (await tasks.get_task(s, carrier)).status == "done"
            page = await tasks.list_tasks(s, project_id=project_id)
            assert page.total == 1
            assert [t.id for t in page.items] == [visible]
            assert [t.id for t in await tasks.project_tasks(s, project_id)] == [visible]
            assert carrier not in {t.id for t in await tasks.open_tasks(s)}
            assert await tasks.live_task_ids(s, [visible, carrier]) == {visible}
            assert [t.id for t in await tasks.tasks_by_ids(s, [visible, carrier])] == [visible]
            assert [t[0] for t in await tasks.open_proposal_tasks(s, project_id)] == [visible]
            board = await tasks.board(s, project_id)
            assert [c.task.id for col in board.columns for c in col.cards] == [visible]
