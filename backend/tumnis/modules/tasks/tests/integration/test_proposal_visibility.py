from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from tests.fixtures.proposals import meeting
from tumnis.core.tenancy import tenant_session

if TYPE_CHECKING:
    from tests._auth import SessionClient
    from tests.fixtures import WorkspaceHandle
    from tumnis.core.clock import FixedClock

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket, pytest.mark.wp("P3-07")]


@pytest.mark.req("FR-14.2", "SAF-1")
@pytest.mark.xfail(strict=True, reason="spec:P3-07")
async def test_drawer_cannot_read_a_hidden_carrier_by_id(
    workspace: WorkspaceHandle, clock: FixedClock, session_client: SessionClient
) -> None:
    """T-P3-07-44"""
    m = await meeting(workspace, clock)
    tasks = import_module("tumnis.modules.tasks.api")
    async with tenant_session(workspace.ctx) as s:
        carrier = await tasks.create_triage_carrier(
            s,
            project_id=m.project,
            context_item_id=m.context_id,
            triage_id=uuid4(),
            title="Internal meeting",
            now=clock.now(),
        )
    response = await session_client.get(f"/v1/tasks/{carrier}/context-items")
    assert response.status_code == 404
