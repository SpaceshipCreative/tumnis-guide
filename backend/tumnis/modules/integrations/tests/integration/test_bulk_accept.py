from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from tests.fixtures.proposals import meeting
from tumnis.core.tenancy import tenant_session
from tumnis.modules.tasks import api as tasks

if TYPE_CHECKING:
    from tests._auth import SessionClient
    from tests.fixtures import WorkspaceHandle
    from tumnis.core.clock import FixedClock

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket, pytest.mark.wp("P3-07")]


@pytest.mark.req("FR-6.2")
async def test_bulk_accept_per_source(
    workspace: WorkspaceHandle, clock: FixedClock, session_client: SessionClient
) -> None:
    """T-P3-07-05"""
    m = await meeting(workspace, clock)
    other = await meeting(workspace, clock, m.world)
    selected = [await m.queue("Send proposal"), await m.queue("Book call")]
    await other.queue("Unrelated")
    key = str(uuid4())
    for _ in range(2):
        response = await session_client.post(
            "/v1/review/bulk",
            json={"action": "accept", "source_key": m.source},
            headers={"Idempotency-Key": key},
        )
        assert response.status_code == 200
        assert sorted(i["target_id"] for i in response.json()["items"]) == sorted(selected)
    assert len({p.accepted_task_id for p in await m.proposals() if p.status == "accepted"}) == 2
    assert [p.status for p in await other.proposals()] == ["pending"]
    assert len(await m.items()) == 1


@pytest.mark.req("FR-6.2")
async def test_mixed_sources_refused(
    workspace: WorkspaceHandle, clock: FixedClock, session_client: SessionClient
) -> None:
    """T-P3-07-06"""
    m = await meeting(workspace, clock)
    other = await meeting(workspace, clock, m.world)
    one = await m.queue("Call client")
    two = await other.queue("Sign proposal")
    response = await session_client.post(
        "/v1/review/bulk", json={"action": "accept", "source_key": m.source, "ids": [one, two]}
    )
    assert (response.status_code, response.json()["code"]) == (422, "mixed_sources")
    assert len(await m.items()) == 2


@pytest.mark.req("FR-14.2", "SAF-1")
async def test_accepted_tasks_carry_taint_and_context(
    workspace: WorkspaceHandle, clock: FixedClock, session_client: SessionClient
) -> None:
    """T-P3-07-07"""
    m = await meeting(workspace, clock)
    await m.queue("Review contract")
    response = await session_client.post(
        "/v1/review/bulk", json={"action": "accept", "source_key": m.source}
    )
    assert response.status_code == 200
    [proposal] = await m.proposals()
    async with tenant_session(workspace.ctx) as s:
        task = await tasks.get_task(s, proposal.accepted_task_id)
        assert task.tainted
        assert task.source == "proposal"
        assert task.title == proposal.title
        assert await tasks.context_item_ids(s, task.id) == [m.context_id]
    read = await session_client.get(f"/v1/tasks/{task.id}/context-items")
    assert "Send the pricing update" in read.json()["items"][0]["text"]
    assert (
        await session_client.get(f"/v1/integrations/context-items/{m.context_id}")
    ).json() == read.json()["items"][0]


@pytest.mark.req("UX 9", "FR-6.2")
async def test_undo_edits_and_rejection_leave_no_extra_task(
    workspace: WorkspaceHandle, clock: FixedClock, session_client: SessionClient
) -> None:
    """T-P3-07-20"""
    m = await meeting(workspace, clock)
    await m.queue("Review contract")
    [item] = await m.items()
    for action, payload in (
        ("edit", {"title": "Updated title", "estimate_minutes": 35}),
        ("reject", {"reason": "No longer needed"}),
    ):
        response = await session_client.post(
            f"/v1/review/{item.id}/decide",
            json={"action": action, "payload": payload, "version": item.version},
        )
        assert response.status_code == 200
        [decided] = await m.proposals()
        if action == "edit":
            assert (decided.status, decided.title, decided.estimate_minutes) == (
                "accepted",
                "Updated title",
                35,
            )
        else:
            assert decided.status == "rejected"
        undo = await session_client.post(
            "/v1/review/undo",
            json={"items": [{"id": str(item.id), "version": response.json()["version"]}]},
        )
        assert undo.status_code == 200
        [item] = await m.items()
        [reopened] = await m.proposals()
        assert reopened.status == "pending"
        assert reopened.accepted_task_id is None
    async with tenant_session(workspace.ctx) as s:
        page = await tasks.list_tasks(s, project_id=m.project, cursor=None, limit=50)
        assert all(t.source != "proposal" for t in page.items)


@pytest.mark.req("FR-6.2", "Hosted readiness")
async def test_bulk_review_unknown_project_is_hidden_before_selection_checks(
    session_client: SessionClient,
) -> None:
    """T-P3-07-55"""
    for selection in ({}, {"ids": [str(uuid4())]}):
        reply = await session_client.post(
            "/v1/review/bulk",
            json={
                "action": "accept",
                "source_key": f"note:{uuid4()}",
                "project_id": str(uuid4()),
                **selection,
            },
        )
        assert reply.status_code == 404
