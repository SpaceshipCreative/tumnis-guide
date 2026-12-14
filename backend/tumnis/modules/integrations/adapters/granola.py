"""Read Granola notes over MCP. Only note fields enter the ingestion pipeline."""

from datetime import UTC, datetime, timedelta
from email.utils import getaddresses
from hashlib import sha256
from typing import Any, Protocol

from tumnis.core.adapters.registry import Health
from tumnis.core.canonical import CanonicalRecord
from tumnis.core.clock import Clock
from tumnis.modules.integrations import rules
from tumnis.modules.integrations.adapters.granola_payloads import continuation, unavailable, unpack
from tumnis.modules.integrations.api import (
    Capability,
    ConnectorKind,
    NoteRecord,
    PersonRecord,
    RawItem,
    SyncPage,
)

MAX_DURATION_MIN = 24 * 60


def _instant(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp.astimezone(UTC) if stamp.tzinfo else stamp.replace(tzinfo=UTC)


def _start(data: dict[str, Any]) -> datetime | None:
    return _instant(data.get("start_at") or data.get("start_time") or data.get("date"))


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _addresses(value: Any) -> list[str]:
    entries = value if isinstance(value, list) else [value]
    emails = [_text(p.get("email") if isinstance(p, dict) else p) for p in entries]
    return sorted({email.lower() for _, email in getaddresses(emails) if "@" in email})


def map_meeting(raw: RawItem) -> list[CanonicalRecord]:
    data = raw.payload
    people = _addresses(data.get("attendees"))
    records: list[CanonicalRecord] = [
        PersonRecord(
            external_id=email,
            primary_email=email,
            emails=[email],
            domains=[email.rsplit("@", 1)[1]],
            fetched_at=raw.fetched_at,
        )
        for email in people
    ]
    summary = _text(data.get("summary") or data.get("summarized_notes") or data.get("notes"))
    private = _text(data.get("private_notes"))
    parts = [summary] if summary else []
    if private:
        parts.append(f"## Private notes\n\n{private}")
    start = _start(data)
    end = _instant(data.get("end_at") or data.get("end_time"))
    minutes = data.get("duration_minutes")
    if start and not end and isinstance(minutes, int) and 0 < minutes <= MAX_DURATION_MIN:
        end = start + timedelta(minutes=minutes)
    records.append(
        NoteRecord(
            external_id=raw.external_id,
            fetched_at=raw.fetched_at,
            title=_text(data.get("title")) or None,
            start_at=start,
            end_at=end,
            attendees=people,
            body_text="\n\n".join(parts) or None,
            action_items=[item.text for item in rules.extract_action_items(summary)],
            event_external_id=_text(data.get("calendar_event_id")) or None,
            provider_url=_text(data.get("url") or data.get("meeting_url")) or None,
        )
    )
    return records


class MeetingTools(Protocol):
    async def inputs(self) -> dict[str, Any]: ...
    async def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]: ...


class Granola:
    kind: ConnectorKind = "notes"
    provider: str = "granola"
    capabilities: frozenset[Capability] = frozenset({"poll", "read"})
    map = staticmethod(map_meeting)

    def __init__(self, *, source: MeetingTools, clock: Clock) -> None:
        self.source = source
        self.clock = clock

    async def health(self) -> Health:
        return "ok"

    async def sync(self, cursor: dict[str, Any] | None) -> SyncPage:
        now = self.clock.now()
        state = cursor or {}
        tools = await self.source.inputs()
        if not {"list_meetings", "get_meetings", "get_account_info"} <= tools.keys():
            raise unavailable("Missing required read tools")
        identity = unpack(await self.source.call("get_account_info", {}), account=True)
        account = _account_key(identity)
        if state.get("account", account) != account:
            raise unavailable("Granola workspace changed")
        floor = rules.granola_window_start(now, "unknown", 30)
        since = max(_instant(state.get("since")) or floor, floor)
        args = _list_args(tools["list_meetings"], since, now, state.get("page"))
        listing = unpack(await self.source.call("list_meetings", args))
        meetings = _rows(listing)
        selected = {key: m for key, m in meetings.items() if (_start(m) or now) >= since}
        items = await self._notes(selected, tools["get_meetings"], since, now)
        newest = _instant(state.get("newest")) or since
        for item in items:
            newest = max(newest, _start(item.payload) or since)
        following: dict[str, Any] = {
            "schema_version": 1,
            "account": account,
            "since": since.isoformat(),
        }
        page = continuation(listing)
        if page:
            if not isinstance(page, str) or page == state.get("page"):
                raise unavailable("Invalid continuation")
            following.update(page=page, newest=newest.isoformat())
        else:
            following["since"] = max(since, newest - timedelta(days=1)).isoformat()
        return SyncPage(items=items, has_more=bool(page), next_cursor=following)

    async def _notes(
        self,
        selected: dict[str, dict[str, Any]],
        schema: dict[str, Any],
        since: datetime,
        now: datetime,
    ) -> list[RawItem]:
        props = schema.get("properties", {})
        key = next(
            (k for k in ("meeting_ids", "meetingIds", "ids", "meeting_id", "id") if k in props),
            None,
        )
        if not key:
            raise unavailable("Unknown meeting input")
        many = key not in {"meeting_id", "id"}
        size = max(1, min(int(props[key].get("maxItems", 5)), 5)) if many else 1
        items = []
        keys = list(selected)
        for i in range(0, len(keys), size):
            batch = keys[i : i + size]
            details = unpack(
                await self.source.call("get_meetings", {key: batch if many else batch[0]})
            )
            found = _rows(details)
            if set(found) != set(batch):
                raise unavailable("Incomplete meeting details")
            for mid, meeting in found.items():
                data = {**selected[mid], **meeting}
                start = _start(data)
                if not start or not any(
                    k in meeting for k in ("summary", "notes", "private_notes", "summarized_notes")
                ):
                    raise unavailable("Unknown meeting response")
                if since <= start <= now:
                    items.append(
                        RawItem(external_id=mid, record_type="note", fetched_at=now, payload=data)
                    )
        return items


def _account_key(identity: dict[str, Any]) -> str:
    workspace = identity.get("active_workspace") or identity.get("activeWorkspace")
    scope = (
        _text(workspace.get("id") or workspace.get("name"))
        if isinstance(workspace, dict)
        else _text(workspace)
    )
    email = _text(identity.get("email")).casefold()
    if not email or not scope:
        raise unavailable("Cannot verify the active account and workspace")
    return sha256(f"{email}\0{scope}".encode()).hexdigest()


def _list_args(schema: dict[str, Any], since: datetime, now: datetime, page: Any) -> dict[str, Any]:
    props = schema.get("properties", {})
    args: dict[str, Any] = {}
    ranges = props.get("time_range", {}).get("enum", [])
    if "custom" in ranges and {"custom_start", "custom_end"} <= props.keys():
        args.update(
            time_range="custom",
            custom_start=since.date().isoformat(),
            custom_end=now.date().isoformat(),
        )
    elif "last_30_days" in ranges:
        args["time_range"] = "last_30_days"
    elif "since" in props:
        args["since"] = since.isoformat()
    if page:
        if "cursor" not in props:
            raise unavailable("Unsupported pagination")
        args["cursor"] = page
    if set(schema.get("required", [])) - args.keys():
        raise unavailable("Unknown listing inputs")
    return args


_FIELDS = frozenset(
    {
        "id",
        "title",
        "date",
        "start_at",
        "start_time",
        "end_at",
        "end_time",
        "duration_minutes",
        "attendees",
        "summary",
        "notes",
        "summarized_notes",
        "private_notes",
        "calendar_event_id",
        "url",
        "meeting_url",
    }
)


def _rows(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rows = data.get("meetings")
    if not isinstance(rows, list):
        raise unavailable("Invalid meeting list")
    results = {}
    for row in rows:
        if not isinstance(row, dict) or not (key := _text(row.get("id"))):
            raise unavailable("Missing meeting identifier")
        fields: dict[str, Any] = {
            k: v for k, v in row.items() if k in _FIELDS and (isinstance(v, str) or v is None)
        }
        if isinstance(row.get("duration_minutes"), int):
            fields["duration_minutes"] = row["duration_minutes"]
        if "attendees" in row:
            fields["attendees"] = _addresses(row["attendees"])
        results[key] = fields
    return results
