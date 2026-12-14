from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.fixtures.proposals import meeting

if TYPE_CHECKING:
    from tests.fixtures import MasterKeyFile, WorkerKillerFactory, WorkspaceHandle
    from tumnis.core.clock import FixedClock

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket, pytest.mark.wp("P3-07")]


@pytest.mark.req("REL-2")
@pytest.mark.xfail(strict=True, reason="spec:P3-07")
async def test_retried_run_does_not_double_post(
    workspace: WorkspaceHandle,
    clock: FixedClock,
    worker_killer: WorkerKillerFactory,
    master_key_file: MasterKeyFile,
) -> None:
    """T-P3-07-10"""
    m = await meeting(workspace, clock)
    titles = ["Send agreement", "Call client"]
    first = [await m.post(title) for title in titles]
    killer = worker_killer("proposal.review_committed", events=0)
    assert await killer.run_until_killed() == 137, killer.log_tail()
    assert [r["id"] for r in first] == [(await m.post(title))["id"] for title in titles]
    await killer.restart_and_drain()
    assert sorted(p.title for p in await m.proposals()) == sorted(titles)
    assert sorted(i.payload["title"] for i in await m.items()) == sorted(titles)
