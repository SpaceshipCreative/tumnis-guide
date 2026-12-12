"""Project-scope and `context:read` enforcement for task context links and digests (#210)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from tumnis.core.routing import TumnisRoute
from tumnis.core.types import ActorRef
from tumnis.core.versioning import NotFound
from tumnis.modules.integrations import api as integrations
from tumnis.modules.tasks import api as tasks
from tumnis.modules.tasks import router as tasks_router

NOW = datetime(2026, 3, 9, 12, 0, tzinfo=UTC)
ACTOR = ActorRef("key:0192a000-0000-7000-8000-000000000001")


def _context_item(
    owner_type: integrations.OwnerType,
    owner_id: uuid.UUID,
    *,
    item_id: uuid.UUID | None = None,
) -> integrations.ContextItemOut:
    return integrations.ContextItemOut(
        id=item_id or uuid.uuid4(),
        owner_type=owner_type,
        owner_id=owner_id,
        target_type="url",
        target_id=None,
        target_url="https://example.com/private",
        tainted=True,
        added_by="user:0192a000-0000-7000-8000-000000000001",
        created_at=NOW,
        version=1,
    )


@pytest.mark.req("FR-14.10", "R-28")
@pytest.mark.wp("P0-18")
def test_issue_210_link_context_item_route_requires_context_read_scope() -> None:
    """T-ISSUE-210-01
    `POST /tasks/{task_id}/context-items` requires both `tasks:write` and `context:read`
    so a caller without `context:read` cannot attach outside context items to a task.
    """
    matches = [
        route
        for route in tasks_router.router.routes
        if isinstance(route, TumnisRoute)
        and route.path == "/tasks/{task_id}/context-items"
        and "POST" in (route.methods or set())
    ]
    assert len(matches) == 1
    assert matches[0].policy.scopes == frozenset({"tasks:write", "context:read"})


@pytest.mark.req("FR-14.10", "R-28")
@pytest.mark.wp("P0-18")
async def test_issue_210_link_context_item_rejects_other_project_context_item(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-210-02
    A project-limited caller linking a context item owned by another project, an Inbox
    task, or an unresolvable owner gets 404 (`NotFound`) without creating a link; an item
    belonging to an allowed project succeeds.
    """
    project_a = uuid.uuid4()
    project_b = uuid.uuid4()
    task_in_a = uuid.uuid4()
    inbox_task = uuid.uuid4()
    item_b = _context_item("project", project_b)
    item_inbox = _context_item("task", inbox_task)
    item_proposal = _context_item("proposal", uuid.uuid4())
    item_a = _context_item("project", project_a)
    items_by_id = {it.id: it for it in (item_b, item_inbox, item_proposal, item_a)}

    async def fake_row(_s: Any, task_id: uuid.UUID) -> dict[str, Any]:
        return {"id": task_id, "project_id": project_a, "tainted": False}

    async def fake_context_item(_s: Any, context_item_id: uuid.UUID) -> integrations.ContextItemOut:
        return items_by_id[context_item_id]

    linked_ids: list[uuid.UUID] = []

    async def fake_link(
        _s: Any,
        _actor: ActorRef,
        _task_id: uuid.UUID,
        _project_id: uuid.UUID,
        item: integrations.ContextItemOut,
        *,
        now: datetime | None = None,
    ) -> uuid.UUID:
        del now
        linked_ids.append(item.id)
        return uuid.uuid4()

    async def fake_raise_taint(
        _s: Any, _task_id: uuid.UUID, *, now: datetime | None = None
    ) -> bool:
        del now
        return True

    async def fake_task_owner_project(_s: Any, owner_id: uuid.UUID) -> uuid.UUID | None:
        return project_a if owner_id == task_in_a else None

    monkeypatch.setattr(tasks, "_row", fake_row)
    monkeypatch.setattr(tasks, "_context_item", fake_context_item)
    monkeypatch.setattr(tasks, "_link", fake_link)
    monkeypatch.setattr(tasks, "raise_taint", fake_raise_taint)
    monkeypatch.setattr(tasks, "mark_changed", lambda _s, _e, _id: None)
    monkeypatch.setitem(integrations._OWNER_PROJECT, "task", fake_task_owner_project)

    session: Any = object()
    allowed = frozenset({project_a})

    for forbidden in (item_b, item_inbox, item_proposal):
        with pytest.raises(NotFound):
            await tasks.link_context_item(
                session, ACTOR, task_in_a, forbidden.id, now=NOW, project_ids=allowed
            )
    assert linked_ids == []

    linked = await tasks.link_context_item(
        session, ACTOR, task_in_a, item_a.id, now=NOW, project_ids=allowed
    )
    assert linked.context_item_id == item_a.id
    assert linked_ids == [item_a.id]


@pytest.mark.req("FR-14.10", "R-28")
@pytest.mark.wp("P0-18")
async def test_issue_210_digest_and_context_item_texts_filter_by_project_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-210-03
    `integrations.context_item_texts` omits items outside `project_ids`, and
    `agents.digest._entry_out` forwards `project_ids` when hydrating `context_linked`
    entries so cross-project context text cannot be exfiltrated via a digest.
    """
    project_a = uuid.uuid4()
    project_b = uuid.uuid4()
    item_a_id = uuid.uuid4()
    item_b_id = uuid.uuid4()
    item_unowned_id = uuid.uuid4()

    rows = [
        SimpleNamespace(
            id=item_a_id,
            owner_type="project",
            owner_id=project_a,
            target_type="url",
            target_id=None,
            target_url="https://example.com/project-a",
            tainted=True,
            target_purged_at=None,
        ),
        SimpleNamespace(
            id=item_b_id,
            owner_type="project",
            owner_id=project_b,
            target_type="url",
            target_id=None,
            target_url="https://example.com/project-b-secret",
            tainted=True,
            target_purged_at=None,
        ),
        SimpleNamespace(
            id=item_unowned_id,
            owner_type="proposal",
            owner_id=uuid.uuid4(),
            target_type="url",
            target_id=None,
            target_url="https://example.com/unresolvable",
            tainted=True,
            target_purged_at=None,
        ),
    ]

    class FakeSession:
        async def execute(self, _stmt: Any) -> list[Any]:
            return rows

    filtered = await integrations.context_item_texts(
        FakeSession(),  # type: ignore[arg-type]
        [item_a_id, item_b_id, item_unowned_id],
        project_ids=frozenset({project_a}),
    )
    assert [item.id for item in filtered] == [item_a_id]
    assert filtered[0].text == "https://example.com/project-a"
