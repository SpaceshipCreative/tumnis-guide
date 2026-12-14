"""Drive changes feed for a workspace account's already linked files."""

from collections.abc import Collection, Mapping
from typing import Any

from tumnis.core.adapters.errors import AdapterRejected
from tumnis.core.adapters.registry import Health
from tumnis.core.canonical import CanonicalRecord
from tumnis.core.clock import Clock, SystemClock
from tumnis.modules.integrations.api import Capability, ConnectorKind, RawItem, SyncPage
from tumnis.modules.knowledge.adapters.google_drive.mapper import (
    file_id,
    map_document,
    validate_file,
)
from tumnis.modules.knowledge.adapters.port import DriveReader


def _next_token(page: dict[str, Any], token: str) -> tuple[str, bool]:
    more = "nextPageToken" in page
    following = page.get("nextPageToken" if more else "newStartPageToken")
    if not isinstance(following, str) or not following or (more and following == token):
        raise AdapterRejected("knowledge.google_drive", "changes", "Invalid Drive page token")
    return following, more


def _latest(changes: Any, linked: frozenset[str]) -> dict[str, dict[str, Any] | None]:
    """Ignore shared-drive notices and collapse repeated changes to one per linked file."""
    if not isinstance(changes, list):
        raise AdapterRejected("knowledge.google_drive", "changes", "Invalid Drive changes")
    latest: dict[str, dict[str, Any] | None] = {}
    for change in changes:
        if not isinstance(change, dict) or not isinstance(change.get("removed", False), bool):
            raise AdapterRejected("knowledge.google_drive", "changes", "Invalid Drive change")
        if change.get("changeType") == "drive":
            continue
        key = file_id(change.get("fileId"))
        if key not in linked:
            continue
        if change.get("removed"):
            latest[key] = None
        else:
            meta = validate_file(change.get("file"), key)
            latest[key] = None if meta.get("trashed") else meta
    return latest


class GoogleDriveConnector:
    """Read a single page. Only persisted revisions and cursor state govern retries."""

    provider = "google_drive"
    kind: ConnectorKind = "knowledge"
    capabilities: frozenset[Capability] = frozenset({"read", "poll"})

    def __init__(
        self,
        *,
        reader: DriveReader,
        linked_ids: Collection[str] = (),
        revisions: Mapping[str, str | None] | None = None,
        clock: Clock | None = None,
    ) -> None:
        self.reader = reader
        self.linked = frozenset(linked_ids)
        self.revisions = revisions or {}
        self.clock = clock or SystemClock()

    def map(self, raw: RawItem) -> list[CanonicalRecord]:
        return list(map_document(raw))

    async def health(self) -> Health:
        await self.reader.start_page_token()
        return "ok"

    async def sync(self, cursor: dict[str, Any] | None) -> SyncPage:
        token = (cursor or {}).get("start_page_token") or await self.reader.start_page_token()
        data = await self.reader.changes(token)
        following, more = _next_token(data, token)
        latest = _latest(data.get("changes"), self.linked)
        now = self.clock.now()
        items, deleted = [], []
        for key, meta in latest.items():
            if meta is None:
                deleted.append(key)
            elif meta["version"] != self.revisions.get(key):
                items.append(
                    RawItem(external_id=key, record_type="document", payload=meta, fetched_at=now)
                )
        return SyncPage(
            items=items, deleted=deleted, has_more=more, next_cursor={"start_page_token": following}
        )
