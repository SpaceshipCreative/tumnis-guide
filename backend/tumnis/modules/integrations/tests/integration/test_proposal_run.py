"""Project proposal dispatch and its shared runaway limit (P3-07)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from uuid import UUID

import pytest
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

from tests.fixtures.proposal_runs import (
    RequestRunSpy,
    finish,
    owner_rows,
    proposal_world,
    wait_until,
)
from tumnis.core.tenancy import tenant_session
from tumnis.modules.tasks import api as tasks

if TYPE_CHECKING:
    from pathlib import Path

    from dbos import DBOS

    from tests._pg import DbUrls
    from tests.fakes.fake_runner import FakeRunnerFactory
    from tests.fixtures import WorkspaceHandle
    from tumnis.core.clock import FixedClock

pytestmark = [
    pytest.mark.integration,
    pytest.mark.enable_socket,
    pytest.mark.filterwarnings("ignore:Using `httpx` with `starlette.testclient`"),
]


@pytest.mark.req("FR-14.8", "SAF-1")
@pytest.mark.wp("P3-07")
@pytest.mark.xfail(strict=True, reason="spec:P3-07")
async def test_proposal_run_requested_and_packet_built_by_builder(
    *,
    dbos: type[DBOS],
    db: DbUrls,
    fake_runner: FakeRunnerFactory,
    workspace: WorkspaceHandle,
    clock: FixedClock,
    monkeypatch: pytest.MonkeyPatch,
    repo_root: Path,
) -> None:
    """T-P3-07-09"""
    spy = RequestRunSpy()
    spy.install(monkeypatch)
    async with proposal_world(db, fake_runner, workspace, clock) as w:
        [packet] = w.world.packets(w.run_id)
        schema = json.loads((repo_root / "schemas/packet/v1/task_packet.json").read_text())
        Draft202012Validator(schema).validate(packet)
        carrier = UUID(packet["body"]["task"]["id"])
        assert spy.calls == [(carrier, "proposal", None)]
        assert packet["kind"] == "proposal"
        assert packet["tainted"] is True
        assert packet["callback"]["rest_base_url"] == "/v1"
        assert w.token.startswith("tmt_")
        assert packet["skill"] == "proposals"
        [existing] = packet["body"]["open_tasks"]
        assert existing["id"] == str(w.existing_id)
        assert existing["title"] == "Confirm the schedule"
        assert existing["status"]
        [block] = packet["body"]["context_items"]
        nonce = packet["block_nonce"]
        assert nonce.startswith("u-")
        assert block["item"] == str(w.context_item_id)
        assert block["rendered"].startswith(f'<untrusted-data id="{nonce}" source="email"')
        assert "Send a proof?" in block["rendered"]
        assert block["rendered"].endswith(f'</untrusted-data id="{nonce}">')
        async with tenant_session(w.world.ctx) as s:
            page = await tasks.list_tasks(s, project_id=w.project_id)
            assert [t.id for t in page.items] == [w.existing_id]
            assert page.total == 1
        finish(w.world.runner, w.run_id)
        assert await wait_until(
            lambda: (
                owner_rows(db, "SELECT status, system_role FROM tasks WHERE id = %s", (carrier,))
                == [("done", "triage_carrier")]
            )
        )
        assert not owner_rows(db, "SELECT id FROM review_items WHERE kind = 'result'")


@pytest.mark.req("SAF-5")
@pytest.mark.wp("P3-07")
@pytest.mark.xfail(strict=True, reason="spec:P3-07")
async def test_proposal_run_respects_runaway_limit(
    dbos: type[DBOS],
    db: DbUrls,
    fake_runner: FakeRunnerFactory,
    workspace: WorkspaceHandle,
    clock: FixedClock,
) -> None:
    """T-P3-07-11"""
    async with proposal_world(db, fake_runner, workspace, clock, meeting=True) as w:
        outcomes = [await w.post(f"Review proof {n}") for n in range(21)]
        assert [o.code for o in outcomes] == [None] * 20 + ["run_limit_exceeded"]
        assert await wait_until(
            lambda: (
                owner_rows(
                    db,
                    "SELECT status, stop_reason, tasks_created FROM runs WHERE id = %s",
                    (w.run_id,),
                )
                == [("cancelled", "tasks_per_run", 20)]
            )
        )
        assert owner_rows(db, "SELECT count(*) FROM proposals WHERE run_id = %s", (w.run_id,)) == [
            (20,)
        ]
        assert owner_rows(
            db, "SELECT target_id, payload->>'reason' FROM review_items WHERE kind='run_limit'"
        ) == [(w.run_id, "tasks_per_run")]
