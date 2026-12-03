"""Unattended dispatch TOCTOU taint recheck regression test (#214)."""

from __future__ import annotations

import contextlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from tumnis.core.tenancy import WorkspaceContext
from tumnis.core.types import ActorRef
from tumnis.modules.agents import api as agents
from tumnis.modules.planning import api
from tumnis.modules.tasks import api as tasks

NOW = datetime(2026, 3, 9, 23, 0, tzinfo=UTC)


@pytest.mark.req("SAF-1", "FR-4.5")
@pytest.mark.wp("P2-08")
async def test_issue_214_start_or_refuse_rechecks_locked_task_taint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-214-06
    If a task becomes tainted after `unattended_queue` listed it, `_start_or_refuse`
    locks and re-reads the row (`lock_unattended_task`) and refuses it instead of
    dispatching an unattended run.
    """
    ws_id = uuid.uuid4()
    project_id = uuid.uuid4()
    task_id = uuid.uuid4()
    ctx = WorkspaceContext(ws_id, ActorRef("system:unattended"))

    stale_clean = tasks.QueuedTask(
        task_id=task_id,
        project_id=project_id,
        title="Overnight task",
        label=tasks.Label.AI,
        status=tasks.Status.TODAY,
        tainted=False,
        has_acceptance_criteria=True,
        queued_at=NOW - timedelta(hours=1),
        may_run_unattended=True,
    )
    locked_tainted = stale_clean.model_copy(
        update={"tainted": True, "may_run_unattended": False}
    )

    refused_codes: list[str] = []
    dispatched: list[uuid.UUID] = []

    @contextlib.asynccontextmanager
    async def fake_tenant_session(_ctx: WorkspaceContext) -> Any:
        yield object()

    async def fake_lock(_s: Any, _tid: uuid.UUID) -> tasks.QueuedTask:
        return locked_tainted

    async def fake_release_at(_s: Any, end: datetime, _tz: ZoneInfo) -> datetime:
        return end

    async def fake_pause(_s: Any, _pid: uuid.UUID) -> str:
        return "running"

    async def spy_refuse(
        _s: Any,
        _task: tasks.QueuedTask,
        refusal: str,
        _reason: str,
        _bounds: tuple[datetime, datetime],
        _release_at: datetime,
    ) -> None:
        refused_codes.append(refusal)

    async def spy_request_run(*_args: Any, **_kwargs: Any) -> uuid.UUID:
        dispatched.append(task_id)
        return uuid.uuid4()

    monkeypatch.setattr(api, "tenant_session", fake_tenant_session)
    monkeypatch.setattr(tasks, "lock_unattended_task", fake_lock)
    monkeypatch.setattr(api, "_release_at", fake_release_at)
    monkeypatch.setattr(agents, "pause_state_for", fake_pause)
    monkeypatch.setattr(api, "_refuse", spy_refuse)
    monkeypatch.setattr(agents, "request_run", spy_request_run)

    outcome = await api._start_or_refuse(
        ctx,
        stale_clean,
        (NOW - timedelta(hours=1), NOW + timedelta(hours=6)),
        ZoneInfo("UTC"),
        NOW,
    )
    assert outcome == "refused"
    assert refused_codes == ["tainted"]
    assert dispatched == []
