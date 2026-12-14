"""Inbox Zero imports on the tenant database, with scripted MCP replies."""

from __future__ import annotations

from datetime import timedelta
from importlib import import_module
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest

from tumnis.modules.integrations import api
from tumnis.modules.integrations.tests.integration._connections import (
    poll_authorize_url,
    rows,
    run_sync,
    wait_for,
    wired,
)

if TYPE_CHECKING:
    from dbos import DBOS, DBOSClient

    from tests._auth import SessionClient
    from tests._pg import DbUrls
    from tests.fixtures import WorkspaceHandle
    from tumnis.core.clock import FixedClock
    from tumnis.modules.integrations.adapters.fake_oauth import FakeOAuthServer

pytestmark = [
    pytest.mark.integration,
    pytest.mark.enable_socket,
    pytest.mark.wp("P3-03"),
    pytest.mark.req("FR-14.3"),
]
EXTRA = {"server_url": "https://mail.example.org/mcp", "mailbox": "me@example.com"}


async def ready(workspace: WorkspaceHandle, clock: FixedClock) -> tuple[UUID, Any]:
    made = await api.create_connection(
        workspace.ctx,
        "inbox_zero",
        api.ConnectionSettings(extra=EXTRA),
        account_label="Work",
        now=clock.now(),
    )
    await api.set_connection_status(workspace.ctx, made.id, "ok")
    return made.id, import_module(
        "tumnis.modules.integrations.adapters.fake_inbox_zero"
    ).InboxZeroFake(clock=clock)


def queue(fake: Any, mid: str = "m1", sender: str = "Jo <jo@example.org>") -> None:
    hit = {"threadId": "t", "messageId": mid}
    fake.script(
        "search_inbox", {"emailAccount": fake.account, "messages": [hit, hit], "hasMore": False}
    )
    fake.script(
        "read_thread",
        {
            "emailAccount": fake.account,
            "threadId": "t",
            "messages": [
                {
                    **hit,
                    "from": sender,
                    "to": "me@example.com",
                    "date": "2026-03-09T11:55:00Z",
                    "subject": "Quote",
                    "content": "Review this",
                }
            ],
        },
    )


@pytest.mark.xfail(strict=True, reason="spec:P3-03")
async def test_resync_never_duplicates(
    db: DbUrls,
    workspace: WorkspaceHandle,
    dbos: DBOS,
    clock: FixedClock,
    session_client: SessionClient,
) -> None:
    """T-P3-03-04"""
    cid, fake = await ready(workspace, clock)
    client = session_client
    await client.post(
        "/v1/projects",
        json={
            "name": "Launch",
            "links": [
                {"kind": "domain", "value": "example.org"},
                {"kind": "person", "value": "me@example.com"},
            ],
        },
    )
    with wired(clock, sources={"inbox_zero": fake}):
        for _ in range(3):
            queue(fake)
            assert await run_sync(workspace.id, cid) == {"status": "ok"}
            [mail] = (await client.get("/v1/messages")).json()["items"]
            if not mail["is_read"]:
                await client.post(f"/v1/messages/{mail['id']}/read", json={"is_read": True})
        queue(fake, "out", "me@example.com")
        await run_sync(workspace.id, cid)
    assert len(rows(db, "select id from threads")) == 1
    assert len(rows(db, "select id from messages")) == 2
    assert (await client.get("/v1/messages/unread-count")).json() == {"count": 0}
    assert [name for name, _ in fake.calls].count("read_thread") == 4


@pytest.mark.req("SAF-1")
@pytest.mark.xfail(strict=True, reason="spec:P3-03")
async def test_all_items_tainted_with_source_email(
    db: DbUrls, workspace: WorkspaceHandle, dbos: DBOS, clock: FixedClock
) -> None:
    """T-P3-03-03"""
    cid, fake = await ready(workspace, clock)
    queue(fake)
    with wired(clock, sources={"inbox_zero": fake}):
        await run_sync(workspace.id, cid)
    for table in ("threads", "messages"):
        assert rows(db, f"SELECT tainted,source FROM {table}") == [  # noqa: S608
            {"tainted": True, "source": "email:inbox_zero"}
        ]


@pytest.mark.xfail(strict=True, reason="spec:P3-03")
async def test_forward_cursor_overlap_catches_late_arrivals(
    db: DbUrls, workspace: WorkspaceHandle, dbos: DBOS, clock: FixedClock
) -> None:
    """T-P3-03-07"""
    cid, fake = await ready(workspace, clock)
    with wired(clock, sources={"inbox_zero": fake}):
        queue(fake)
        await run_sync(workspace.id, cid)
        start = clock.now() - timedelta(minutes=15)
        clock.advance(timedelta(minutes=5))
        queue(fake, "late")
        await run_sync(workspace.id, cid)
    searches = [args for name, args in fake.calls if name == "search_inbox"]
    assert f"after:{int(start.timestamp())}" in searches[-1]["query"]
    assert rows(db, "select external_id from messages order by external_id") == [
        {"external_id": "box:late"},
        {"external_id": "box:m1"},
    ]


@pytest.mark.xfail(strict=True, reason="spec:P3-03")
async def test_deleted_thread_is_tombstoned_on_reconcile(
    db: DbUrls, workspace: WorkspaceHandle, dbos: DBOS, clock: FixedClock
) -> None:
    """T-P3-03-05
    Only a confirmed thread tombstone, never an omitted search hit, removes its messages.
    """
    cid, fake = await ready(workspace, clock)
    queue(fake)
    with wired(clock, sources={"inbox_zero": fake}):
        await run_sync(workspace.id, cid)
        await run_sync(workspace.id, cid)
    assert len(rows(db, "select id from messages where deleted_at is null")) == 1
    await api.ingest_page(
        workspace.ctx,
        cid,
        fake,
        api.SyncPage(items=[], deleted=["box:t"], next_cursor=None, has_more=False),
    )
    assert not rows(db, "select id from messages where deleted_at is null")
    assert not rows(db, "select id from threads where deleted_at is null")


@pytest.mark.req("FR-14.9", "FR-14.4")
@pytest.mark.xfail(strict=True, reason="spec:P3-03")
async def test_read_only_oauth_and_manual_first_sync(
    session_client: SessionClient,
    workspace: WorkspaceHandle,
    dbos_client: DBOSClient,
    oauth_server: FakeOAuthServer,
    clock: FixedClock,
) -> None:
    """T-P3-03-16"""
    oauth_server.scopes = ("mcp:read", "offline_access", "mcp:send", "mcp:write")
    client = session_client
    settings = {"extra": dict(EXTRA, server_url=oauth_server.issuer + "/mcp")}
    made = await client.post(
        "/v1/connections",
        json={"provider": "inbox_zero", "account_label": "Work", "settings": settings},
    )
    assert made.status_code == 201
    cid = made.json()["id"]
    base = "/v1/connections/" + cid
    started = await client.post(base + "/oauth/start")
    url = await poll_authorize_url(client, cid)
    query = parse_qs(urlsplit(url).query)
    assert query["resource"] == [oauth_server.issuer + "/mcp"]
    assert set(query["scope"][0].split()) == {"mcp:read", "offline_access"}
    assert next(iter(oauth_server.clients.values())).scope == "mcp:read offline_access"
    code = oauth_server.approve(url, code="fake")
    accepted = await client.get(
        "/v1/connections/oauth/callback", params={"state": query["state"][0], "code": code}
    )
    assert accepted.status_code == 302
    assert await wait_for(dbos_client, started.json()["workflow_id"]) == "SUCCESS"
    assert (await client.get(base)).json()["status"] == "ok"
    assert UUID(cid) not in await api.due_connections(
        workspace.ctx, now=clock.now() + timedelta(days=3)
    )


@pytest.mark.req("FR-14.4", "SEC-9")
@pytest.mark.xfail(strict=True, reason="spec:P3-03")
async def test_mailbox_and_server_are_explicit_and_immutable(session_client: SessionClient) -> None:
    """T-P3-03-17"""
    client = session_client
    base = "/v1/connections"
    body = {"provider": "inbox_zero", "account_label": "Work"}
    for bad in (
        "http://mail.example.org",
        "https://me@mail.example.org",
        "https://mail.example.org/mcp?key=no",
        "https://mail.example.org/other",
    ):
        rejected = await client.post(
            base, json={**body, "settings": {"extra": dict(EXTRA, server_url=bad)}}
        )
        assert rejected.status_code == 422
        assert rejected.json()["code"] == "invalid_inbox_zero"
    created = await client.post(
        base,
        json={
            **body,
            "settings": {
                "extra": dict(
                    EXTRA, server_url="https://mail.example.org", mailbox="ME@example.com"
                )
            },
        },
    )
    assert created.status_code == 201
    row = created.json()
    assert row["settings"]["extra"] == EXTRA
    patch = await client.patch(
        base + "/" + row["id"],
        json={
            "version": row["version"],
            "settings": {"extra": dict(EXTRA, server_url="https://other.example.org/mcp")},
        },
    )
    assert patch.status_code == 422
    assert (await client.get(base + "/" + row["id"])).json()["settings"]["extra"] == EXTRA
