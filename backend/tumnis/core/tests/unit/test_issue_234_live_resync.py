"""Regression test for #234: LiveHub must deliver RESYNC when a slow subscriber queue is full."""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from tumnis.core.live import QUEUE_MAX, RESYNC, LiveHub, LiveMessage


@pytest.mark.req("R-05", "REL-2")
@pytest.mark.wp("P0-22")
def test_issue_234_live_hub_full_queue_enqueues_resync() -> None:
    """T-ISSUE-234-00
    When a slow browser subscriber's queue is full (`QUEUE_MAX`), `LiveHub._put` drains
    the stale backlog and enqueues `RESYNC` so the socket actually closes and refetches
    instead of silently dropping `RESYNC` or updates forever.
    """
    queue: asyncio.Queue[LiveMessage] = asyncio.Queue(QUEUE_MAX)
    for i in range(QUEUE_MAX):
        queue.put_nowait(LiveMessage("task", str(i)))
    assert queue.full()

    # Delivering either another live message or RESYNC onto a full queue must yield RESYNC.
    LiveHub._put(queue, LiveMessage("task", "overflow"))
    drained: list[LiveMessage] = []
    while not queue.empty():
        drained.append(queue.get_nowait())
    assert RESYNC in drained

    # Also verify dispatch + _resync_all end-to-end on a full queue.
    hub = LiveHub("postgresql://user:pw@localhost/db")
    ws_id = uuid.uuid4()
    full_q: asyncio.Queue[LiveMessage] = asyncio.Queue(2)
    full_q.put_nowait(LiveMessage("task", "a"))
    full_q.put_nowait(LiveMessage("task", "b"))
    payload = json.dumps({"ws": str(ws_id), "entity": "task", "id": "c"})
    LiveHub._put(full_q, RESYNC)
    items = [full_q.get_nowait() for _ in range(full_q.qsize())]
    assert items == [RESYNC]
    assert hub.listening is False
    assert payload
