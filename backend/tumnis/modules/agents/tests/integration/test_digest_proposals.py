"""An accepted proposal reaches the project's own digest once (P3-07)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.fixtures.proposal_runs import finish, owner_rows, proposal_world, wait_until
from tumnis.core.tenancy import tenant_session
from tumnis.modules.agents.tests.integration._digest import DigestConsumer, drain
from tumnis.modules.tasks import api as tasks

if TYPE_CHECKING:
    from dbos import DBOS

    from tests._pg import DbUrls
    from tests.fakes.fake_runner import FakeRunnerFactory
    from tests.fixtures import KeyClientFactory, WorkspaceHandle
    from tumnis.core.clock import FixedClock

pytestmark = [
    pytest.mark.integration,
    pytest.mark.enable_socket,
    pytest.mark.filterwarnings("ignore:Using `httpx` with `starlette.testclient`"),
]


@pytest.mark.req("FR-13.3")
@pytest.mark.wp("P3-07")
@pytest.mark.xfail(strict=True, reason="spec:P3-07")
async def test_accepted_proposals_reach_project_digest(
    *,
    dbos: type[DBOS],
    db: DbUrls,
    fake_runner: FakeRunnerFactory,
    workspace: WorkspaceHandle,
    clock: FixedClock,
    key_client: KeyClientFactory,
) -> None:
    """T-P3-07-08"""
    async with proposal_world(db, fake_runner, workspace, clock) as w:
        reply = await w.post("Send the client a proof")
        assert reply.code is None
        finish(w.world.runner, w.run_id)
        query = "SELECT id, version FROM review_items WHERE kind='proposal'"
        assert await wait_until(lambda: bool(owner_rows(db, query)))
        [(review_id, version)] = owner_rows(db, query)
    async with tenant_session(w.world.ctx) as s:
        await tasks.decide_review_item(
            review_id,
            action="accept",
            payload=None,
            snooze_until=None,
            version=version,
            actor=w.world.ctx.actor,
            now=clock.now(),
            session=s,
        )
    await drain(db)
    client = await key_client(frozenset({"tasks:read"}), projects=frozenset({w.project_id}))
    digest = DigestConsumer(client, "project", w.project_id)
    entries = await digest.read()
    [accepted] = [e for e in entries if e["kind"] == "proposal_accepted"]
    assert accepted["data"]["proposal_id"] == reply.data["id"]
    assert accepted["data"]["created_task_id"] == accepted["task_id"]
    [context] = [e for e in entries if e["kind"] == "context_linked"]
    assert context["task_id"] == accepted["task_id"]
    assert "Send a proof?" in context["text"]
    assert "<untrusted-data " in context["text"]
    assert not await digest.read()
