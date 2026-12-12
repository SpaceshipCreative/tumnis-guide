"""Runner WS health_report binding: only the runner (and workspace/profile) a health_check
was dispatched to may answer it (#55)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4, uuid5

import pytest

from tumnis.core.clock import FixedClock
from tumnis.core.tenancy import WorkspaceContext
from tumnis.core.types import ActorRef
from tumnis.modules.agents import api, ws
from tumnis.modules.agents.protocol import HealthReport

pytestmark = [pytest.mark.req("SEC-4", "FR-5.12"), pytest.mark.wp("P1-04")]

WS_A = UUID("01926f00-0000-7000-8000-000000000055")
RUNNER_A = UUID("01926f00-0000-7000-8000-000000000155")
RUNNER_B = UUID("01926f00-0000-7000-8000-000000000255")


class _RecordingClient:
    def __init__(self) -> None:
        self.sent: list[tuple[str, Any, str, str]] = []

    async def send_async(
        self, workflow_id: str, payload: Any, topic: str, idempotency_key: str
    ) -> None:
        self.sent.append((workflow_id, payload, topic, idempotency_key))


class _FakeHub:
    def __init__(self) -> None:
        self._client = _RecordingClient()

    def client(self) -> _RecordingClient:
        return self._client


class _FakeSession:
    def __init__(self, result: Any) -> None:
        self._result = result
        self.statements: list[Any] = []

    async def scalar(self, stmt: Any) -> Any:
        self.statements.append(stmt)
        return self._result


def _report(clock: FixedClock, request_id: UUID, profile: str = "acme-site") -> HealthReport:
    return HealthReport(
        message_id=uuid4(),
        correlation_id=f"req:{request_id}",
        sent_at=clock.now(),
        request_id=request_id,
        profile=profile,
        profile_exists=True,
        reachable=True,
        authenticated=True,
        hermes_version="1.0.0",
    )


def _session_for(clock: FixedClock, runner_id: UUID, hub: _FakeHub) -> ws._RunnerSocket:
    fake_ws: Any = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(clock=clock)))
    ctx = WorkspaceContext(workspace_id=WS_A, actor=ActorRef(f"device:{runner_id}"))
    waiter: Any = SimpleNamespace()
    return ws._RunnerSocket(fake_ws, ctx, runner_id, hub, waiter)  # type: ignore[arg-type]


async def test_issue_55_health_report_bound_to_dispatched_runner_and_profile(
    clock: FixedClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A health_report for a request not sent to this runner (or naming a different profile)
    is dropped without signaling DBOS; a report from the dispatched runner with matching
    profile is forwarded."""
    request_id = uuid4()
    report = _report(clock, request_id, profile="acme-site")

    # 1. Wrong runner / other workspace: UPDATE runner_messages returns None -> dropped.
    hub_wrong = _FakeHub()
    fake_db_wrong = _FakeSession(None)

    @asynccontextmanager
    async def _ts_wrong(_ctx: WorkspaceContext) -> AsyncIterator[_FakeSession]:
        yield fake_db_wrong

    monkeypatch.setattr(ws, "tenant_session", _ts_wrong)
    await _session_for(clock, RUNNER_B, hub_wrong)._health_report(report)
    assert hub_wrong._client.sent == []
    assert len(fake_db_wrong.statements) == 1
    compiled = fake_db_wrong.statements[0].compile()
    params = set(compiled.params.values())
    assert uuid5(request_id, "health_check") in params
    assert RUNNER_B in params
    assert "out" in params
    assert "health_check" in params

    # 2. Same runner, but forged profile name != dispatched payload["profile"] -> dropped.
    hub_mismatch = _FakeHub()
    fake_db_mismatch = _FakeSession({"profile": "other-profile"})

    @asynccontextmanager
    async def _ts_mismatch(_ctx: WorkspaceContext) -> AsyncIterator[_FakeSession]:
        yield fake_db_mismatch

    monkeypatch.setattr(ws, "tenant_session", _ts_mismatch)
    await _session_for(clock, RUNNER_A, hub_mismatch)._health_report(report)
    assert hub_mismatch._client.sent == []

    # 3. Matching runner + matching profile -> forwarded to the health workflow.
    hub_ok = _FakeHub()
    fake_db_ok = _FakeSession({"profile": "acme-site"})

    @asynccontextmanager
    async def _ts_ok(_ctx: WorkspaceContext) -> AsyncIterator[_FakeSession]:
        yield fake_db_ok

    monkeypatch.setattr(ws, "tenant_session", _ts_ok)
    await _session_for(clock, RUNNER_A, hub_ok)._health_report(report)
    assert len(hub_ok._client.sent) == 1
    wf_id, _payload, topic, key = hub_ok._client.sent[0]
    assert wf_id == api.health_workflow_id(request_id)
    assert topic == api.HEALTH_TOPIC
    assert key == str(report.message_id)
