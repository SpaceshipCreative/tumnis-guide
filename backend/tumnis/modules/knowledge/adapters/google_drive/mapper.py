"""Drive v3 metadata to canonical knowledge records. Export bytes stay in the worker."""

import hmac
import re
from typing import Any, TypeGuard

from tumnis.core.adapters.errors import AdapterRejected
from tumnis.modules.integrations.api import RawItem
from tumnis.modules.knowledge.records import DocumentRecord


def file_id(value: object) -> str:
    """The same opaque Drive ID alphabet used by the Picker input."""
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,256}", value):
        raise AdapterRejected("knowledge.google_drive", "read", "Invalid Drive ID")
    return value


def validate_file(meta: Any, key: str) -> dict[str, Any]:
    """Never update or trash the wrong item when Google's response is malformed."""
    if not isinstance(meta, dict) or meta.get("id") != key:
        raise AdapterRejected("knowledge.google_drive", "read", "Unexpected Drive file")
    if not isinstance(meta.get("trashed", False), bool):
        raise AdapterRejected("knowledge.google_drive", "read", "Invalid Drive trash flag")
    if not meta.get("trashed"):
        for field in ("name", "mimeType", "version"):
            value = meta.get(field)
            if not isinstance(value, str) or not value or "\x00" in value:
                raise AdapterRejected("knowledge.google_drive", "read", "Invalid Drive metadata")
    return meta


def valid_page_token(value: object, previous: str | None) -> TypeGuard[str]:
    """Accept opaque UTF-8 cursors that can be persisted and make progress."""
    if not isinstance(value, str) or not value or "\x00" in value:
        return False
    try:
        encoded = value.encode()
        return previous is None or not hmac.compare_digest(encoded, previous.encode())
    except UnicodeEncodeError:
        return False


def validate_listing(page: dict[str, Any], folder: str, token: str | None) -> dict[str, Any]:
    """A partial list must never be interpreted as removals from a linked folder."""
    invalid = AdapterRejected(
        "knowledge.google_drive", "children", "Incomplete Drive folder listing"
    )
    if page.get("incompleteSearch") or not isinstance(page.get("files"), list):
        raise invalid
    if "nextPageToken" in page:
        following = page["nextPageToken"]
        if not valid_page_token(following, token):
            raise invalid
    for meta in page["files"]:
        validate_file(meta, file_id(meta.get("id") if isinstance(meta, dict) else None))
        # Drive accepts the "root" alias in queries but returns a concrete parent ID.
        if "parents" in meta and folder != "root":
            parents = meta["parents"]
            if not isinstance(parents, list) or folder not in parents:
                raise invalid
    return page


def map_document(raw: RawItem) -> list[DocumentRecord]:
    """A synced document is read-only. Its version is the file's version, not a blob ID."""
    data = raw.payload
    if raw.record_type != "document" or data.get("trashed"):
        return []
    validate_file(data, raw.external_id)
    link = data.get("webViewLink")
    return [
        DocumentRecord(
            external_id=raw.external_id,
            fetched_at=raw.fetched_at,
            title=data["name"],
            kind="synced",
            source_revision=str(data["version"]),
            provider_url=link if isinstance(link, str) and link.startswith("https://") else None,
        )
    ]
