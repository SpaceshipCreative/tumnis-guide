"""The Discord REST port is read-only, even with a bot permitted to post."""

from importlib import import_module
from typing import Any

import httpx
import pytest

from tumnis.core.adapters.errors import AdapterRejected, AdapterUnavailable
from tumnis.core.clock import FixedClock
from tumnis.modules.integrations.api import ReauthRequired
from tumnis.modules.integrations.rules import ConnectionSettings

pytestmark = [pytest.mark.wp("P3-05"), pytest.mark.req("Integrations: Chat")]
MODULE = "tumnis.modules.integrations.adapters.chat_discord"
PARENT = "111111111111111111"
GUILD = "222222222222222222"
THREAD = "333333333333333333"
AUTHOR = "555555555555555555"
DM = "777777777777777777"
HISTORY = f"/channels/{PARENT}/messages"
THREADS = f"/guilds/{GUILD}/threads/active"


async def public(host: str, port: int) -> list[str]:
    assert (host, port) == ("discord.com", 443)
    return ["203.0.113.10"]


def settings(*channels: str) -> ConnectionSettings:
    return ConnectionSettings(allowlist=list(channels), extra={"guild_id": GUILD})


def message(mid: int, channel: str = PARENT) -> dict[str, Any]:
    return {
        "id": str(444444444444444444 + mid),
        "channel_id": channel,
        "type": 0,
        "timestamp": "2026-03-09T11:00:00Z",
        "content": "Hello",
        "author": {"username": "jo", "id": AUTHOR},
    }


@pytest.mark.xfail(strict=True, reason="spec:P3-05")
async def test_client_has_no_write_methods() -> None:
    """T-P3-05-06"""
    discord = import_module(MODULE)
    sent = []
    waits = []

    async def wait() -> None:
        waits.append(True)

    def serve(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.headers["Authorization"] == "Bot synthetic"
        assert request.headers["Host"] == "discord.com"
        sent.append(request.url.path)
        return httpx.Response(200, json={"id": AUTHOR})

    reader = discord.DiscordClient(
        token="synthetic", resolver=public, wait=wait, transport=httpx.MockTransport(serve)
    )
    assert all(not hasattr(reader, op) for op in ("send", "post", "update", "delete", "put"))
    assert await reader.get("/users/@me") == {"id": AUTHOR}
    for path in ("/users/@me/guilds", "https://example.com/", HISTORY + "/../messages"):
        with pytest.raises(AdapterRejected):
            await reader.get(path)
    assert sent == ["/api/v10/users/@me"]
    assert waits == [True]


@pytest.mark.xfail(strict=True, reason="spec:P3-05")
async def test_permissions_and_retry_after_are_safe() -> None:
    """T-P3-05-12"""
    discord = import_module(MODULE)
    responses = [
        httpx.Response(401, json={"message": "private"}),
        httpx.Response(403, json={"message": "private"}),
        httpx.Response(429, json={"retry_after": 3.5}),
        httpx.Response(503, json={"message": "private"}),
        httpx.Response(404, json={"code": 10008, "message": "private"}),
        httpx.Response(404, json={"code": 10003, "message": "private"}),
    ]
    reader = discord.DiscordClient(
        token="synthetic",
        resolver=public,
        transport=httpx.MockTransport(lambda _: responses.pop(0)),
    )
    with pytest.raises(ReauthRequired):
        await reader.get("/users/@me")
    with pytest.raises(discord.DiscordResponseError) as denied:
        await reader.get(HISTORY)
    assert "private" not in str(denied.value)
    with pytest.raises(AdapterUnavailable) as busy:
        await reader.get(HISTORY)
    assert busy.value.retry_after_s == 3.5
    with pytest.raises(AdapterUnavailable):
        await reader.get(HISTORY)
    assert await reader.get(HISTORY + "/" + AUTHOR) == {"code": 10008}
    with pytest.raises(discord.DiscordResponseError):
        await reader.get(HISTORY + "/" + AUTHOR)
    assert not responses


@pytest.mark.xfail(strict=True, reason="spec:P3-05")
@pytest.mark.req("FR-14.3")
async def test_backfill_resumes_per_conversation_without_page_loss(clock: FixedClock) -> None:
    """T-P3-05-10"""
    discord = import_module(MODULE)
    source = discord.DiscordFake(settings=settings(PARENT), clock=clock)
    source.script(HISTORY, [message(index) for index in range(100, 0, -1)])
    source.script(HISTORY, [message(0)])
    start = {"schema_version": 1, "since": "2026-03-01T00:00:00Z", "scope": "all"}
    first = await source.sync(start)
    assert first.has_more
    assert len(first.items) == 100
    assert "Hello" not in str(first.next_cursor)
    second = await source.sync(first.next_cursor)
    assert not second.has_more
    assert [item.external_id for item in second.items] == [f"{GUILD}:{message(0)['id']}"]
    assert second.next_cursor["channels"][PARENT]["oldest"] == message(100)["id"]
    history = [params for path, params in source.calls if path == HISTORY]
    assert history[1]["before"] == message(1)["id"]


@pytest.mark.xfail(strict=True, reason="spec:P3-05")
@pytest.mark.req("FR-14.3")
async def test_private_unselected_and_forwarded_content_never_leaves_reader(
    clock: FixedClock,
) -> None:
    """T-P3-05-11"""
    discord = import_module(MODULE)
    source = discord.DiscordFake(settings=settings(PARENT), clock=clock)
    source.script(
        THREADS,
        {
            "threads": [
                {"id": THREAD, "parent_id": PARENT, "type": 12, "name": "hidden"},
                {"id": AUTHOR, "parent_id": DM, "type": 11, "name": "hidden"},
            ]
        },
    )
    source.script(
        HISTORY,
        [
            message(1)
            | {
                "referenced_message": {"content": "hidden"},
                "message_snapshots": [{"content": "hidden"}],
            },
            message(2, DM) | {"content": "hidden"},
            message(3) | {"author": {"id": "999999999999999999", "username": "self"}},
            message(4) | {"type": 7},
            message(5) | {"timestamp": "2025-01-01T01:00:00Z"},
        ],
    )
    page = await source.sync({"schema_version": 1, "since": "2026-03-07T12:00:00Z", "scope": "all"})
    assert not page.has_more
    assert [item.external_id for item in page.items] == [f"{GUILD}:{message(1)['id']}"]
    assert "hidden" not in page.model_dump_json()
    assert [path for path, _params in source.calls if path.endswith("/messages")] == [HISTORY]


@pytest.mark.xfail(strict=True, reason="spec:P3-05")
async def test_only_a_verified_bot_dm_can_import_outside_the_guild(clock: FixedClock) -> None:
    """T-P3-05-19"""
    discord = import_module(MODULE)
    source = discord.DiscordFake(settings=settings(DM), clock=clock)
    source.script(f"/channels/{DM}", {"id": DM, "type": 0, "guild_id": AUTHOR})
    with pytest.raises(discord.DiscordResponseError):
        await source.sync(None)
    assert not any(path.endswith("/messages") for path, _params in source.calls)
    source.script(f"/channels/{DM}", {"id": DM, "type": 1})
    source.script(f"/channels/{DM}/messages", [message(1, DM)])
    page = await source.sync(None)
    assert len(page.items) == 1
    assert page.items[0].payload["conversation_id"] == DM
    msg = source.map(page.items[0])[-1]
    assert msg.provider_url == f"https://discord.com/channels/@me/{DM}/{message(1)['id']}"
