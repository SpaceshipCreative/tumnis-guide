"""Read a single explicitly selected Inbox Zero mailbox over MCP."""

import json
from datetime import UTC, datetime
from email.utils import getaddresses, parsedate_to_datetime
from hashlib import sha256
from typing import Any, LiteralString, Protocol

from tumnis.core.adapters.errors import AdapterUnavailable
from tumnis.core.adapters.registry import Health
from tumnis.core.canonical import CanonicalRecord
from tumnis.core.clock import Clock
from tumnis.core.sanitize import sanitize_html
from tumnis.modules.integrations import rules
from tumnis.modules.integrations.api import (
    Capability,
    ConnectorKind,
    MessageRecord,
    PersonRecord,
    RawItem,
    SyncPage,
    ThreadRecord,
)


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


class MailTools(Protocol):
    async def inputs(self) -> dict[str, Any]: ...
    async def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]: ...


class MailResponseError(AdapterUnavailable):
    """A safe explanation for Settings. Exclude provider errors and mail content."""


def _invalid(reason: LiteralString) -> MailResponseError:
    return MailResponseError("integrations.connector.inbox_zero", "sync", reason)


def _unpack(result: dict[str, Any]) -> dict[str, Any]:
    if "content" not in result:
        return result
    blocks = result["content"]
    if (
        isinstance(blocks, list)
        and len(blocks) == 1
        and isinstance(blocks[0], dict)
        and blocks[0].get("type") == "text"
    ):
        try:
            data = json.loads(blocks[0]["text"])
        except (ValueError, KeyError, TypeError):
            raise _invalid("Unreadable MCP response") from None
        if isinstance(data, dict):
            return data
    raise _invalid("Unexpected MCP response")


def _search_query(provider: object, start: datetime) -> str:
    if provider == "google":
        return f"after:{int(start.timestamp())} -in:drafts"
    if provider == "microsoft":
        return f"received>={start.date().isoformat()}"
    raise _invalid("Unsupported mailbox provider")


class InboxZero:
    """Read a single mailbox, even if the grant covers additional accounts."""

    kind: ConnectorKind = "email"
    provider: str = "inbox_zero"
    capabilities: frozenset[Capability] = frozenset({"read", "poll"})
    map = staticmethod(map_thread)

    def __init__(self, *, source: MailTools, clock: Clock, mailbox: str) -> None:
        self.source = source
        self.clock = clock
        self.mailbox = mailbox.lower()

    async def health(self) -> Health:
        return "ok"

    async def _account(self, state: dict[str, Any]) -> dict[str, Any]:
        result = _unpack(await self.source.call("list_email_accounts", {}))
        accounts = result.get("accounts")
        if not isinstance(accounts, list):
            raise _invalid("The server did not return a mailbox list")
        matches = [
            a
            for a in accounts
            if isinstance(a, dict) and _text(a.get("email")).lower() == self.mailbox
        ]
        if len(matches) != 1 or not _text(matches[0].get("id")):
            raise _invalid("Check the mailbox address and linked accounts in Inbox Zero")
        account = matches[0]
        if state.get("account", account["id"]) != account["id"]:
            raise _invalid("Mailbox identity changed. Create a new connection")
        return account

    async def _read(
        self, tool: str, account: dict[str, Any], args: dict[str, Any]
    ) -> dict[str, Any]:
        args["emailAccountId"] = account["id"]
        result = _unpack(await self.source.call(tool, args))
        selected = result.get("emailAccount")
        if (
            not isinstance(selected, dict)
            or selected.get("id") != account["id"]
            or _text(selected.get("email")).lower() != self.mailbox
        ):
            raise _invalid("The response did not match the selected mailbox")
        if not isinstance(result.get("messages"), list) or any(
            not isinstance(m, dict) for m in result["messages"]
        ):
            raise _invalid("Unexpected message list")
        return result

    async def sync(self, cursor: dict[str, Any] | None) -> SyncPage:
        state = cursor or {}
        if not state.get("page"):
            tools = await self.source.inputs()
            if not {"list_email_accounts", "search_inbox", "read_thread"} <= tools.keys():
                raise _invalid("Enable the MCP mailbox tools in Inbox Zero")
        account = await self._account(state)
        now = self.clock.now()
        start = datetime.fromisoformat(state["since"]) if "since" in state else now
        query = _search_query(account.get("provider"), start)
        args: dict[str, Any] = {"query": query, "maxResults": 20}
        if state.get("page"):
            args["pageToken"] = state["page"]
        listing = await self._read("search_inbox", account, args)
        next_page = listing.get("nextPageToken")
        if listing.get("hasMore") and not next_page:
            raise _invalid("Missing next page token")
        if next_page and (not isinstance(next_page, str) or next_page == state.get("page")):
            raise _invalid("Invalid next page token")
        ids = dict.fromkeys(_text(m.get("threadId")) for m in listing["messages"])
        if "" in ids:
            raise _invalid("Missing thread identifier")
        newest = datetime.fromisoformat(state["newest"]) if "newest" in state else start
        items: list[RawItem] = []
        for tid in ids:
            thread = await self._read("read_thread", account, {"threadId": tid, "maxMessages": 20})
            if thread.get("threadId") != tid:
                raise _invalid("Unexpected thread identifier")
            item = _thread_item(account, thread, start, now)
            if item is not None:
                items.append(item)
                newest = max(newest, *(_date(m) for m in item.payload["messages"]))
        following = {"schema_version": 1, "account": account["id"], "since": start.isoformat()}
        if next_page:
            following.update(page=next_page, newest=newest.isoformat())
        else:
            following["since"] = rules.mail_search_start(start, newest).isoformat()
        return SyncPage(items=items, next_cursor=following, has_more=bool(next_page))


# Save only mail fields, never attachments, tool metadata or unrelated account details.
_FIELDS = frozenset(
    {
        "messageId",
        "threadId",
        "date",
        "subject",
        "from",
        "to",
        "cc",
        "content",
        "html",
        "labelIds",
        "labels",
        "internetMessageId",
        "truncated",
    }
)


def _thread_item(
    account: dict[str, Any], thread: dict[str, Any], start: datetime, now: datetime
) -> RawItem | None:
    messages = []
    for raw in thread["messages"]:
        if not _text(raw.get("messageId")) or raw.get("threadId") != thread["threadId"]:
            raise _invalid("Unexpected message identifier")
        try:
            date = _date(raw)
        except (TypeError, ValueError, OverflowError):
            raise _invalid("Unreadable message timestamp") from None
        if not start <= date <= now:
            continue
        message = {k: v for k, v in raw.items() if k in _FIELDS}
        message["messageKey"] = message_key(message)
        messages.append(message)
    if not messages:
        return None
    payload = {
        "emailAccount": {"email": account["email"], "id": account["id"]},
        "threadId": thread["threadId"],
        "truncated": thread.get("truncated", False),
        "messages": messages,
    }
    return RawItem(
        record_type="thread",
        external_id=f"{account['id']}:{thread['threadId']}",
        payload=payload,
        fetched_at=now,
    )
