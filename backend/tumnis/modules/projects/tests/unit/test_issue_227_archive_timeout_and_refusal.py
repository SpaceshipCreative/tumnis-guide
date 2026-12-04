"""Project archive queue timeout and runner refusal handling (#227)."""

from __future__ import annotations

import inspect
import uuid
from typing import Any

import pytest
from dbos import DBOS

from tumnis.modules.projects import workflows


@pytest.mark.req("FR-5.10", "REL-3")
@pytest.mark.wp("P2-18")
async def test_issue_227_answer_bounds_wait_when_runner_reply_never_arrives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-227-01
    When a delivered archive/restore command cannot be withdrawn (`withdraw_step` returns
    False) and the runner never replies, `_answer` returns `None` after `max_slices`
    instead of looping forever and deadlocking the global concurrency-1 archive queue.
    """
    recv_calls = 0

    async def fake_recv(_topic: str, *, timeout_seconds: float) -> None:
        nonlocal recv_calls
        recv_calls += 1
        if recv_calls > 10:
            raise AssertionError("_answer looped without bound")

    async def fake_withdraw(*_args: Any) -> bool:
        return False  # command was already delivered to the runner

    monkeypatch.setattr(DBOS, "recv_async", fake_recv)
    monkeypatch.setattr(workflows, "withdraw_step", fake_withdraw)

    workflows.configure_waits(slice_s=0.01, max_slices=2)
    try:
        reply = await workflows._answer(str(uuid.uuid4()), "archive", "arch-1", "wf-1")
    finally:
        workflows.configure_waits()

    assert reply is None
    assert recv_calls == 2


@pytest.mark.req("FR-5.10", "REL-2")
@pytest.mark.wp("P2-18")
async def test_issue_227_archive_project_refuses_to_mark_archived_when_runner_refuses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-227-02
    When the runner refuses an archive (e.g. `active_run`) or times out, `archive_project`
    raises `ProfileNotArchived` and never calls `finish_archive_step` to mark the project
    `"archived"` while its Hermes profile remains live.
    """
    ws_id = str(uuid.uuid4())
    project_id = str(uuid.uuid4())
    actor = f"user:{uuid.uuid4()}"
    finished_called: list[str] = []
    aborted_called: list[str] = []

    async def fake_begin(_ws: str, _pid: str) -> bool:
        return True

    async def fake_send(_ws: str, _pid: str, _wf: str) -> str:
        return "arch-refused"

    async def fake_answer(*_args: Any) -> dict[str, Any]:
        return {"archive_id": "arch-refused", "error_code": "active_run"}

    async def fake_store(_ws: str, _pid: str, _done: dict[str, Any]) -> bool:
        return False

    async def spy_finish(_ws: str, pid: str, _actor: str) -> bool:
        finished_called.append(pid)
        return True

    async def spy_abort(_ws: str, pid: str, _actor: str) -> bool:
        aborted_called.append(pid)
        return True

    async def fake_run_logs(_ws: str, _pid: str) -> bool:
        return False

    async def noop(*_args: Any) -> None:
        return None

    monkeypatch.setattr(workflows, "begin_archive_step", fake_begin)
    monkeypatch.setattr(workflows, "send_archive_step", fake_send)
    monkeypatch.setattr(workflows, "_answer", fake_answer)
    monkeypatch.setattr(workflows, "store_archive_step", fake_store)
    monkeypatch.setattr(workflows, "run_logs_step", fake_run_logs)
    monkeypatch.setattr(workflows, "excerpts_step", noop)
    monkeypatch.setattr(workflows, "folder_step", noop)
    monkeypatch.setattr(workflows, "finish_archive_step", spy_finish)
    monkeypatch.setattr(workflows, "abort_archive_step", spy_abort, raising=False)
    monkeypatch.setattr(DBOS, "workflow_id", "wf-archive-refused", raising=False)

    with pytest.raises(RuntimeError, match="did not complete"):
        await inspect.unwrap(workflows.archive_project)(ws_id, project_id, actor)
    assert finished_called == []
    assert aborted_called == [project_id]
