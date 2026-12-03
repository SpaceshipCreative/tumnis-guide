"""Moving a task to Inbox (`project_id=None`) clears `search_index.project_id` (#215, R-28)."""

from __future__ import annotations

import re
from uuid import uuid4

import pytest

from tumnis.core.clock import FixedClock
from tumnis.core.events import EventEnvelope
from tumnis.core.types import SYSTEM_ACTOR
from tumnis.modules.search import api

pytestmark = [pytest.mark.req("FR-3.9", "SEC-4"), pytest.mark.wp("P0-20")]


def test_issue_215_upsert_clears_project_id_when_task_moves_to_inbox(clock: FixedClock) -> None:
    """`search_index` upsert must assign `EXCLUDED.project_id` directly (not COALESCE with
    the old `si.project_id`) so moving a task to Inbox clears the old project binding, and
    `_task_change` must honor an explicit `doc.project_id = None`."""
    sql = re.sub(r"\s+", " ", api._UPSERT.text)
    assert "COALESCE(EXCLUDED.project_id" not in sql
    assert (
        "WHEN CAST(:project_id_set AS boolean) THEN EXCLUDED.project_id ELSE si.project_id" in sql
    )

    old_project_id = uuid4()
    envelope = EventEnvelope(
        event_id=uuid4(),
        workspace_id=uuid4(),
        name="task.updated",
        schema_version=1,
        occurred_at=clock.now(),
        actor=SYSTEM_ACTOR,
        payload={
            "schema_version": 1,
            "task_id": str(uuid4()),
            "project_id": str(old_project_id),
            "doc": {
                "title": "Moved to Inbox",
                "body": "",
                "deleted": False,
                "project_id": None,
                "updated_at": clock.now().isoformat(),
            },
        },
    )
    change = api.change_for(envelope)
    assert change is not None
    assert change.project_id is None
    assert change.project_id_set is True

    # An event omitting project_id altogether preserves the existing project binding.
    partial = EventEnvelope(
        event_id=uuid4(),
        workspace_id=uuid4(),
        name="task.updated",
        schema_version=1,
        occurred_at=clock.now(),
        actor=SYSTEM_ACTOR,
        payload={
            "schema_version": 1,
            "task_id": str(uuid4()),
            "doc": {"title": "Partial", "body": "", "deleted": False},
        },
    )
    partial_change = api.change_for(partial)
    assert partial_change is not None
    assert partial_change.project_id_set is False
