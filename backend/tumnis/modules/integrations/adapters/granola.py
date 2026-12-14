"""Read Granola notes over MCP. Only note fields enter the ingestion pipeline."""

from datetime import UTC, datetime, timedelta
from email.utils import getaddresses
from typing import Any

from tumnis.core.canonical import CanonicalRecord
from tumnis.modules.integrations import rules
from tumnis.modules.integrations.api import NoteRecord, PersonRecord, RawItem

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
