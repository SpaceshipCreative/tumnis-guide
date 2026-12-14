from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.fixtures.proposals import meeting

if TYPE_CHECKING:
    from tests._auth import SessionClient
    from tests.fixtures import WorkspaceHandle
    from tumnis.core.clock import FixedClock

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket, pytest.mark.wp("P3-07")]


@pytest.mark.req("FR-6.2")
@pytest.mark.xfail(strict=True, reason="spec:P3-07")
async def test_shown_and_decided_times_feed_capture_metric(
    workspace: WorkspaceHandle, clock: FixedClock, session_client: SessionClient
) -> None:
    """T-P3-07-18"""
    m = await meeting(workspace, clock)
    for count, seconds, expected in ((1, 12, 12), (3, 20, 8)):
        for i in range(count):
            await m.queue(f"Action {count} / {i}")
        items = await m.items()
        shown = await session_client.post(
            "/v1/review/shown", json={"ids": [str(i.id) for i in items]}
        )
        assert shown.status_code == 200
        clock.advance(seconds=seconds)
        if count == 1:
            [item] = items
            result = await session_client.post(
                f"/v1/review/{item.id}/decide", json={"action": "accept", "version": item.version}
            )
        else:
            result = await session_client.post(
                "/v1/review/bulk", json={"source_key": m.source, "action": "accept"}
            )
        assert result.status_code == 200
        summary = await session_client.get(
            "/v1/metrics/summary", params={"from": "2026-03-09", "to": "2026-03-09"}
        )
        assert summary.json()["human_seconds_per_captured_task"] == expected
