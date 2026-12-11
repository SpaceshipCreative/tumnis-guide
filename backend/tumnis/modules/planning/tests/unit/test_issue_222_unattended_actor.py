"""Unattended overnight dispatch requests runs under the queueing user's actor (#222)."""

from __future__ import annotations

import contextlib
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from tumnis.core.tenancy import WorkspaceContext
from tumnis.core.types import SYSTEM_ACTOR, ActorRef
from tumnis.modules.agents import api as agents
from tumnis.modules.planning import api
from tumnis.modules.projects import api as projects
from tumnis.modules.tasks import api as tasks

NOW = datetime(2026, 3, 9, 23, 0, tzinfo=UTC)


@pytest.mark.req("FR-4.5", "FR-3.2")
@pytest.mark.wp("P4-04")
async def test_issue_222_unattended_start_requests_run_as_queueing_human(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-222-01
    When a human queued a task for unattended running (`queued_by="user:..."`),
    `_start_or_refuse` requests the run under `act_as(s, queued_by)` so `runs.created_by`
    is the human and `prepare_run` moves the task to `in_progress` (and later `in_review`).
    """
    ws_id = uuid.uuid4()
    project_id = uuid.uuid4()
    task_id = uuid.uuid4()
    human = ActorRef(f"user:{uuid.uuid4()}")
    ctx = WorkspaceContext(ws_id, SYSTEM_ACTOR)

    queued = tasks.QueuedTask(
        task_id=task_id,
        project_id=project_id,
        title="Overnight refactor",
        label=tasks.Label.AI,
        status=tasks.Status.TODAY,
        tainted=False,
        has_acceptance_criteria=True,
        queued_at=NOW - timedelta(hours=1),
        queued_by=str(human),
        may_run_unattended=True,
    )

    seen_actors: list[ActorRef] = []

    class FakeSession:
        @contextlib.asynccontextmanager
        async def begin_nested(self) -> Any:
            yield

        async def execute(self, _stmt: Any) -> Any:
            return None

    @contextlib.asynccontextmanager
    async def fake_tenant_session(_ctx: WorkspaceContext) -> Any:
        yield FakeSession()

    @contextlib.asynccontextmanager
    async def spy_act_as(_s: Any, actor: ActorRef) -> Any:
        seen_actors.append(actor)
        yield WorkspaceContext(ws_id, actor)

    async def fake_release_at(_s: Any, end: datetime, _tz: ZoneInfo) -> datetime:
        return end

    async def fake_pause(_s: Any, _pid: uuid.UUID) -> str:
        return "running"

    async def fake_policy(_s: Any, _pid: uuid.UUID) -> Any:
        return SimpleNamespace(max_run_minutes=30)

    async def fake_lock(_s: Any, _tid: uuid.UUID) -> tasks.QueuedTask:
        return queued

    async def fake_consume(_s: Any, _tid: uuid.UUID) -> bool:
        return True

    request_ctxs: list[WorkspaceContext | None] = []

    async def spy_request_run(
        _tid: uuid.UUID,
        _kind: agents.RunKind,
        *,
        unattended: bool = False,
        ctx: WorkspaceContext | None = None,
        session: Any = None,
        now: datetime | None = None,
    ) -> uuid.UUID:
        del unattended, session, now
        request_ctxs.append(ctx)
        return uuid.uuid4()

    monkeypatch.setattr(api, "tenant_session", fake_tenant_session)
    monkeypatch.setattr(api, "act_as", spy_act_as)
    monkeypatch.setattr(api, "_release_at", fake_release_at)
    monkeypatch.setattr(agents, "pause_state_for", fake_pause)
    monkeypatch.setattr(projects, "get_policy", fake_policy)
    monkeypatch.setattr(tasks, "lock_unattended_task", fake_lock, raising=False)
    monkeypatch.setattr(tasks, "consume_unattended", fake_consume)
    monkeypatch.setattr(agents, "request_run", spy_request_run)

    outcome = await api._start_or_refuse(
        ctx,
        queued,
        (NOW - timedelta(hours=1), NOW + timedelta(hours=6)),
        ZoneInfo("UTC"),
        NOW,
    )
    assert outcome == "started"
    assert seen_actors == [human]
    assert len(request_ctxs) == 1
    assert request_ctxs[0] is not None
    assert request_ctxs[0].actor == human
