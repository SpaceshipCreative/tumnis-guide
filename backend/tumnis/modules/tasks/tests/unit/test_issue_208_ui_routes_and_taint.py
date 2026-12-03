"""Session-only restriction for UI task mutations and PATCH caller taint propagation (#208)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from tumnis.core import agent_surface
from tumnis.core.agent_surface import Caller
from tumnis.core.clock import FixedClock
from tumnis.core.principal import Principal
from tumnis.core.routing import TumnisRoute
from tumnis.core.types import ActorRef
from tumnis.modules.tasks import api, router

NOW = datetime(2026, 3, 9, 12, 0, tzinfo=UTC)


def _route(method: str, path: str) -> TumnisRoute:
    matches = [
        route
        for route in router.router.routes
        if isinstance(route, TumnisRoute)
        and route.path == path
        and method in (route.methods or set())
    ]
    assert len(matches) == 1, (method, path)
    return matches[0]


@pytest.mark.req("SEC-2", "FR-14.10")
@pytest.mark.wp("P0-18")
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/tasks/{task_id}/move"),
        ("DELETE", "/tasks/{task_id}"),
        ("PUT", "/tasks/{task_id}/recurrence"),
        ("DELETE", "/tasks/{task_id}/recurrence"),
        ("PUT", "/projects/{project_id}/columns"),
    ],
)
def test_issue_208_ui_only_task_mutations_require_session(method: str, path: str) -> None:
    """T-ISSUE-208-01
    Non-surface UI mutations (move, trash, recurrence put/delete, columns put) require
    a human session (`auth="session"`), refusing API keys and task tokens.
    """
    assert _route(method, path).policy.auth == "session"


@pytest.mark.req("SAF-1", "FR-14.10")
@pytest.mark.wp("P2-08")
async def test_issue_208_patch_task_propagates_caller_taint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-208-02
    `PATCH /v1/tasks/{task_id}` resolves non-session callers and propagates `caller_tainted`
    monotonically onto the task row; a tainted key or tainted run taints a clean task, while
    a clean run or session leaves it clean.
    """
    ws_id = uuid.uuid4()
    task_id = uuid.uuid4()
    key_principal = Principal(
        kind="api_key",
        workspace_id=ws_id,
        subject_id=uuid.uuid4(),
        scopes=frozenset({"tasks:write"}),
    )
    clean_run_principal = Principal(
        kind="task_token",
        workspace_id=ws_id,
        subject_id=uuid.uuid4(),
        scopes=frozenset({"tasks:write"}),
    )

    seen_tainted: list[bool] = []

    async def fake_resolve(principal: Principal) -> Caller:
        if principal.kind == "api_key":
            return Caller(principal)  # key with no run => caller_tainted == True
        return Caller(principal, run_id=uuid.uuid4(), run_tainted=False)

    async def spy_update_task(
        _s: Any,
        _actor: ActorRef,
        _task_id: uuid.UUID,
        _body: api.TaskPatch,
        _version: int,
        *,
        now: datetime | None = None,
        tainted: bool = False,
    ) -> Any:
        del now
        seen_tainted.append(tainted)
        return SimpleNamespace(id=_task_id, tainted=tainted)

    monkeypatch.setattr(agent_surface, "resolve_caller", fake_resolve)
    monkeypatch.setattr(api, "update_task", spy_update_task)

    def _req(principal: Principal) -> Any:
        return SimpleNamespace(
            state=SimpleNamespace(principal=principal),
            app=SimpleNamespace(state=SimpleNamespace(clock=FixedClock(NOW))),
        )

    patch = api.TaskPatch(title="Edited", version=1)
    await router.update_task(task_id, patch, _req(key_principal), object())  # type: ignore[arg-type]
    await router.update_task(task_id, patch, _req(clean_run_principal), object())  # type: ignore[arg-type]
    assert seen_tainted == [True, False]


@pytest.mark.req("SAF-1")
@pytest.mark.wp("P2-08")
async def test_issue_208_api_update_task_raises_taint_monotonically(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-208-03
    `tasks.api.update_task(..., tainted=True)` sets `tainted=True` on a clean task, and
    `tainted=False` never lowers taint on an already-tainted task.
    """
    task_id = uuid.uuid4()
    actor = ActorRef(f"key:{uuid.uuid4()}")
    written_values: list[dict[str, Any]] = []

    async def _run_case(initial_tainted: bool, caller_tainted: bool) -> dict[str, Any]:
        written_values.clear()
        row: dict[str, Any] = {
            "id": task_id,
            "project_id": uuid.uuid4(),
            "parent_id": None,
            "title": "Clean task",
            "priority": "medium",
            "label": "ai",
            "estimate_minutes": None,
            "label_source": None,
            "label_suggestion": None,
            "label_decision_id": None,
            "first_action": None,
            "first_action_source": None,
            "tainted": initial_tainted,
            "version": 1,
        }

        async def fake_row(_s: Any, _tid: uuid.UUID) -> dict[str, Any]:
            return row

        async def fake_versioned(_s: Any, _tid: uuid.UUID, _ver: int, vals: dict[str, Any]) -> Any:
            written_values.append(dict(vals))
            return {**row, **vals, "version": 2}

        async def fake_changed(*_args: Any, **_kwargs: Any) -> None:
            return None

        async def fake_record(*_args: Any, **_kwargs: Any) -> uuid.UUID:
            return uuid.uuid4()

        monkeypatch.setattr(api, "_row", fake_row)
        monkeypatch.setattr(api, "_versioned", fake_versioned)
        monkeypatch.setattr(api, "_changed", fake_changed)
        monkeypatch.setattr(api, "_record", fake_record)
        monkeypatch.setattr(api, "_with_change", lambda u, _cid: u)

        await api.update_task(
            object(),  # type: ignore[arg-type]
            actor,
            task_id,
            api.TaskPatch(title="Edited", version=1),
            1,
            now=NOW,
            tainted=caller_tainted,
        )
        return written_values[0]

    raised = await _run_case(initial_tainted=False, caller_tainted=True)
    assert raised.get("tainted") is True

    kept = await _run_case(initial_tainted=True, caller_tainted=False)
    assert "tainted" not in kept
