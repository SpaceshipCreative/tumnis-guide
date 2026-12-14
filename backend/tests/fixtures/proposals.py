"""A real project, meeting and running task token for proposal review tests."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from sqlalchemy import text

from tests._mcp import World, make_world, running_run
from tests.fixtures import make_envelope
from tumnis.core import agent_surface as surface
from tumnis.core.events import get_subscriber
from tumnis.core.principal import Principal
from tumnis.core.tenancy import tenant_session
from tumnis.modules.integrations import api as integrations
from tumnis.modules.tasks import api as tasks

if TYPE_CHECKING:
    from tests.fixtures import WorkspaceHandle
    from tumnis.core.clock import FixedClock


@dataclass
class Meeting:
    world: World
    run_id: UUID
    context_id: UUID
    source: str
    caller: surface.Caller

    @property
    def project(self) -> UUID:
        return self.world.projects["A"]

    async def post(self, title: str, **kwargs: Any) -> dict[str, Any]:
        result = await surface.invoke(
            surface.get_op("create_task"),
            self.caller,
            {
                "idempotency_key": str(uuid4()),
                "project_id": str(self.project),
                "title": title,
                "label": "human",
                "estimate_minutes": 20,
                "first_action": "Draft a reply",
                "context_item_ids": [str(self.context_id)],
                **kwargs,
            },
            door="mcp",
            now=self.world.clock.now(),
        )
        return result.model_dump(mode="json")

    async def queue(self, title: str) -> str:
        posted = await self.post(title)
        await get_subscriber("tasks.queue_proposal").handler(
            make_envelope(
                "proposal.posted",
                {"proposal_id": posted["id"], "project_id": str(self.project)},
                self.world.workspace,
                occurred_at=self.world.clock.now(),
            )
        )
        return str(posted["id"])

    async def items(self) -> list[Any]:
        async with tenant_session(self.world.workspace.ctx) as s:
            return list(
                (
                    await tasks.inbox(
                        s, self.project, now=self.world.clock.now(), cursor=None, limit=50
                    )
                ).items
            )

    async def proposals(self) -> list[Any]:
        async with tenant_session(self.world.workspace.ctx) as s:
            api = import_module("tumnis.modules.integrations.api")
            return list(await api.proposals_for_source(s, self.source))


async def meeting(
    workspace: WorkspaceHandle, clock: FixedClock, world: World | None = None
) -> Meeting:
    import_module("tumnis.modules.tasks.mcp")
    import_module("tumnis.modules.tasks.events")
    import_module("tumnis.modules.agents.api")
    world = world or await make_world(workspace, clock)
    project_id = world.projects["A"]
    run_id = await running_run(world, "A")
    async with tenant_session(workspace.ctx) as s:
        connection = await s.scalar(
            text(
                "INSERT INTO connections (kind, provider, account, status) "
                "VALUES ('notes', 'granola', :a, 'ok') RETURNING id"
            ),
            {"a": str(uuid4())},
        )
        note = await s.scalar(
            text(
                "INSERT INTO notes (connection_id, external_id, fetched_at, content_hash, "
                "source, title, body_text) "
                "VALUES (:c, 'call', :now, 'abc', "
                "'note:granola', 'Status call', 'Send the pricing update') RETURNING id"
            ),
            {"c": connection, "now": clock.now()},
        )
        context = await integrations.link_context(
            workspace.ctx,
            owner_type="project",
            owner_id=project_id,
            target_type="note",
            target_id=note,
            added_by=workspace.ctx.actor,
            session=s,
        )
        carrier = await s.scalar(
            text("UPDATE runs SET kind='proposal', tainted=true WHERE id=:id RETURNING task_id"),
            {"id": run_id},
        )
        assert carrier is not None
        await tasks.link_context_item(s, workspace.ctx.actor, carrier, context.id, now=clock.now())
    caller = surface.Caller(
        Principal(
            kind="task_token",
            workspace_id=workspace.id,
            subject_id=uuid4(),
            scopes=frozenset({"tasks:write"}),
            project_ids=frozenset({project_id}),
        ),
        run_id=run_id,
        run_tainted=True,
    )
    return Meeting(world, run_id, context.id, f"note:{note}", caller)
