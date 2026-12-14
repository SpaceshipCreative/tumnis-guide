"""Discord sync through the session API and the same DBOS workflow as email."""

from __future__ import annotations

from datetime import timedelta
from importlib import import_module
from typing import TYPE_CHECKING, Any
from uuid import UUID

import pytest

from tumnis.core.tenancy import tenant_session
from tumnis.modules.integrations import api
from tumnis.modules.integrations.tests.integration._connections import (
    advancing_sleep,
    rows,
    run_sync,
    text_of,
    wired,
)

if TYPE_CHECKING:
    from dbos import DBOS

    from tests._auth import SessionClient
    from tests._pg import DbUrls
    from tests.fixtures import WorkspaceHandle
    from tumnis.core.clock import FixedClock


pytestmark = [
    pytest.mark.integration,
    pytest.mark.enable_socket,
    pytest.mark.wp("P3-05"),
    pytest.mark.req("Integrations: Chat", "FR-14.3"),
]
CHANNEL = "111111111111111111"
SERVER = "222222222222222222"
THREAD = "333333333333333333"
MID = "444444444444444444"
PRIVATE = "777777777777777777"
HISTORY = f"/channels/{CHANNEL}/messages"
REPLIES = f"/channels/{THREAD}/messages"
URL = "/v1/connections"
ADAPTER = "tumnis.modules.integrations.adapters.chat_discord"
CREATE = {
    "provider": "discord",
    "account_label": "Studio",
    "consent_acknowledged": True,
    "bot_token": "synthetic-discord-secret",
    "settings": {"extra": {"guild_id": SERVER}},
}


async def create(client: SessionClient) -> UUID:
    r = await client.post(URL, json=CREATE)
    assert r.status_code == 201
    return UUID(r.json()["id"])


async def select_channels(client: SessionClient, cid: UUID, *channels: str) -> None:
    url = f"{URL}/{cid}"
    obj = (await client.get(url)).json()
    patch = {"version": obj["version"], "settings": {**obj["settings"], "allowlist": channels}}
    assert (await client.patch(url, json=patch)).status_code == 200


def msg(channel: str = CHANNEL, mid: str = MID, content: str = "First draft") -> dict[str, Any]:
    return {
        "channel_id": channel,
        "id": mid,
        "timestamp": "2026-03-09T11:59:00Z",
        "type": 0,
        "content": content,
        "author": {"id": "555555555555555555", "username": "jo"},
    }


@pytest.mark.req("FR-14.4", "SEC-3")
async def test_private_bot_credential_rotation_and_disconnect(
    session_client: SessionClient, workspace: WorkspaceHandle, db: DbUrls
) -> None:
    """T-P3-05-13"""
    client = session_client
    [provider] = [
        p for p in (await client.get(URL + "/providers")).json() if p["provider"] == "discord"
    ]
    assert provider["auth"] == "bot_token"
    assert provider["kind"] == "chat"
    assert provider["backfill_cap_days"] == 30
    assert provider["consent_notice"]
    cid = await create(client)
    url = f"{URL}/{cid}"
    before = (await client.get(url)).json()
    assert before["status"] == "ok"
    assert before["settings"]["allowlist"] == []
    assert (await client.post(url + "/oauth/start")).status_code == 422
    secret = "synthetic-rotated"
    patch = {"bot_token": secret, "version": before["version"]}
    after = await client.patch(url, json=patch)
    assert after.status_code == 200
    assert after.json()["version"] > before["version"]
    stale = await client.patch(url, json=patch)
    assert stale.status_code == 409
    assert await api.get_credentials(workspace.ctx, cid) == {"bot_token": secret}
    stored = b"".join(
        text_of(row)
        for row in rows(db, "select * from connections") + rows(db, "select * from audit_log")
    )
    for token in (secret, str(CREATE["bot_token"])):
        assert token.encode() not in stored
        assert token not in str(before) + after.text + stale.text
    assert rows(db, "select 1 from audit_log where action='connector.connected'")
    assert (await client.request("DELETE", url, json={"reason": "Finished"})).status_code == 204
    assert await api.get_credentials(workspace.ctx, cid) is None
    assert await create(client) != cid


async def test_channel_metadata_is_server_owned_and_no_unverified_defaults(
    session_client: SessionClient,
) -> None:
    """T-P3-05-14"""
    client = session_client
    for update in (
        {"bot_token": None},
        {"bot_token": "bad\r\nheader"},
        {"consent_acknowledged": False},
        {"settings": {"extra": {"guild_id": "studio"}}},
        {"settings": {"extra": {"guild_id": SERVER, "bot_token": "leak"}}},
        {"settings": {"extra": {"guild_id": SERVER}, "allowlist": [CHANNEL]}},
    ):
        assert (await client.post(URL, json={**CREATE, **update})).status_code == 422
    cid = await create(client)
    assert (await client.post(URL, json=CREATE)).status_code == 409
    url = f"{URL}/{cid}"
    current = (await client.get(url)).json()
    for change in (
        {"allowlist": ["general"]},
        {"extra": {"guild_id": PRIVATE}},
        {
            "extra": {
                "guild_id": SERVER,
                "conversations": [{"id": CHANNEL, "name": "x", "kind": "channel"}],
            }
        },
        {"backfill_days": 31},
    ):
        r = await client.patch(
            url, json={"settings": {**current["settings"], **change}, "version": current["version"]}
        )
        assert r.status_code == 422


async def test_discovery_reads_metadata_only(
    session_client: SessionClient,
    workspace: WorkspaceHandle,
    dbos: DBOS,
    db: DbUrls,
    clock: FixedClock,
) -> None:
    """T-P3-05-15"""
    cid = await create(session_client)
    fake = import_module(ADAPTER).DiscordFake(clock=clock)
    with wired(clock, sources={"discord": fake}):
        assert await run_sync(workspace.id, cid) == {"status": "ok"}
    current = await api.get_connection(workspace.ctx, cid)
    assert current.settings.extra["conversations"] == [
        {"id": CHANNEL, "name": "studio", "kind": "channel"}
    ]
    assert not current.settings.allowlist
    assert all("/messages" not in path for path, _ in fake.calls)
    assert not rows(db, "select 1 from raw_payloads")


async def test_non_allowlisted_items_dropped_before_storage(
    session_client: SessionClient,
    workspace: WorkspaceHandle,
    dbos: DBOS,
    db: DbUrls,
    clock: FixedClock,
) -> None:
    """T-P3-05-02"""
    cid = await create(session_client)
    await select_channels(session_client, cid, CHANNEL)
    fake = import_module(ADAPTER).DiscordFake(clock=clock)
    fake.script(
        HISTORY,
        [msg(PRIVATE, str(int(MID) + n), "private") for n in (5, 4)]
        + [msg(mid=str(int(MID) + n)) for n in (3, 2, 1)],
    )
    with wired(clock, sources={"discord": fake}):
        assert await run_sync(workspace.id, cid) == {"status": "ok"}
    for query in ("select * from messages", "select * from threads", "select * from raw_payloads"):
        stored = rows(db, query)
        assert len(stored) == 3
        assert all(
            b"private" not in text_of(row) and PRIVATE.encode() not in text_of(row)
            for row in stored
        )
    assert not rows(db, "select 1 from people")


async def test_removing_channel_from_allowlist_stops_ingest(
    session_client: SessionClient,
    workspace: WorkspaceHandle,
    dbos: DBOS,
    db: DbUrls,
    clock: FixedClock,
) -> None:
    """T-P3-05-07"""
    cid = await create(session_client)
    await select_channels(session_client, cid, CHANNEL)
    fake = import_module(ADAPTER).DiscordFake(clock=clock)
    with wired(clock, sources={"discord": fake}):
        fake.script(HISTORY, [msg()])
        assert await run_sync(workspace.id, cid) == {"status": "ok"}
        await select_channels(session_client, cid)
        fake.calls.clear()
        fake.script(HISTORY, [msg(mid=str(int(MID) + 1))])
        assert await run_sync(workspace.id, cid) == {"status": "ok"}
        assert all("/messages" not in path for path, _ in fake.calls)
    assert len(rows(db, "select 1 from messages where deleted_at is null")) == 1
    assert len(rows(db, "select 1 from raw_payloads")) == 1


async def test_cursor_per_channel_and_thread_followup(
    session_client: SessionClient,
    workspace: WorkspaceHandle,
    dbos: DBOS,
    db: DbUrls,
    clock: FixedClock,
) -> None:
    """T-P3-05-04"""
    cid = await create(session_client)
    await select_channels(session_client, cid, CHANNEL)
    fake = import_module(ADAPTER).DiscordFake(clock=clock)
    fake.script(
        f"/guilds/{SERVER}/threads/active",
        {
            "threads": [
                {
                    "id": THREAD,
                    "type": 11,
                    "name": "Design",
                    "parent_id": CHANNEL,
                    "thread_metadata": {"create_timestamp": "2026-03-09T11:30:00Z"},
                }
            ]
        },
    )
    fake.script(HISTORY, [msg()])
    with wired(clock, sources={"discord": fake}):
        for age in (0, 2, 8):
            clock.advance(timedelta(days=age))
            fake.calls.clear()
            if age:
                fake.script(HISTORY, [msg()])
            fake.script(REPLIES, [msg(THREAD, str(int(MID) + 1))])
            assert await run_sync(workspace.id, cid) == {"status": "ok"}
            assert any(path == REPLIES for path, _ in fake.calls) == (age < 7)
    cursor, _ = await api.sync_position(workspace.ctx, cid, api.DEFAULT_SCOPE)
    assert cursor
    assert CHANNEL in cursor["channels"]
    assert len(rows(db, "select 1 from messages")) == 2


async def test_edit_updates_and_delete_tombstones(
    session_client: SessionClient,
    workspace: WorkspaceHandle,
    dbos: DBOS,
    db: DbUrls,
    clock: FixedClock,
) -> None:
    """T-P3-05-05"""
    cid = await create(session_client)
    await select_channels(session_client, cid, CHANNEL)
    fake = import_module(ADAPTER).DiscordFake(clock=clock)
    with wired(clock, sources={"discord": fake}):
        fake.script(HISTORY, [msg()])
        assert await run_sync(workspace.id, cid) == {"status": "ok"}
        [before] = rows(db, "select id from messages")
        fake.script(
            HISTORY, [{**msg(content="Revised"), "edited_timestamp": "2026-03-09T11:59:30Z"}]
        )
        assert await run_sync(workspace.id, cid) == {"status": "ok"}
        assert rows(db, "select id,body_text from messages") == [{**before, "body_text": "Revised"}]
        fake.script(HISTORY, [])
        fake.script(f"{HISTORY}/{MID}", {"code": 10008})
        assert await run_sync(workspace.id, cid) == {"status": "ok"}
    assert not rows(db, "select 1 from messages where deleted_at is null")
    assert not rows(db, "select 1 from threads where deleted_at is null")


async def test_revocation_before_persistence_discards_inflight_page(
    session_client: SessionClient, workspace: WorkspaceHandle, db: DbUrls, clock: FixedClock
) -> None:
    """T-P3-05-16"""
    cid = await create(session_client)
    await select_channels(session_client, cid, CHANNEL)
    current = await api.get_connection(workspace.ctx, cid)
    fake = import_module(ADAPTER).DiscordFake(clock=clock, settings=current.settings)
    fake.script(HISTORY, [msg()])
    page = await fake.sync(
        {"schema_version": 1, "scope": api.DEFAULT_SCOPE, "since": "2026-03-01T00:00:00Z"}
    )
    assert len(page.items) == 1
    await select_channels(session_client, cid)
    async with tenant_session(workspace.ctx) as s:
        result = await api.persist_page(
            workspace.ctx,
            cid,
            fake,
            page,
            scope=api.DEFAULT_SCOPE,
            page_no=1,
            at=clock.now(),
            session=s,
        )
        assert not result.item_ids
    assert not rows(db, "select 1 from messages")
    assert not rows(db, "select 1 from raw_payloads")


async def test_retry_after_is_a_floor_and_revoked_access_requires_replacement(
    session_client: SessionClient, workspace: WorkspaceHandle, dbos: DBOS, clock: FixedClock
) -> None:
    """T-P3-05-17"""
    from tumnis.core.adapters.errors import AdapterUnavailable  # noqa: PLC0415

    cid = await create(session_client)
    fake = import_module(ADAPTER).DiscordFake(clock=clock)
    with wired(clock, sources={"discord": fake}):
        fake.script("/users/@me", AdapterUnavailable("discord", "read", "busy", retry_after_s=1200))
        assert await run_sync(workspace.id, cid) == {"status": "degraded"}
        current = await api.get_connection(workspace.ctx, cid)
        assert current.next_sync_at is not None
        assert current.next_sync_at >= clock.now() + timedelta(seconds=1200)
        clock.advance(timedelta(minutes=21))
        fake.script("/users/@me", api.ReauthRequired("discord", "revoked"))
        assert await run_sync(workspace.id, cid) == {"status": "auth_required"}
        current = await api.get_connection(workspace.ctx, cid)
        assert current.next_sync_at is None
        assert (
            await session_client.patch(
                f"{URL}/{cid}", json={"version": current.version, "bot_token": "synthetic-new"}
            )
        ).json()["status"] == "ok"


async def test_deleting_discord_root_keeps_live_replies_accessible(
    session_client: SessionClient,
    workspace: WorkspaceHandle,
    dbos: DBOS,
    db: DbUrls,
    clock: FixedClock,
) -> None:
    """T-P3-05-23
    A public thread's ID equals the original message's ID. Deleting one leaves
    the conversation visible as long as there are still replies.
    """
    cid = await create(session_client)
    await select_channels(session_client, cid, CHANNEL)
    fake = import_module(ADAPTER).DiscordFake(clock=clock)
    fake.script(
        f"/guilds/{SERVER}/threads/active",
        {
            "threads": [
                {
                    "type": 11,
                    "parent_id": CHANNEL,
                    "id": THREAD,
                    "name": "Proofs",
                    "thread_metadata": {"create_timestamp": "2026-03-09T11:00:00Z"},
                }
            ]
        },
    )
    fake.script(HISTORY, [msg(mid=THREAD)])
    fake.script(REPLIES, [msg(THREAD)])
    with wired(clock, sources={"discord": fake}, sleep=advancing_sleep(clock)):
        assert await run_sync(workspace.id, cid) == {"status": "ok"}
        fake.script(HISTORY, [])
        fake.script(f"{HISTORY}/{THREAD}", {"code": 10008})
        fake.script(REPLIES, [msg(THREAD)])
        assert await run_sync(workspace.id, cid) == {"status": "ok"}
        assert rows(
            db,
            "select m.external_id from messages m join threads t on t.id=m.thread_id "
            "where m.deleted_at is null and t.deleted_at is null",
        ) == [{"external_id": f"{SERVER}:{MID}"}]
        fake.script(HISTORY, [])
        fake.script(REPLIES, [])
        fake.script(f"{REPLIES}/{MID}", {"code": 10008})
        assert await run_sync(workspace.id, cid) == {"status": "ok"}
    assert not rows(db, "select 1 from threads where deleted_at is null")


async def test_channel_selection_does_not_keep_an_empty_discovery_prompt(
    session_client: SessionClient, workspace: WorkspaceHandle, dbos: DBOS, clock: FixedClock
) -> None:
    """T-P3-05-24"""
    cid = await create(session_client)
    with wired(clock):
        assert await run_sync(workspace.id, cid) == {"status": "ok"}
    await select_channels(session_client, cid, CHANNEL)
    current = await api.get_connection(workspace.ctx, cid)
    assert current.settings.allowlist == [CHANNEL]
    assert current.status_detail is None
