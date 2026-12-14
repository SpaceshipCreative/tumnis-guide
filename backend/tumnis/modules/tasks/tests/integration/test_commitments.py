"""Explicit, reversible decisions for repeated client commitments."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from tests.fixtures.proposals import meeting
from tumnis.core.tenancy import tenant_session
from tumnis.modules.tasks import api as tasks

if TYPE_CHECKING:
    from tests._auth import SessionClient
    from tests.fixtures import WorkspaceHandle
    from tests.fixtures.proposals import Meeting
    from tumnis.core.clock import FixedClock

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket, pytest.mark.wp("P3-21")]


async def _dated(m: Meeting) -> Any:
    posted = await m.post("Send proof", due_on="2026-03-19")
    await tasks.queue_proposal(m.world.workspace.ctx, UUID(posted["id"]), now=m.world.clock.now())
    return next(i for i in await m.items() if str(i.target_id) == posted["id"])


def _link(item: Any, task: Any, choice: str | None = None) -> dict[str, Any]:
    return {
        "version": item.version,
        "action": "edit",
        "payload": {
            "link": {"task_id": str(task.id), "version": task.version, "date_choice": choice}
        },
    }


@pytest.mark.req("FR-14.8", "FR-6.2")
async def test_rank_eligible_commitments_and_keep_proposed_date(
    workspace: WorkspaceHandle, clock: FixedClock, session_client: SessionClient, set_status: Any
) -> None:
    """T-P3-21-04"""
    m = await meeting(workspace, clock)
    item = await _dated(m)
    path = f"/v1/review/{item.id}/commitments"
    foreign = await m.world.task("B", title="Send proof")
    closed = await m.world.task("A", title="Send proof", status="today")
    await set_status(await set_status(closed, tasks.Status.IN_PROGRESS), tasks.Status.DONE)
    target = await m.world.task("A", title="send  proof", due_on=date(2026, 3, 19))
    response = await session_client.get(path)
    assert response.status_code == 200
    rows = response.json()["items"]
    assert (rows[0]["id"], rows[0]["reason"]) == (str(target.id), "title")
    assert {str(foreign.id), str(closed.id)}.isdisjoint(row["id"] for row in rows)
    assert item.payload["due_on"] == "2026-03-19"
    accepted = await session_client.post(
        "/v1/review/bulk", json={"action": "accept", "source_key": m.source}
    )
    assert accepted.status_code == 200
    [proposal] = await m.proposals()
    async with tenant_session(workspace.ctx) as s:
        task = await tasks.get_task(s, proposal.accepted_task_id)
        assert task.due_on == date(2026, 3, 19)
    assert (await session_client.get(path)).status_code == 404


@pytest.mark.req("FR-14.2", "FR-14.8", "SAF-1")
async def test_link_choose_date_retry_and_undo_leave_task_and_request_intact(
    workspace: WorkspaceHandle, clock: FixedClock, session_client: SessionClient
) -> None:
    """T-P3-21-05"""
    m = await meeting(workspace, clock)
    base = f"/v1/projects/{m.project}"
    contact = "jo@example.org"
    project = (await session_client.get(base)).json()
    await session_client.patch(
        base, json={"version": project["version"], "links": [{"kind": "person", "value": contact}]}
    )
    request = await session_client.post(
        f"{base}/client-expectations",
        json={
            "contact": contact,
            "expected_response": "Artwork",
            "requested_on": "2026-03-06",
            "check_in_on": "2026-03-10",
        },
    )
    assert request.status_code == 201
    existing = await m.world.task(
        "A", title="Prepare the print proof", due_on=date(2026, 3, 14), label="hybrid"
    )
    item = await _dated(m)
    path = f"/v1/review/{item.id}/decide"
    response = await session_client.post(path, json=_link(item, existing))
    assert (response.status_code, response.json()["code"]) == (409, "date_choice_required")
    body = _link(item, existing, "proposal")
    headers = {"Idempotency-Key": str(uuid4())}
    linked = await session_client.post(path, json=body, headers=headers)
    assert linked.status_code == 200
    retry = await session_client.post(path, json=body, headers=headers)
    assert retry.json() == linked.json()
    assert (await m.post("Send proof", due_on="2026-03-19"))["accepted_task_id"] == str(existing.id)
    assert not await m.items()
    async with tenant_session(workspace.ctx) as s:
        task = await tasks.get_task(s, existing.id)
        assert task.tainted
        assert task.label == existing.label
        assert task.title == existing.title
        assert task.due_on == date(2026, 3, 19)
        assert await tasks.context_item_ids(s, task.id) == [m.context_id]
    undo = await session_client.post(
        "/v1/review/undo",
        json={"items": [{"id": str(item.id), "version": linked.json()["version"]}]},
    )
    assert undo.status_code == 200
    async with tenant_session(workspace.ctx) as s:
        restored = await tasks.get_task(s, existing.id)
        assert restored.due_on == existing.due_on
        assert restored.tainted
        assert await tasks.context_item_ids(s, existing.id) == []
    [reopened] = await m.items()
    kept = await session_client.post(path, json=_link(reopened, restored, "task"))
    assert kept.status_code == 200
    assert (await session_client.get(f"/v1/tasks/{existing.id}")).json()["due_on"] == "2026-03-14"
    assert (await session_client.get(f"{base}/client-expectations")).json()["items"] == [
        request.json()
    ]


@pytest.mark.req("FR-14.2", "SAF-1", "FR-6.2")
async def test_link_rechecks_project_task_and_source_and_preserves_prior_evidence(
    workspace: WorkspaceHandle, clock: FixedClock, session_client: SessionClient, set_status: Any
) -> None:
    """T-P3-21-06"""
    m = await meeting(workspace, clock)
    await m.queue("Send proof")
    [item] = await m.items()
    path = f"/v1/review/{item.id}"
    foreign = await m.world.task("B")
    task = await m.world.task("A", title="Prepare proof")
    closed = await m.world.task("A", status="today")
    done = await set_status(await set_status(closed, tasks.Status.IN_PROGRESS), tasks.Status.DONE)
    for unavailable in (foreign, done):
        refused = await session_client.post(f"{path}/decide", json=_link(item, unavailable))
        assert refused.status_code == 404
    stale = _link(item, task)
    stale["payload"]["link"]["version"] += 1
    assert (await session_client.post(f"{path}/decide", json=stale)).status_code == 409
    async with tenant_session(workspace.ctx) as s:
        await tasks.link_context_item(
            s, workspace.ctx.actor, task.id, m.context_id, now=clock.now()
        )
        task = await tasks.get_task(s, task.id)
    rows = (await session_client.get(f"{path}/commitments")).json()["items"]
    assert next(t for t in rows if t["id"] == str(task.id))["reason"] == "source"
    linked = await session_client.post(f"{path}/decide", json=_link(item, task))
    assert linked.status_code == 200
    undone = await session_client.post(
        "/v1/review/undo",
        json={"items": [{"id": str(item.id), "version": linked.json()["version"]}]},
    )
    assert undone.status_code == 200
    [reopened] = await m.items()
    async with tenant_session(workspace.ctx) as s:
        assert await tasks.context_item_ids(s, task.id) == [m.context_id]
        await s.execute(
            text("UPDATE notes SET body_text='New request' WHERE id=:id"),
            {"id": UUID(m.source.split(":")[1])},
        )
    changed = await session_client.post(f"{path}/decide", json=_link(reopened, task))
    assert (changed.status_code, changed.json()["code"]) == (409, "source_changed")
    bulk = await session_client.post(
        "/v1/review/bulk", json={"action": "accept", "source_key": m.source}
    )
    assert bulk.status_code == 409
    assert (await m.proposals())[0].status == "pending"


@pytest.mark.req("J4", "FR-6.2", "FR-14.8")
@pytest.mark.xfail(strict=True, reason="spec:P3-21")
async def test_existing_title_is_held_for_review_even_before_search_catches_up(
    workspace: WorkspaceHandle, clock: FixedClock, session_client: SessionClient
) -> None:
    """T-P3-21-12"""
    m = await meeting(workspace, clock)
    await m.world.task("B", title="Send proof")
    existing = await m.world.task("A", title="Send  PROOF", due_on=date(2026, 3, 10))
    item = await _dated(m)
    assert item.payload["duplicate_of_task_id"] == str(existing.id)
    assert item.payload["duplicate_title"] == existing.title
    bulk = await session_client.post(
        "/v1/review/bulk", json={"action": "accept", "source_key": m.source}
    )
    assert bulk.status_code == 200
    assert bulk.json()["items"] == []
    [pending] = await m.proposals()
    assert pending.status == "pending"
    assert pending.due_on == date(2026, 3, 19)
    linked = await session_client.post(
        f"/v1/review/{item.id}/decide", json=_link(item, existing, "task")
    )
    assert linked.status_code == 200
    [accepted] = await m.proposals()
    assert accepted.accepted_task_id == existing.id
