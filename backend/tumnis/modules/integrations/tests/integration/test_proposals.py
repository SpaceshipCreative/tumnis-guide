from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest

from tests.fixtures import make_envelope
from tests.fixtures.proposals import meeting
from tumnis.core.errors import ProblemError
from tumnis.core.tenancy import tenant_session
from tumnis.modules.integrations.tests.integration._triage import Inbox
from tumnis.modules.search import api as search
from tumnis.modules.tasks import api as tasks

if TYPE_CHECKING:
    from tests._auth import SessionClient
    from tests.fixtures import WorkspaceHandle
    from tumnis.core.clock import FixedClock

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket, pytest.mark.wp("P3-07")]


@pytest.mark.req("FR-14.2", "SAF-1")
@pytest.mark.xfail(strict=True, reason="spec:P3-07")
async def test_proposal_references_context_item_and_is_tainted(
    workspace: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-07-01"""
    m = await meeting(workspace, clock)
    posted = await m.post("Send revised timeline")
    [draft] = await m.proposals()
    assert draft.id == UUID(posted["id"])
    assert draft.context_item_id == m.context_id
    assert draft.tainted
    assert draft.status == "pending"
    assert draft.run_id == m.run_id
    async with tenant_session(workspace.ctx) as s:
        page = await tasks.list_tasks(s, project_id=m.project, cursor=None, limit=50)
        assert all(t.title != draft.title for t in page.items)


@pytest.mark.req("FR-14.8")
@pytest.mark.xfail(strict=True, reason="spec:P3-07")
async def test_proposal_without_context_item_refused(
    workspace: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-07-02"""
    m = await meeting(workspace, clock)
    for ids in ([], [str(uuid4())], [str(m.context_id), str(uuid4())]):
        with pytest.raises(ProblemError) as error:
            await m.post("Send timeline", context_item_ids=ids)
        assert (error.value.status, error.value.code) == (422, "context_item_required")
    assert not await m.proposals()


@pytest.mark.req("J5")
@pytest.mark.xfail(strict=True, reason="spec:P3-07")
async def test_proposals_deduped_against_open_tasks(
    inbox: Inbox, session_client: SessionClient
) -> None:
    """T-P3-07-03"""
    m = await meeting(inbox.workspace, inbox.clock)
    task = await m.world.task("A", title="Update pricing page copy")
    async with tenant_session(inbox.ctx) as s:
        await search.index_event(
            s,
            make_envelope(
                "task.created",
                {
                    "task_id": str(task.id),
                    "project_id": str(m.project),
                    "doc": {"title": task.title},
                },
                inbox.workspace,
            ),
        )
    inbox.jev.script("duplicate", {"dup_1": {"type": "noul", "noul": 0.94}})
    duplicate = await m.queue(task.title)
    fresh = await m.queue("Send revised timeline")
    flagged = next(i for i in await m.items() if str(i.target_id) == duplicate)
    assert flagged.payload["duplicate_of_task_id"] == str(task.id)
    response = await session_client.post(
        "/v1/review/bulk", json={"action": "accept", "source_key": m.source}
    )
    assert response.status_code == 200
    assert {str(p.id): p.status for p in await m.proposals()} == {
        duplicate: "pending",
        fresh: "accepted",
    }


@pytest.mark.req("SAF-1")
@pytest.mark.xfail(strict=True, reason="spec:P3-07")
async def test_proposal_token_cannot_edit_live_tasks(
    workspace: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-07-21"""
    from tumnis.core import agent_surface as surface  # noqa: PLC0415

    m = await meeting(workspace, clock)
    task = await m.world.task("A", title="Real work")
    for name, changes in (
        ("update_estimate", {"estimate_minutes": 15, "reason": "Needs less time"}),
        ("update_task_status", {"to": "today"}),
    ):
        with pytest.raises(ProblemError) as error:
            await surface.invoke(
                surface.get_op(name),
                m.caller,
                {
                    "idempotency_key": str(uuid4()),
                    "task_id": str(task.id),
                    "version": task.version,
                    **changes,
                },
                door="mcp",
                now=clock.now(),
            )
        assert (error.value.status, error.value.code) == (403, "proposal_read_only")
