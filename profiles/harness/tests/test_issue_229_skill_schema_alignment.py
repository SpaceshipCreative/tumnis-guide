"""Verify Hermes skill prompts and mock_mcp responses match live Tumnis MCP schemas (#229)."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness import mock_mcp

PROFILES = Path(__file__).resolve().parents[2]


@pytest.mark.req("Orchestrator contract", "FR-5.10")
@pytest.mark.wp("P2-12")
def test_issue_229_orchestrate_master_and_mock_match_live_mcp_schemas() -> None:
    """T-ISSUE-229-01
    `orchestrate-master/SKILL.md` creates tasks with `create_task` before calling
    `delegate_task` with `task_id`, checks `still_running` on `wait_for_task`, and
    `mock_mcp.seed_response` returns the live `DelegateOut` and `WaitOut` shapes.
    """
    skill = (PROFILES / "master/skills/orchestrate-master/SKILL.md").read_text(encoding="utf-8")
    assert "create_task" in skill
    assert "`task_id`" in skill
    assert "`still_running`" in skill
    assert "(`running`, `queued`)" not in skill

    delegated = mock_mcp.seed_response("delegate_task", {"task_id": "t-1"}, 1)
    assert "delegation_id" in delegated
    assert "project_id" in delegated
    assert "depth" in delegated
    assert "tainted" in delegated

    waited = mock_mcp.seed_response("wait_for_task", {"delegation_id": "d-1"}, 1)
    assert waited["run_status"] == "running"
    assert "task_status" in waited


@pytest.mark.req("SAF-1", "FR-13.2")
@pytest.mark.wp("P2-12")
def test_issue_229_gated_actions_and_project_digest_match_live_schemas() -> None:
    """T-ISSUE-229-02
    `gated-actions/SKILL.md` references the response field `id` (not `approval_id`) when
    polling `request_approval`, and `project-digest/SKILL.md` reads seeded `TUMNIS_PROJECT_ID`.
    """
    gated = (PROFILES / "project-template/skills/gated-actions/SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "answer's `id`" in gated
    assert "answer's\n     `approval_id`" not in gated
    assert "answer's `approval_id`" not in gated

    digest = (PROFILES / "project-template/skills/project-digest/SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "TUMNIS_PROJECT_ID" in digest
