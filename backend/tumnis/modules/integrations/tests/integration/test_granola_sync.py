"""Granola meeting notes through Tumnis's normal sync path, with no live account required."""

from __future__ import annotations

from datetime import timedelta
from importlib import import_module
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest

from tumnis.modules.integrations.tests.integration._connections import (
    rows,
    run_sync,
    wait_for,
    wired,
)
from tumnis.modules.integrations.tests.integration._integrations import new_connection

if TYPE_CHECKING:
    from dbos import DBOS, DBOSClient

    from tests._pg import DbUrls
    from tests.fixtures import MasterKeyFile, WorkerKillerFactory, WorkspaceHandle
    from tumnis.core.clock import FixedClock

pytestmark = [
    pytest.mark.integration,
    pytest.mark.enable_socket,
    pytest.mark.req("Integrations: Granola", "FR-14.4"),
    pytest.mark.wp("P3-04"),
]


async def _connected(workspace: WorkspaceHandle, clock: FixedClock) -> UUID:
    from tumnis.modules.integrations import api  # noqa: PLC0415

    made = await api.create_connection(
        workspace.ctx,
        "granola",
        api.ConnectionSettings(),
        account_label="Team",
        consent_acknowledged=True,
        now=clock.now(),
    )
    await api.set_connection_status(workspace.ctx, made.id, "ok")
    return made.id


def _granola(clock: FixedClock, *results: list[dict[str, Any]]) -> Any:
    fake = import_module("tumnis.modules.integrations.adapters.fake_granola").GranolaFake(
        clock=clock
    )
    fake.script(*results)
    return fake


def _note(body: str) -> dict[str, Any]:
    return {
        "id": "review",
        "title": "Review",
        "start_at": "2026-03-09T11:30:00Z",
        "end_at": "2026-03-09T12:00:00Z",
        "attendees": ["jo@example.org"],
        "summary": body,
    }


@pytest.mark.req("FR-14.3")
@pytest.mark.xfail(strict=True, reason="spec:P3-04")
async def test_edited_note_updates_in_place(
    db: DbUrls, workspace: WorkspaceHandle, dbos: DBOS, clock: FixedClock
) -> None:
    """T-P3-04-12"""
    source = _granola(clock, [_note("First")], [_note("## Action items\n- Update quote")])
    conn = await _connected(workspace, clock)
    with wired(clock, sources={"granola": source}):
        assert await run_sync(workspace.id, conn) == {"status": "ok"}
        [first] = rows(db, "SELECT id,tainted,body_text FROM notes")
        assert first["tainted"]
        assert first["body_text"] == "First"
        clock.advance(timedelta(minutes=5))
        assert await run_sync(workspace.id, conn) == {"status": "ok"}
    [updated] = rows(db, "SELECT id,action_items FROM notes")
    assert updated == {"id": first["id"], "action_items": ["Update quote"]}


@pytest.mark.xfail(strict=True, reason="spec:P3-04")
async def test_basic_plan_never_calls_paid_tools(clock: FixedClock) -> None:
    """T-P3-04-09"""
    from tumnis.core.adapters.errors import AdapterUnavailable  # noqa: PLC0415
    from tumnis.modules.integrations.adapters.mcp_client import TOOL_ALLOWLISTS  # noqa: PLC0415

    source = _granola(
        clock, [_note("Paper"), dict(_note("Old"), id="past", start_at="2025-01-02T12:00:00Z")]
    )
    page = await source.sync({"since": "2025-12-09T12:00:00Z"})
    assert [i.external_id for i in page.items] == ["review"]
    assert TOOL_ALLOWLISTS["granola"] == {"get_account_info", "list_meetings", "get_meetings"}
    assert [name for name, _ in source.calls] == [
        "get_account_info",
        "list_meetings",
        "get_meetings",
    ]
    assert page.next_cursor["since"] == "2026-03-08T11:30:00+00:00"
    source.workspace = "another-workspace"
    with pytest.raises(AdapterUnavailable):
        await source.sync(page.next_cursor)
    assert source.calls[-1][0] == "get_account_info"


@pytest.mark.xfail(strict=True, reason="spec:P3-04")
async def test_periodic_poll_catches_unscheduled_notes(
    db: DbUrls, workspace: WorkspaceHandle, dbos: DBOS, clock: FixedClock
) -> None:
    """T-P3-04-07"""
    from tumnis.modules.integrations import api  # noqa: PLC0415

    conn = await _connected(workspace, clock)
    source = _granola(clock, [], [_note("Unscheduled")])
    with wired(clock, sources={"granola": source}):
        await run_sync(workspace.id, conn)
        clock.advance(timedelta(minutes=29))
        assert conn not in await api.due_connections(workspace.ctx, now=clock.now())
        clock.advance(timedelta(minutes=1))
        assert conn in await api.due_connections(workspace.ctx, now=clock.now())
        await run_sync(workspace.id, conn)
    assert rows(db, "SELECT body_text,event_id FROM notes") == [
        {"body_text": "Unscheduled", "event_id": None}
    ]


async def _calendar(db: DbUrls, workspace: WorkspaceHandle, clock: FixedClock) -> tuple[UUID, UUID]:
    from tumnis.modules.calendar import api  # noqa: PLC0415

    cal = new_connection(db, workspace.id, kind="calendar")
    end = clock.now()
    start = end - timedelta(minutes=30)
    await api.upsert_events(
        workspace.ctx,
        cal,
        [
            api.EventRecord(
                external_id="weekly",
                start_at=start,
                end_at=end,
                attendees=["jo@example.org"],
                fetched_at=end,
            )
        ],
    )
    [event] = await api.events_between(workspace.ctx, start, end)
    return cal, event.id


@pytest.mark.xfail(strict=True, reason="spec:P3-04")
async def test_note_pulled_after_meeting_end(
    db: DbUrls,
    workspace: WorkspaceHandle,
    dbos_client: DBOSClient,
    clock: FixedClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-P3-04-06"""
    from tumnis.core.events import EventEnvelope  # noqa: PLC0415

    await _connected(workspace, clock)
    cal, event = await _calendar(db, workspace, clock)
    source = _granola(clock, [], [_note("Late")])
    end = clock.now()
    trigger = EventEnvelope(
        event_id=uuid4(),
        workspace_id=workspace.id,
        name="calendar.synced",
        schema_version=1,
        actor="system",
        occurred_at=end,
        payload={
            "connection_id": str(cal),
            "window": {"start": (end - timedelta(hours=1)).isoformat(), "end": end.isoformat()},
        },
    )
    with wired(clock, sources={"granola": source}):
        workflows = import_module("tumnis.modules.integrations.workflows")
        monkeypatch.setattr(workflows, "GRANOLA_OFFSETS", (1, 2, 4, 8))
        await import_module("tumnis.modules.integrations.events").schedule_granola(trigger)
        assert await wait_for(dbos_client, f"granola:{event}") == "SUCCESS"
    assert [name for name, _ in source.calls].count("list_meetings") == 2
    assert rows(db, "SELECT event_id,body_text FROM notes") == [
        {"event_id": event, "body_text": "Late"}
    ]


@pytest.mark.req("REL-3")
@pytest.mark.xfail(strict=True, reason="spec:P3-04")
async def test_post_meeting_resumes_after_kill(
    app_db: DbUrls,
    workspace: WorkspaceHandle,
    clock: FixedClock,
    worker_killer: WorkerKillerFactory,
    master_key_file: MasterKeyFile,
) -> None:
    """T-P3-04-13"""
    await _connected(workspace, clock)
    _, event = await _calendar(app_db, workspace, clock)
    job = f"granola:{event}"
    killer = worker_killer("granola.before_pull", events=0)
    code = await killer.enqueue_until_killed(
        queue_name="sync",
        workflow_name="granola_after_meeting",
        workflow_id=job,
        args=(str(workspace.id), str(event), clock.now().isoformat(), [0]),
    )
    assert code == 137, killer.log_tail()
    assert await killer.restart_until_done(job) == "SUCCESS", killer.log_tail()
    assert len(rows(app_db, "SELECT * FROM sync_state WHERE page_no=1")) == 1
