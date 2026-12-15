"""P5-07 extends T-P2-17-05 to the Search page's paginated, unfiltered query."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tumnis.core.tenancy import tenant_session
from tumnis.modules.knowledge.tests.integration.test_knowledge_tools import _note
from tumnis.modules.projects import api as projects

if TYPE_CHECKING:
    from dbos import DBOS

    from tests._auth import SessionClient
    from tests.fixtures import KeyClientFactory
    from tumnis.core.clock import FixedClock
    from tumnis.modules.knowledge.tests.integration.conftest import ExtractEnv

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket]


@pytest.mark.req("FR-15.3", "FR-3.9")
@pytest.mark.wp("P5-07")
async def test_project_limited_principal_sees_own_passages(
    extract_env: ExtractEnv,
    dbos: type[DBOS],
    session_client: SessionClient,
    key_client: KeyClientFactory,
    clock: FixedClock,
) -> None:
    """T-P5-07-03
    A key scoped to one project can page through that project's results without
    a project filter. Other projects cannot leak into any page or its snippets.
    """
    env = extract_env
    async with tenant_session(env.ws.ctx) as s:
        other = await projects.create_project(
            s, env.ws.ctx.actor, projects.ProjectCreate(name="Other studio"), now=clock.now()
        )
    first = await _note(session_client, env.project_id, "Paper", "Estimate for paper.")
    await _note(session_client, other.id, "Ink", "Confidential estimate for ink.")
    second = await _note(session_client, env.project_id, "Press", "Estimate for press.")
    reader = await key_client(["context:read"], projects=[env.project_id])
    params = {"q": "estimate", "limit": "1"}
    seen = set()
    for _ in range(2):
        response = await reader.get("/v1/knowledge/search", params=params)
        assert response.status_code == 200
        page = response.json()
        [hit] = page["items"]
        assert hit["project_id"] == str(env.project_id)
        assert "Confidential" not in hit["snippet"]
        seen.add(hit["document_id"])
        if len(seen) == 1:
            assert page["next_cursor"]
            params["cursor"] = page["next_cursor"]
    assert seen == {first["id"], second["id"]}
    assert page["next_cursor"] is None
