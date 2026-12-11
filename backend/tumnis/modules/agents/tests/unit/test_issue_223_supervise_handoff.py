"""Post-deploy `supervise_run` handoff for daemon results, sweep, and reconciliation (#223)."""

from __future__ import annotations

import contextlib
import inspect
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from dbos import DBOS

from tumnis.core.clock import FixedClock
from tumnis.core.tenancy import WorkspaceContext
from tumnis.core.types import ActorRef
from tumnis.modules.agents import api, protocol, workflows, ws

NOW = datetime(2026, 3, 9, 12, 0, tzinfo=UTC)


@pytest.mark.req("REL-3")
@pytest.mark.wp("P2-05")
def test_issue_223_is_dispatched_workflow_recognizes_supervise_run() -> None:
    """T-ISSUE-223-01
    `api.is_dispatched_workflow` matches both the original `dispatch_run` workflow ID
    (`<run_id>`) and post-deploy `supervise_run` IDs (`supervise:<run_id>:<version>`),
    while rejecting `run_skill` and other runs' IDs.
    """
    run_id = uuid.uuid4()
    other_id = uuid.uuid4()
    assert api.is_dispatched_workflow(run_id, str(run_id)) is True
    assert api.is_dispatched_workflow(run_id, f"supervise:{run_id}:v2") is True
    assert api.is_dispatched_workflow(run_id, f"supervise:{other_id}:v2") is False
    assert api.is_dispatched_workflow(run_id, f"skill:{run_id}") is False
    assert api.is_dispatched_workflow(run_id, None) is False


@pytest.mark.req("REL-3")
@pytest.mark.wp("P2-05")
async def test_issue_223_ws_result_routes_supervised_run_to_dispatched_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-223-02
    When a daemon sends a `Result` for a run handed off to `supervise_run`
    (`workflow_id="supervise:<run_id>:<version>"`), `_RunnerConn._result` routes it
    through `_dispatched_run_result` (which calls `api.accept_result`) instead of sending
    to `run_topic` where `supervise_run` does not listen.
    """
    ws_id = uuid.uuid4()
    runner_id = uuid.uuid4()
    run_id = uuid.uuid4()
    sup_wf = f"supervise:{run_id}:v2"
    routed: list[uuid.UUID] = []
    sent_topics: list[str] = []

    class FakeSession:
        def __init__(self) -> None:
            self.calls = 0

        async def scalar(self, _stmt: Any) -> Any:
            return uuid.uuid4()

        async def execute(self, _stmt: Any, _params: Any = None) -> Any:
            self.calls += 1
            if self.calls == 1:
                return SimpleNamespace(
                    first=lambda: SimpleNamespace(status="running", workflow_id=sup_wf)
                )
            return SimpleNamespace()

    @contextlib.asynccontextmanager
    async def fake_tenant_session(_ctx: Any) -> Any:
        yield FakeSession()

    class FakeClient:
        async def send_async(self, wf_id: str, *_args: Any) -> None:
            sent_topics.append(wf_id)

    hub = SimpleNamespace(client=FakeClient)
    fake_ws = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(clock=FixedClock(NOW))))
    conn = ws._RunnerSocket(
        fake_ws,  # type: ignore[arg-type]
        WorkspaceContext(ws_id, ActorRef(f"device:{runner_id}")),
        runner_id,
        hub,  # type: ignore[arg-type]
        SimpleNamespace(),  # type: ignore[arg-type]
    )

    async def spy_dispatched(_s: Any, msg: Any) -> None:
        routed.append(msg.run_id)

    monkeypatch.setattr(ws, "tenant_session", fake_tenant_session)
    monkeypatch.setattr(conn, "_dispatched_run_result", spy_dispatched)

    msg = protocol.ResultV2(
        message_id=uuid.uuid4(),
        correlation_id=f"run:{run_id}",
        sent_at=NOW,
        run_id=run_id,
        status="succeeded",
        exit_code=0,
        output_json={"outcome": "done", "summary": "Finished after deploy"},
        text="Finished after deploy",
        duration_ms=1200,
    )
    acked = await conn._result(msg)
    assert acked is True
    assert routed == [run_id]
    assert sent_topics == []


@pytest.mark.req("REL-3")
@pytest.mark.wp("P2-05")
async def test_issue_223_reconcile_runs_maps_supervised_workflow_id_to_run_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-223-03
    `reconcile_runs` queries DBOS by each active run's actual `workflow_id` (including
    `supervise:<run_id>:<version>`) and passes the `run_id` UUID (not the workflow string)
    to `fail_orphan_step`.
    """
    ws_id = str(uuid.uuid4())
    run_id = str(uuid.uuid4())
    sup_wf = f"supervise:{run_id}:v2"
    queried_wfs: list[list[str]] = []
    failed_runs: list[tuple[str, str, str]] = []

    async def fake_list_workspaces() -> list[str]:
        return [ws_id]

    async def fake_active_runs(_ws: str) -> list[tuple[str, str]]:
        return [(run_id, sup_wf)]

    async def fake_list_workflows(
        *, workflow_ids: list[str], **_kwargs: Any
    ) -> list[SimpleNamespace]:
        queried_wfs.append(list(workflow_ids))
        return [SimpleNamespace(workflow_id=sup_wf, status="ERROR")]

    async def spy_fail_orphan(ws_arg: str, rid: str, reason: str) -> bool:
        failed_runs.append((ws_arg, rid, reason))
        return True

    monkeypatch.setattr(workflows, "list_workspaces_step", fake_list_workspaces)
    monkeypatch.setattr(workflows, "active_dispatch_runs_step", fake_active_runs)
    monkeypatch.setattr(DBOS, "list_workflows_async", fake_list_workflows)
    monkeypatch.setattr(workflows, "fail_orphan_step", spy_fail_orphan)

    ended = await inspect.unwrap(workflows.reconcile_runs)(NOW, None)
    assert queried_wfs == [[sup_wf]]
    assert failed_runs == [(ws_id, run_id, "workflow_error")]
    assert ended == [run_id]
