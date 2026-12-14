"""Stateless Discord import. Persist only scoped work and a resumable position."""

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field

from tumnis.core.adapters.registry import Health
from tumnis.core.clock import Clock
from tumnis.modules.integrations import rules
from tumnis.modules.integrations.adapters.chat_discord.client import (
    ID,
    NAME,
    DiscordReader,
    DiscordResponseError,
)
from tumnis.modules.integrations.adapters.chat_discord.mapper import map_message
from tumnis.modules.integrations.api import Capability, ConnectorKind, DiscordPage, RawItem
from tumnis.modules.integrations.rules import ConnectionSettings

PAGE_SIZE = 100


class Target(BaseModel):
    """A selected conversation or one of its public threads."""

    conversation_id: str
    channel_id: str
    guild_id: str
    name: str


class Followup(BaseModel):
    name: str
    last_reply: datetime


class History(BaseModel):
    # The backfill limit applies when a channel is first selected. Moving that
    # boundary on subsequent polls would drop messages after a long outage.
    since: datetime
    # The last completed watermark must not advance until backfill catches up.
    oldest: str = "0"
    before: str | None = None
    last_visible_id: str = "0"
    newest: str = "0"
    recent: dict[str, str | None] = Field(default_factory=dict)
    open_threads: dict[str, Followup] = Field(default_factory=dict)


class Position(BaseModel):
    schema_version: int = 1
    scope: str = "all"
    since: datetime
    channels: dict[str, History] = Field(default_factory=dict)
    bot_id: str = ""
    pending: list[Target] = Field(default_factory=list)


def _snowflake(value: str) -> str:
    if not re.fullmatch(ID, value):
        raise ValueError("Invalid Discord id")
    return value


def _timestamp(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("A Discord timestamp needs a time zone")
    return stamp.astimezone(UTC)


def _thread_activity(row: dict[str, Any]) -> datetime:
    # A thread can be months old and still have a new reply. Discord snowflakes
    # encode the creation time in their high 42 bits (Discord API reference).
    last = row.get("last_message_id") or row["id"]
    latest = datetime(2015, 1, 1, tzinfo=UTC) + timedelta(milliseconds=int(_snowflake(last)) >> 22)
    created = row.get("thread_metadata", {}).get("create_timestamp")
    return max(_timestamp(created), latest) if created else latest


def _user(user: dict[str, Any]) -> dict[str, str]:
    return {"id": _snowflake(user["id"]), "username": _text(user["username"])}


def _text(value: str) -> str:
    if not isinstance(value, str) or "\0" in value:
        raise ValueError("Invalid Discord text")
    return value


def _item(row: dict[str, Any], target: Target, now: datetime) -> RawItem:
    return RawItem(
        external_id=f"{target.guild_id}:{row['id']}",
        record_type="message",
        fetched_at=now,
        payload={
            "id": row["id"],
            "channel_id": target.channel_id,
            "conversation_id": target.conversation_id,
            "guild_id": target.guild_id,
            "thread_id": target.channel_id if target.channel_id != target.conversation_id else None,
            "channel_name": target.name,
            "type": row["type"],
            "timestamp": _timestamp(row["timestamp"]).isoformat(),
            "edited_timestamp": (
                _timestamp(row["edited_timestamp"]).isoformat()
                if row.get("edited_timestamp")
                else None
            ),
            "content": _text(row["content"]),
            "author": _user(row["author"]),
            "mentions": [_user(person) for person in row.get("mentions", [])],
        },
    )


def _group_thread(history: History, items: list[RawItem], candidates: list[RawItem]) -> None:
    # A Discord thread may span many history pages. Emit its metadata once, beside
    # the latest reply. Older pages can reference that persisted thread by ID.
    for item in items:
        item.payload["thread_reference_only"] = True
    newest = items[-1].payload
    if int(newest["id"]) >= int(history.last_visible_id):
        history.last_visible_id = newest["id"]
        newest.pop("thread_reference_only")
        newest["thread_participants"] = sorted(
            {
                f"{author['username']} ({author['id']})"
                for author in (row.payload["author"] for row in candidates)
            }
        )


def _advance(pos: Position, history: History, ordered: list[dict[str, Any]]) -> None:
    if ordered:
        history.newest = str(max(int(history.newest), int(ordered[-1]["id"])))
    if (
        len(ordered) == PAGE_SIZE
        and int(ordered[0]["id"]) > int(history.oldest)
        and _timestamp(ordered[0]["timestamp"]) >= history.since
    ):
        if history.before and int(ordered[0]["id"]) >= int(history.before):
            raise ValueError("History page did not advance")
        history.before = ordered[0]["id"]
    else:
        history.before = None
        history.oldest = history.newest
        pos.pending.pop(0)


class Discord:
    provider = "discord"
    kind: ConnectorKind = "chat"
    capabilities: frozenset[Capability] = frozenset({"poll", "read"})
    map = staticmethod(map_message)

    def __init__(
        self, *, source: DiscordReader, settings: ConnectionSettings, clock: Clock
    ) -> None:
        self.source = source
        self.settings = settings
        self.clock = clock

    async def health(self) -> Health:
        await self.source.get("/users/@me")
        return "ok"

    async def _threads(self, guild: str, parents: set[str], pos: Position, now: datetime) -> None:
        # Guild text channels and announcements expose public reply chains.
        # Never inherit access into a private thread, even when this bot is a member.
        active = await self.source.get(f"/guilds/{guild}/threads/active")
        for row in active["threads"]:
            parent = row.get("parent_id")
            if (
                parent not in parents
                or row.get("type") not in (10, 11)
                or row.get("guild_id", guild) != guild
            ):
                continue
            tid = _snowflake(row["id"])
            history = pos.channels.setdefault(parent, History(since=pos.since))
            current = history.open_threads.get(tid)
            latest = _thread_activity(row)
            history.open_threads[tid] = Followup(
                name=_text(row["name"]),
                last_reply=max(latest, current.last_reply) if current else latest,
            )
        for parent in sorted(parents):
            # Keep polling recently active threads even after Discord archives them.
            history = pos.channels.setdefault(parent, History(since=pos.since))
            for tid, thread in list(history.open_threads.items()):
                if not rules.thread_followup_open(thread.last_reply, now):
                    del history.open_threads[tid]
                    pos.channels.pop(tid, None)
                    continue
                pos.pending.append(
                    Target(channel_id=tid, conversation_id=parent, guild_id=guild, name=thread.name)
                )

    async def _discover(self, pos: Position, now: datetime) -> list[dict[str, str]]:
        guild = _snowflake(self.settings.extra["guild_id"])
        pos.bot_id = _snowflake((await self.source.get("/users/@me"))["id"])
        channels = await self.source.get(f"/guilds/{guild}/channels")
        available = []
        for channel in channels:
            if channel.get("type") not in (0, 5) or channel.get("guild_id", guild) != guild:
                continue
            cid = _snowflake(channel["id"])
            name = _text(channel["name"])
            available.append({"id": cid, "name": name, "kind": "channel"})
            if rules.is_allowlisted(cid, self.settings):
                pos.pending.append(
                    Target(channel_id=cid, conversation_id=cid, guild_id=guild, name=name)
                )
        # Bots can only inspect a direct conversation they already participate in.
        # An arbitrary guild channel ID pasted into the DM field grants no access.
        selected = {target.channel_id for target in pos.pending}
        for cid in sorted(set(self.settings.allowlist) - selected):
            dm = await self.source.get(f"/channels/{_snowflake(cid)}")
            if dm.get("id") != cid or dm.get("type") != 1 or dm.get("guild_id") is not None:
                raise DiscordResponseError(
                    NAME, "sync", "Check the selected channels and bot DM IDs"
                )
            name = "Direct message"
            available.append({"id": cid, "name": name, "kind": "dm"})
            pos.pending.append(
                Target(channel_id=cid, conversation_id=cid, guild_id="@me", name=name)
            )
        if selected:
            await self._threads(guild, selected, pos, now)
        kept = {target.channel_id for target in pos.pending}
        pos.channels = {cid: state for cid, state in pos.channels.items() if cid in kept}
        return available

    async def _removed(
        self, target: Target, history: History, ordered: list[dict[str, Any]]
    ) -> list[str]:
        # A missing item can mean a page boundary or changed permissions. Check only
        # holes inside the latest window and trust only a specific Unknown Message.
        floor = int(ordered[0]["id"]) if len(ordered) == PAGE_SIZE else 0
        seen = {m["id"] for m in ordered}
        removed = []
        for mid in history.recent.keys() - seen:
            if int(mid) < floor:
                continue
            found = await self.source.get(f"/channels/{target.channel_id}/messages/{mid}")
            if found == {"code": 10008}:
                removed.append(f"{target.guild_id}:{mid}")
        return removed

    async def _history(self, pos: Position, now: datetime) -> tuple[list[RawItem], list[str]]:
        target = pos.pending[0]
        parent = pos.channels.setdefault(target.conversation_id, History(since=pos.since))
        history = pos.channels.setdefault(target.channel_id, History(since=parent.since))
        params = {"limit": str(PAGE_SIZE)}
        if history.before:
            params["before"] = history.before
        rows = await self.source.get(f"/channels/{target.channel_id}/messages", **params)
        # Ignore mismatched resources before reading the message or recording its id.
        matching = (
            row
            for row in rows
            if row["channel_id"] == target.channel_id
            and row.get("guild_id", target.guild_id) == target.guild_id
        )
        ordered = sorted(matching, key=lambda row: int(_snowflake(row["id"])))
        removed = [] if history.before else await self._removed(target, history, ordered)
        candidates = [
            _item(row, target, now)
            for row in ordered
            if row["type"] in (0, 19)
            and row["author"]["id"] != pos.bot_id
            and _timestamp(row["timestamp"]) >= history.since
        ]
        # The cursor contains no message text. An unchanged poll should not rewrite
        # a stored record, create a second proposal or resurrect a purged item.
        items = [
            item
            for item in candidates
            if int(item.payload["id"]) > int(history.oldest)
            or (
                item.payload["id"] in history.recent
                and item.payload["edited_timestamp"] != history.recent[item.payload["id"]]
            )
        ]
        if not history.before:
            history.recent = {i.payload["id"]: i.payload["edited_timestamp"] for i in candidates}
        if items and target.channel_id != target.conversation_id:
            _group_thread(history, items, candidates)
            thread = pos.channels[target.conversation_id].open_threads[target.channel_id]
            thread.last_reply = max(thread.last_reply, _timestamp(items[-1].payload["timestamp"]))
        _advance(pos, history, ordered)
        return items, removed

    async def sync(self, cursor: dict[str, Any] | None) -> DiscordPage:
        now = self.clock.now()
        since = rules.backfill_start(now, self.settings, rules.DISCORD_BACKFILL_DAYS)
        try:
            pos = Position.model_validate({"since": since, **(cursor or {})})
            pos.since = max(pos.since, since)
            pos.pending = [
                t for t in pos.pending if rules.is_allowlisted(t.conversation_id, self.settings)
            ]
            catalog = None if pos.pending else await self._discover(pos, now)
            # A manually entered DM snowflake must never authorize a guild. Enforce
            # this again for queued pages in case the user changed their selection.
            manual = set(self.settings.extra.get("dm_ids", []))
            if any(t.guild_id != "@me" and t.conversation_id in manual for t in pos.pending):
                raise DiscordResponseError(
                    NAME, "sync", "A direct message ID identifies a server channel"
                )
            items, removed = await self._history(pos, now) if pos.pending else ([], [])
        except (TypeError, KeyError, ValueError, AttributeError):
            raise DiscordResponseError(NAME, "sync", "Invalid Discord response") from None
        return DiscordPage(
            selection=self.settings,
            items=items,
            deleted=removed,
            next_cursor=pos.model_dump(mode="json"),
            has_more=bool(pos.pending),
            conversations=catalog,
        )
