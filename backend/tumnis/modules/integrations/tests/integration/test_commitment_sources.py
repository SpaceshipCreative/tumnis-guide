"""P3-21 keeps the source and the pre-link decision available across transactions."""

from __future__ import annotations

from datetime import date
from importlib import import_module
from typing import TYPE_CHECKING, Literal
from uuid import UUID

import pytest
from sqlalchemy import select, update

from tests.fixtures.proposals import meeting
from tumnis.core.tenancy import tenant_session
from tumnis.core.versioning import NotFound
from tumnis.modules.integrations import api
from tumnis.modules.integrations.models import ContextItem, Message, Note, Thread

if TYPE_CHECKING:
    from tests.fixtures import Fakes, WorkspaceHandle
    from tumnis.core.clock import FixedClock

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket, pytest.mark.wp("P3-21")]


@pytest.mark.req("FR-14.2", "SAF-1")
@pytest.mark.parametrize("kind", ["thread", "message", "note"])
@pytest.mark.xfail(strict=True, reason="spec:P3-21")
async def test_commitment_source_is_live_and_scoped_to_its_project(
    workspace: WorkspaceHandle,
    clock: FixedClock,
    fakes: Fakes,
    kind: Literal["thread", "message", "note"],
) -> None:
    """T-P3-21-01"""
    m = await meeting(workspace, clock)
    ctx = workspace.ctx
    async with tenant_session(ctx) as s:
        key = await api.seed_proposal_source(
            s, ctx, project_id=m.project, title="Pricing", meeting=kind == "note", now=clock.now()
        )
        target = UUID(key.partition(":")[2])
        if kind == "message":
            target = (
                await s.execute(select(Message.id).where(Message.thread_id == target))
            ).scalar_one()
        project = await api.link_context(
            ctx,
            owner_type="project",
            owner_id=m.project,
            target_type=kind,
            target_id=target,
            added_by=ctx.actor,
            session=s,
        )
        same_task = await api.link_context(
            ctx,
            owner_type="task",
            owner_id=m.world.parents["A"],
            target_type=kind,
            target_id=target,
            added_by=ctx.actor,
            session=s,
        )
        await api.link_context(
            ctx,
            owner_type="task",
            owner_id=m.world.parents["B"],
            target_type=kind,
            target_id=target,
            added_by=ctx.actor,
            session=s,
        )
        lookup = import_module(api.__name__).commitment_source
        info = await lookup(s, project.id, m.project, lock=True)
        assert set(info.context_ids) == {project.id, same_task.id}
        assert info.contact == "jo@example.org"
        records: dict[str, type[Note] | type[Thread] | type[Message]] = {
            "note": Note,
            "thread": Thread,
            "message": Message,
        }
        record = records[kind]
        assert info.version == await s.scalar(select(record.version).where(record.id == target))
        with pytest.raises(NotFound):
            await lookup(s, project.id, m.world.projects["B"])
        if kind == "note":
            await s.execute(
                update(Note)
                .where(Note.id == target)
                .values(attendees=["jo@example.org", "bea@example.org"])
            )
            assert (await lookup(s, same_task.id, m.project)).contact is None
        await s.execute(
            update(ContextItem)
            .where(ContextItem.id == same_task.id)
            .values(target_purged_at=clock.now())
        )
        assert (await lookup(s, project.id, m.project)).context_ids == [project.id]
        with pytest.raises(NotFound):
            await lookup(s, same_task.id, m.project)
        await s.execute(update(record).where(record.id == target).values(deleted_at=clock.now()))
        with pytest.raises(NotFound):
            await lookup(s, project.id, m.project, lock=True)


@pytest.mark.req("FR-14.8")
@pytest.mark.xfail(strict=True, reason="spec:P3-21")
async def test_link_decision_remembers_the_original_due_date_until_undo(
    workspace: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-21-02"""
    m = await meeting(workspace, clock)
    proposals = import_module(api.__name__)
    due = date(2026, 3, 12)
    previous = date(2026, 3, 10)
    actor = f"user:{workspace.user_id}"
    fields = proposals.ProposalFields(
        title="Send revised pricing",
        first_action="Open the quote",
        label="human",
        estimate_minutes=20,
        due_on=due,
    )
    async with tenant_session(workspace.ctx) as s:
        draft, _ = await proposals.create_proposal(
            s,
            fields,
            run_id=m.run_id,
            project_id=m.project,
            context_item_id=m.context_id,
            now=clock.now(),
        )
    async with tenant_session(workspace.ctx) as s:
        pending = await proposals.get_proposal(s, draft.id, lock=True)
        assert pending.due_on == due
        undo = proposals.ProposalLinkUndo(added=True, previous_due_on=previous, changed_date=True)
        await proposals.decide_proposal(
            s,
            pending,
            action="accept",
            actor=actor,
            now=clock.now(),
            fields=fields,
            task_id=m.world.parents["A"],
            task_version=2,
            link_undo=undo,
        )
    async with tenant_session(workspace.ctx) as s:
        linked = await proposals.get_proposal(s, draft.id, lock=True)
        assert linked.link_undo == undo
        assert "link_undo" not in linked.model_dump(mode="json")
        assert linked.accepted_task_id == m.world.parents["A"]
        await proposals.reopen_proposal(s, linked, original=fields, actor=actor)
    async with tenant_session(workspace.ctx) as s:
        reopened = await proposals.get_proposal(s, draft.id)
        assert reopened.status == "pending"
        assert reopened.due_on == due
        assert reopened.link_undo is None
        assert reopened.accepted_task_id is None


@pytest.mark.req("FR-14.2", "FR-14.8")
@pytest.mark.xfail(strict=True, reason="spec:P3-21")
async def test_thread_revision_follows_message_edits_but_not_repeated_sync(
    workspace: WorkspaceHandle, clock: FixedClock, fakes: Fakes
) -> None:
    """T-P3-21-10"""
    from tumnis.modules.integrations.tests.integration._triage import email  # noqa: PLC0415

    m = await meeting(workspace, clock)
    ctx = workspace.ctx
    raw = email()
    connector = api.connector_for("inbox_zero")
    page = api.SyncPage(items=[raw], next_cursor=None, has_more=False)
    async with tenant_session(ctx) as s:
        cid = await api.seed_connection(s, "email", connector.provider, "me@example.com")
        await api.ingest_page(ctx, cid, connector, page, session=s)
        thread = (
            await s.execute(select(Thread.id).where(Thread.connection_id == cid))
        ).scalar_one()
        item = await api.link_context(
            ctx,
            owner_type="project",
            owner_id=m.project,
            target_type="thread",
            target_id=thread,
            added_by=ctx.actor,
            session=s,
        )
        lookup = import_module(api.__name__).commitment_source
        before = await lookup(s, item.id, m.project)
        await api.ingest_page(ctx, cid, connector, page, session=s)
        assert (await lookup(s, item.id, m.project)).revision == before.revision
        page.items[0].payload["messages"][0]["content"] = "Please send by Monday instead."
        await api.ingest_page(ctx, cid, connector, page, session=s)
        edited = await lookup(s, item.id, m.project, lock=True)
        assert edited.version == before.version
        assert edited.revision != before.revision
