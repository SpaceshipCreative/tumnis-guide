"""Map already-scoped Discord messages to untrusted canonical chat records."""

import re
from datetime import UTC, datetime

from tumnis.core.canonical import CanonicalRecord
from tumnis.modules.integrations.api import MessageRecord, RawItem, ThreadRecord

_MENTION = re.compile(r"<@!?([0-9]+)>")


def map_message(raw: RawItem) -> list[CanonicalRecord]:
    if raw.record_type != "message":
        return []
    data = raw.payload
    sent = datetime.fromisoformat(data["timestamp"]).astimezone(UTC)
    author = data["author"]
    origin = f"{author['username']} ({author['id']})"
    mentions = {m["id"]: "@" + m["username"] for m in data["mentions"]}
    text = _MENTION.sub(lambda m: mentions.get(m[1], m[0]), data["content"])
    link = f"https://discord.com/channels/{data['guild_id']}/{data['channel_id']}"
    target = f"{link}/{data['id']}"
    thread = ThreadRecord(
        external_id=f"{data['guild_id']}:{data['thread_id'] or data['id']}",
        subject=data["channel_name"],
        participants=data.get("thread_participants", [origin]),
        last_message_at=sent,
        provider_url=link if data["thread_id"] else target,
        fetched_at=raw.fetched_at,
    )
    message = MessageRecord(
        external_id=raw.external_id,
        thread_external_id=thread.external_id,
        sent_at=sent,
        from_addr=origin,
        subject=thread.subject,
        body_text=text,
        labels=[f"discord:{data['conversation_id']}"],
        provider_url=target,
        fetched_at=raw.fetched_at,
    )
    return [message] if data.get("thread_reference_only") else [thread, message]
