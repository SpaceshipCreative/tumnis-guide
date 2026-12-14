"""J4 regression. A fresh impact score must not invalidate a project answer."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from sqlalchemy import text

from tumnis.core.tenancy import tenant_session
from tumnis.modules.integrations import api as integrations
from tumnis.modules.tasks import api

if TYPE_CHECKING:
    from tests._auth import SessionClient
    from tests.fixtures import WorkspaceHandle
    from tumnis.core.clock import FixedClock
    from tumnis.modules.tasks.tests.conftest import MakeTask

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket]


@pytest.mark.req("J4", "FR-6.1", "FR-14.8")
@pytest.mark.wp("P3-07")
@pytest.mark.parametrize("edited", [False, True], ids=["rank-only", "content-changed"])
async def test_j4_project_answer_survives_reranking_but_not_a_content_edit(
    workspace: WorkspaceHandle,
    clock: FixedClock,
    make_task: MakeTask,
    session_client: SessionClient,
    edited: bool,
) -> None:
    """T-P3-07-51"""
    async with tenant_session(workspace.ctx) as s:
        await integrations.seed_proposal_source(
            s, workspace.ctx, project_id=None, title="Quote request", meeting=False, now=clock.now()
        )
        [seen] = (await api.list_review_items(s, kind="project_match", now=clock.now())).items

    # A proposal accepted while the picker was open changed the workspace-wide impact.
    task = await make_task(label="human", estimate_minutes=30)
    async with tenant_session(workspace.ctx) as s:
        await api.refresh_review_impact(s, task.project_id)
        await api.set_review_jev(seen.id, jev_factor=1.5, decision_id=uuid4(), session=s)
        ranked = await api.get_review_item(s, seen.id)
        assert ranked.blocking_impact > seen.blocking_impact
        assert ranked.jev_factor == 1.5
        assert ranked.version == seen.version
        if edited:
            await s.execute(
                text(
                    "UPDATE review_items SET payload = payload || jsonb_build_object("
                    "'subject', 'New scope'), blocking_impact = '7' WHERE id = :item"
                ),
                {"item": seen.id},
            )

    answer = await session_client.post(
        f"/v1/review/{seen.id}/decide",
        json={
            "action": "answer",
            "payload": {"project_id": str(task.project_id)},
            "version": seen.version,
        },
    )
    if edited:
        assert answer.status_code == 409
        assert answer.json()["code"] == "stale_version"
        assert answer.json()["current"]["payload"]["subject"] == "New scope"
    else:
        assert answer.status_code == 200
        assert answer.json()["decision"] == "answer"
        assert answer.json()["version"] == seen.version + 1
