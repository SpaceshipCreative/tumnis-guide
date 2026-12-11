"""Digest context-item project scoping regression test (#210)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from tumnis.modules.agents import digest as agents_digest
from tumnis.modules.integrations import api as integrations

NOW = datetime(2026, 3, 9, 12, 0, tzinfo=UTC)


@pytest.mark.req("FR-14.10", "R-28")
@pytest.mark.wp("P2-03")
async def test_issue_210_digest_entry_forwards_project_ids_for_context_hydration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-210-04
    `agents.digest._entry_out` forwards `project_ids` to `integrations.context_item_texts`
    so a project-limited caller never hydrates text for a context item outside its scope.
    """
    project_a = uuid.uuid4()
    item_b_id = uuid.uuid4()
    seen_project_ids: list[frozenset[uuid.UUID] | None] = []

    async def spy_texts(
        _s: Any,
        _ids: list[uuid.UUID],
        *,
        project_ids: frozenset[uuid.UUID] | None = None,
    ) -> list[integrations.ContextItemText]:
        seen_project_ids.append(project_ids)
        return []

    monkeypatch.setattr(integrations, "context_item_texts", spy_texts)
    digest_row: Any = {
        "id": uuid.uuid4(),
        "event_id": uuid.uuid4(),
        "kind": "context_linked",
        "scope": "project",
        "project_id": project_a,
        "task_id": uuid.uuid4(),
        "occurred_at": NOW,
        "data": {"context_item_id": str(item_b_id)},
    }
    entry = await agents_digest._entry_out(
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        digest_row,
        project_ids=frozenset({project_a}),
    )
    assert seen_project_ids == [frozenset({project_a})]
    assert entry.text is None
