"""Read a single explicitly selected Inbox Zero mailbox over MCP."""

import json
from datetime import UTC, datetime
from email.utils import getaddresses, parsedate_to_datetime
from hashlib import sha256
from typing import Any

from tumnis.core.canonical import CanonicalRecord
from tumnis.core.sanitize import sanitize_html
from tumnis.modules.integrations import rules
from tumnis.modules.integrations.api import MessageRecord, PersonRecord, RawItem, ThreadRecord


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _addresses(value: Any) -> dict[str, str | None]:
    entries = value if isinstance(value, list) else [value]
    return {
        email.lower(): name or None
        for name, email in getaddresses([_text(v) for v in entries])
        if "@" in email
    }


def _date(message: dict[str, Any]) -> datetime:
    value = _text(message.get("date"))
    try:
        instant = datetime.fromisoformat(value)
    except ValueError:
        instant = parsedate_to_datetime(value)
    return instant.astimezone(UTC) if instant.tzinfo else instant.replace(tzinfo=UTC)


def message_key(message: dict[str, Any]) -> str:
    """The mailbox-local messageId is never an RFC Message-ID."""
    mid = _text(message.get("internetMessageId"))
    if mid:
        return mid
    basis = [
        sorted(_addresses(message.get("from"))),
        _date(message).isoformat(),
        _text(message.get("subject")),
        _text(message.get("content"))[:200],
    ]
    return sha256(json.dumps(basis).encode()).hexdigest()


def map_thread(raw: RawItem) -> list[CanonicalRecord]:
    data = raw.payload
    account = data["emailAccount"]
    thread_id = f"{account['id']}:{data['threadId']}"
    people: dict[str, str | None] = {}
    messages: list[MessageRecord] = []
    for message in sorted(data["messages"], key=_date):
        sender = _addresses(message.get("from"))
        to = _addresses(message.get("to"))
        cc = _addresses(message.get("cc"))
        for addresses in (sender, to, cc):
            for email, name in addresses.items():
                people[email] = name or people.get(email)
        origin = next(iter(sender)) if len(sender) == 1 else None
        labels = message.get("labelIds") or message.get("labels") or []
        messages.append(
            MessageRecord(
                external_id=f"{account['id']}:{message['messageId']}",
                thread_external_id=thread_id,
                fetched_at=raw.fetched_at,
                sent_at=_date(message),
                from_addr=origin,
                to_addrs=sorted(to | cc),
                subject=_text(message.get("subject")) or None,
                body_text=message.get("content"),
                body_html_sanitized=sanitize_html(message["html"]) if message.get("html") else None,
                labels=rules.mail_labels(labels, origin, account["email"]),
            )
        )
    if not messages:
        return []
    records: list[CanonicalRecord] = [
        PersonRecord(
            external_id=email,
            primary_email=email,
            display_name=people[email],
            emails=[email],
            domains=[email.rsplit("@", 1)[1]],
            fetched_at=raw.fetched_at,
        )
        for email in sorted(people)
    ]
    records.append(
        ThreadRecord(
            external_id=thread_id,
            participants=sorted(people),
            subject=rules.mail_subject(messages[0].subject or "") or None,
            last_message_at=messages[-1].sent_at,
            fetched_at=raw.fetched_at,
        )
    )
    return [*records, *messages]


class InboxZero:
    """The monitoring connector has no mailbox write operations."""

    map = staticmethod(map_thread)
