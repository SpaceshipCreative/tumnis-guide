"""Auto-labeling a task as AI clears `estimate_minutes` to satisfy `ck_tasks_ai_estimate` (#225)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from tumnis.modules.tasks import api
from tumnis.modules.tasks.rules import Label

NOW = datetime(2026, 3, 9, 12, 0, tzinfo=UTC)


@pytest.mark.req("FR-4.1", "R-09")
@pytest.mark.wp("P1-07")
async def test_issue_225_set_ai_label_clears_estimate_minutes_for_ai_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-225-01
    When `set_ai_label` assigns `Label.AI` to a task that already carries `estimate_minutes`,
    the UPDATE clears `estimate_minutes = None` (satisfying `ck_tasks_ai_estimate`), includes
    `estimate_minutes` in the change event, and records the prior estimate for undo.
    """
    task_id = uuid.uuid4()
    decision_id = uuid.uuid4()
    update_params: list[dict[str, Any]] = []
    changed_fields_seen: list[list[str]] = []
    recorded_changes: list[tuple[dict[str, Any], dict[str, Any]]] = []

    row: dict[str, Any] = {
        "id": task_id,
        "title": "Generate weekly report",
        "label": None,
        "label_source": None,
        "label_reason": None,
        "label_confidence": None,
        "label_decision_id": None,
        "label_suggestion": None,
        "estimate_minutes": 45,
    }

    async def fake_row(_s: Any, _tid: uuid.UUID, *, lock: bool = False) -> dict[str, Any]:
        del lock
        return row

    class FakeSession:
        async def execute(self, stmt: Any) -> Any:
            params = dict(stmt.compile().params)
            update_params.append(params)
            updated_row = {**row, **params}

            class _Res:
                def mappings(self) -> Any:
                    return self

                def first(self) -> dict[str, Any]:
                    return updated_row

            return _Res()

    async def spy_changed(_s: Any, _updated: Any, fields: list[str], _now: datetime | None) -> None:
        changed_fields_seen.append(list(fields))

    async def spy_record_change(
        _s: Any,
        _actor: Any,
        _tid: uuid.UUID,
        before: dict[str, Any],
        after: dict[str, Any],
    ) -> uuid.UUID:
        recorded_changes.append((before, after))
        return uuid.uuid4()

    monkeypatch.setattr(api, "_row", fake_row)
    monkeypatch.setattr(api, "_changed", spy_changed)
    monkeypatch.setattr(api, "record_change", spy_record_change)

    change_id = await api.set_ai_label(
        FakeSession(),  # type: ignore[arg-type]
        task_id,
        label=Label.AI,
        source="jev",
        reason="Fully automatable",
        confidence=0.95,
        decision_id=decision_id,
        now=NOW,
    )
    assert change_id is not None
    assert "estimate_minutes" in update_params[0]
    assert update_params[0]["estimate_minutes"] is None
    assert "estimate_minutes" in changed_fields_seen[0]
    assert recorded_changes[0][0]["estimate_minutes"] == 45
    assert recorded_changes[0][1]["estimate_minutes"] is None
