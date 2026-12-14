"""Drive a proposal through a real run, starting at P3-06's durable hand-off."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from tests.fixtures import BACKEND, make_envelope
from tumnis.core.events import get_subscriber
from tumnis.core.tenancy import tenant_session
from tumnis.modules.agents.tests.integration._runs import (
    RunWorld,
    call_tool,
    finish,
    owner_rows,
    relay,
    run_world,
    wait_until,
)
from tumnis.modules.agents.tests.integration._stuck import RequestRunSpy
from tumnis.modules.integrations import api
from tumnis.modules.integrations.adapters.fake_granola import GranolaFake
from tumnis.modules.integrations.adapters.fake_inbox_zero import InboxZeroFake

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from tests._pg import DbUrls
    from tests.fakes.fake_runner import FakeRunnerFactory
    from tests.fixtures import WorkspaceHandle
    from tumnis.core.clock import FixedClock

__all__ = ["RequestRunSpy", "finish", "owner_rows", "proposal_world", "wait_until"]


@dataclass
class ProposalWorld:
    world: RunWorld
    run_id: UUID
    context_item_id: UUID
    source_key: str
    existing_id: UUID

    @property
    def project_id(self) -> UUID:
        return self.world.project_id

    @property
    def token(self) -> str:
        return self.world.token(self.run_id)

    async def post(self, title: str, **overrides: Any) -> Any:
        return await call_tool(
            self.world.runner,
            self.token,
            "create_task",
            {
                "project_id": str(self.project_id),
                "title": title,
                "label": "human",
                "estimate_minutes": 20,
                "first_action": "Open the print brief",
                "context_item_ids": [str(self.context_item_id)],
                **overrides,
            },
        )


@asynccontextmanager
async def proposal_world(
    db: DbUrls,
    fake_runner: FakeRunnerFactory,
    workspace: WorkspaceHandle,
    clock: FixedClock,
    *,
    meeting: bool = False,
) -> AsyncIterator[ProposalWorld]:
    world = await run_world(fake_runner, workspace, clock)
    existing = await world.ai_task("Confirm the schedule")
    recording = "granola/basic_plan.json" if meeting else "inbox_zero/client_thread.json"
    path = BACKEND / "tumnis/modules/integrations/tests/recordings" / recording
    item = api.RawItem.model_validate(json.loads(path.read_text())["raw"])
    connector = GranolaFake(clock=clock) if meeting else InboxZeroFake(clock=clock)
    async with tenant_session(world.ctx) as s:
        cid = await api.seed_connection(
            s, "notes" if meeting else "email", connector.provider, "me@example.com"
        )
    await api.ingest_page(
        world.ctx, cid, connector, api.SyncPage(items=[item], next_cursor=None, has_more=False)
    )
    query = (
        "SELECT id FROM notes WHERE connection_id = %s"
        if meeting
        else "SELECT id FROM threads WHERE connection_id = %s"
    )
    [(target,)] = owner_rows(db, query, (cid,))
    link = await api.link_context(
        world.ctx,
        owner_type="project",
        owner_id=world.project_id,
        target_type="note" if meeting else "thread",
        target_id=target,
        added_by=world.ctx.actor,
    )
    envelope = make_envelope(
        "proposal.requested",
        {
            "schema_version": 1,
            "triage_id": str(uuid4()),
            "project_id": str(world.project_id),
            "context_item_id": str(link.id),
        },
        workspace,
    )
    async with relay(db):
        start = get_subscriber("agents.start_proposal_run")
        await start.handler(envelope)
        await start.handler(envelope)  # a replay must not dispatch another run
        if not await wait_until(lambda: bool(world.runner.runs())):
            raise TimeoutError("No proposal run reached the fake runner")
        [run] = world.runner.runs()
        yield ProposalWorld(world, run.run_id, link.id, f"{link.target_type}:{target}", existing.id)
