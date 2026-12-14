"""Drive changes for selected project files. Only the worker has an HTTP reader.

Capture the initial change token before fetching any metadata. Commit each version
and record its outstanding extraction before advancing the cursor. A replay can
enqueue an interrupted extraction using the same version id without another export.
"""

import asyncio
import hashlib
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from functools import partial
from typing import Any
from uuid import UUID

from sqlalchemy import RowMapping, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from tumnis.core import audit, db
from tumnis.core.adapters.errors import AdapterRejected
from tumnis.core.adapters.registry import current_mode, resolve
from tumnis.core.clock import Clock, SystemClock
from tumnis.core.ids import uuid7
from tumnis.core.live import mark_changed
from tumnis.core.tenancy import WorkspaceContext, tenant_session
from tumnis.core.types import SYSTEM_ACTOR
from tumnis.modules.calendar import api as calendar
from tumnis.modules.integrations import api as integrations
from tumnis.modules.knowledge import api, pipeline, rules, store
from tumnis.modules.knowledge.adapters.google_drive import (
    DriveMissing,
    DriveReader,
    DriveTooLarge,
    GoogleDriveConnector,
    map_document,
)
from tumnis.modules.knowledge.adapters.google_drive.mapper import file_id, validate_file
from tumnis.modules.knowledge.drive_sources import add_link, docs, links, trash

SCOPE = "google_drive"
ExtractHook = Callable[[UUID, UUID], Awaitable[None]]
FOLDER = "application/vnd.google-apps.folder"


async def _selected(ctx: WorkspaceContext, cid: UUID) -> list[RowMapping]:
    async with tenant_session(ctx) as s:
        rows = await s.execute(
            select(links, docs.c.source_revision)
            .outerjoin(docs, (docs.c.id == links.c.document_id) & docs.c.deleted_at.is_(None))
            .where(links.c.connection_id == cid, links.c.deleted_at.is_(None))
            .order_by(links.c.file_id)
        )
        return list(rows.mappings())


async def _lock(s: AsyncSession, row: RowMapping) -> bool:
    """If someone unlinks the source during a fetch, discard that response."""
    return (
        await s.scalar(
            select(links.c.id)
            .where(links.c.id == row["id"], links.c.deleted_at.is_(None))
            .with_for_update()
        )
        is not None
    )


@dataclass
class _Import:
    ctx: WorkspaceContext
    cid: UUID
    reader: DriveReader
    clock: Clock
    emails: set[str]
    extract: ExtractHook | None

    async def _finish(self, s: AsyncSession, row: RowMapping, **values: Any) -> None:
        await s.execute(
            update(links)
            .where(links.c.id == row["id"])
            .values(last_sync_at=self.clock.now(), **values)
        )
        mark_changed(s, "project", row["project_id"])

    async def _issue(self, row: RowMapping, detail: str) -> None:
        async with tenant_session(self.ctx) as s:
            if await _lock(s, row):
                await self._finish(s, row, status="error", status_detail=detail)

    async def _recovered(self, row: RowMapping) -> None:
        async with tenant_session(self.ctx) as s:
            if await _lock(s, row):
                await self._finish(s, row, status="synced", status_detail=None)

    async def _removed(self, row: RowMapping, *, departed: bool = False) -> None:
        async with tenant_session(self.ctx) as s:
            if not await _lock(s, row):
                return
            now = self.clock.now()
            if row["document_id"]:
                await trash(s, [row["document_id"]], now)
            await self._finish(
                s,
                row,
                status="removed",
                status_detail="Removed from Drive",
                deleted_at=now if departed else None,
                pending_version_id=None,
            )

    async def enqueue(self, row: RowMapping, version: UUID) -> None:
        if self.extract:
            await self.extract(self.ctx.workspace_id, version)
        else:
            await api.enqueue_extract(self.ctx, version, "drive")
        async with tenant_session(self.ctx) as s:
            await s.execute(
                update(links)
                .where(links.c.id == row["id"], links.c.pending_version_id == version)
                .values(pending_version_id=None)
            )

    async def _save(self, row: RowMapping, meta: dict[str, Any], data: bytes, suffix: str) -> None:
        raw = integrations.RawItem(
            external_id=row["file_id"],
            record_type="document",
            fetched_at=self.clock.now(),
            payload=meta,
        )
        [record] = map_document(raw)
        trust = rules.drive_trust(meta, self.emails)
        digest = hashlib.sha256(data).digest()
        version = uuid7()
        path = pipeline.spool_file(version)
        async with tenant_session(self.ctx) as s:
            if not await _lock(s, row):
                return
            old = (
                await s.execute(
                    select(docs.c.id, docs.c.project_id, docs.c.source_revision, docs.c.deleted_at)
                    .where(
                        docs.c.connection_id == self.cid, docs.c.external_id == record.external_id
                    )
                    .with_for_update()
                )
            ).first()
            fields = {
                "project_id": row["project_id"],
                "title": record.title,
                "kind": record.kind,
                "source": SCOPE,
                "source_revision": record.source_revision,
                "provider_url": record.provider_url,
                "fetched_at": record.fetched_at,
                "trust": trust,
                "tainted": trust != "trusted",
                "content_hash": digest,
                "deleted_at": None,
            }
            if old is None:
                doc = await s.scalar(
                    docs.insert()
                    .values(
                        connection_id=self.cid,
                        external_id=record.external_id,
                        status="pending_scan",
                        **fields,
                    )
                    .returning(docs.c.id)
                )
            else:
                if old.project_id != row["project_id"]:
                    raise AdapterRejected(SCOPE, "sync", "A file is already linked elsewhere")
                if not old.deleted_at and old.source_revision == record.source_revision:
                    return
                doc = old.id
                await s.execute(update(docs).where(docs.c.id == doc).values(**fields))
            await store.add_version(
                s, doc, version, digest=digest, size=len(data), source_name=record.title + suffix
            )
            await self._finish(
                s,
                row,
                document_id=doc,
                name=record.title,
                status="synced",
                status_detail=None,
                pending_version_id=version,
            )
            await asyncio.to_thread(path.write_bytes, data)
        await self.enqueue(row, version)

    async def ingest(self, row: RowMapping, meta: dict[str, Any] | None = None) -> None:
        try:
            if meta is None:
                meta = await self.reader.metadata(row["file_id"])
            validate_file(meta, row["file_id"])
            if meta.get("trashed"):
                await self._removed(row)
                return
            if meta["version"] == row["source_revision"]:
                if row["status"] == "error":
                    await self._recovered(row)
                return
            mime = rules.export_mime_for(meta["mimeType"])
            if mime:
                data = await self.reader.export(row["file_id"], mime)
                suffix = {"text/markdown": ".md", "text/plain": ".txt"}.get(mime, ".xlsx")
            elif row["parent_id"] and not meta["mimeType"].startswith(
                "application/vnd.google-apps."
            ):
                data = await self.reader.download(row["file_id"])
                suffix = ""
            else:
                await self._issue(row, "This Google file type cannot be imported.")
                return
        except DriveMissing:
            await self._removed(row)
            return
        except DriveTooLarge:
            await self._issue(row, "Too large to export from Google")
            return
        except AdapterRejected:
            await self._issue(row, "Check access to this file in Google Drive.")
            return
        await self._save(row, meta, data, suffix)

    async def _children(self, folder_id: str) -> dict[str, dict[str, Any]]:
        token = None
        seen: set[str] = set()
        contents: dict[str, dict[str, Any]] = {}
        while True:
            page = await self.reader.children(folder_id, token)
            for child in page["files"]:
                key = file_id(child.get("id"))
                validate_file(child, key)
                if not child.get("trashed") and child["mimeType"] != FOLDER:
                    contents[key] = child
            token = page.get("nextPageToken")
            if not token:
                break
            if token in seen:
                raise AdapterRejected(SCOPE, "sync", "Folder listing did not advance")
            seen.add(token)
        return contents

    async def _folder(self, parent: RowMapping, previous: list[RowMapping]) -> None:
        """A listing is authoritative only once all its pages were read successfully."""
        try:
            contents = await self._children(parent["file_id"])
        except AdapterRejected:
            await self._issue(parent, "Check permission to read this folder in Google Drive.")
            return
        skipped = False
        async with tenant_session(self.ctx) as s:
            if not await _lock(s, parent):
                return
            for key, child in sorted(contents.items()):
                added = await add_link(
                    s,
                    connection_id=self.cid,
                    project_id=parent["project_id"],
                    parent_id=parent["id"],
                    folder=False,
                    file_id=key,
                    name=child["name"],
                )
                if added is None:
                    skipped = True
        for row in previous:
            if row["parent_id"] == parent["id"] and row["file_id"] not in contents:
                await self._removed(row, departed=True)
        for row in await _selected(self.ctx, self.cid):
            if row["parent_id"] == parent["id"] and row["file_id"] in contents:
                await self.ingest(row, contents[row["file_id"]])
        async with tenant_session(self.ctx) as s:
            if await _lock(s, parent):
                # Only top-level links are listed on the project. Surface the
                # first child failure there without hiding the other imports.
                failed = (
                    await s.execute(
                        select(links.c.name, links.c.status_detail)
                        .where(
                            links.c.parent_id == parent["id"],
                            links.c.deleted_at.is_(None),
                            links.c.status == "error",
                        )
                        .order_by(links.c.name, links.c.id)
                        .limit(1)
                    )
                ).first()
                detail = "Files already linked elsewhere were skipped." if skipped else None
                if failed:
                    detail = f"{failed.name} · {failed.status_detail}"
                await self._finish(
                    s, parent, status="error" if failed else "synced", status_detail=detail
                )

    async def run(self, rows: list[RowMapping], scopes: set[str], *, folders: bool) -> None:
        cursor = await integrations.get_sync_cursor(self.ctx, self.cid, scope=SCOPE)
        if cursor is None:
            # Persist the starting point even if the very first batch is interrupted.
            # The links themselves record which initial reads are still outstanding.
            await self.save({"start_page_token": await self.reader.start_page_token()})
        explicit = {}
        outstanding = []
        for row in rows:
            if row["pending_version_id"]:
                await self.enqueue(row, row["pending_version_id"])
            if row["parent_id"]:
                continue
            if row["folder"]:
                if folders and calendar.DRIVE_READONLY_SCOPE in scopes:
                    await self._folder(row, rows)
                else:
                    await self._issue(row, "Folder access is unavailable.")
                continue
            if calendar.DRIVE_FILE_SCOPE not in scopes:
                await self._issue(row, "Grant access to selected files again.")
                continue
            if row["status"] in {"pending", "error"}:
                outstanding.append(row)
            else:
                explicit[row["file_id"]] = row
        if cursor is not None:
            await self._changes(cursor, explicit)
        # Snapshot new links *after* advancing the feed. A change between a read
        # and the end of the feed must never get skipped on the following poll.
        for row in outstanding:
            await self.ingest(row)

    async def _changes(self, cursor: dict[str, Any], explicit: dict[str, RowMapping]) -> None:
        while cursor:
            connector = GoogleDriveConnector(
                reader=self.reader,
                linked_ids=set(explicit),
                revisions={key: row["source_revision"] for key, row in explicit.items()},
                clock=self.clock,
            )
            page = await connector.sync(cursor)
            for item in page.items:
                await self.ingest(explicit[item.external_id], item.payload)
            for key in page.deleted:
                await self._removed(explicit[key])
            if page.next_cursor is None:
                raise AdapterRejected(SCOPE, "sync", "Missing Drive cursor")
            cursor = page.next_cursor
            await self.save(cursor)
            if not page.has_more:
                break
            # A file can disappear on one page and return on the next. Read
            # the committed revision and discard any unlinked or replaced rows.
            explicit = {
                row["file_id"]: row
                for row in await _selected(self.ctx, self.cid)
                if row["file_id"] in explicit and row["id"] == explicit[row["file_id"]]["id"]
            }

    async def save(self, cursor: dict[str, Any]) -> None:
        await integrations.save_sync_cursor(
            self.ctx, self.cid, cursor, scope=SCOPE, at=self.clock.now()
        )


async def sync_source(
    ctx: WorkspaceContext,
    cid: UUID,
    *,
    reader: DriveReader | None = None,
    clock: Clock | None = None,
    extract: ExtractHook | None = None,
) -> None:
    rows = await _selected(ctx, cid)
    if not rows:
        return
    clock = clock or SystemClock()
    policy = api.deployment_net()
    emails = {
        account.google_email
        for account in await calendar.list_accounts(ctx)
        if account.status == "connected"
    }
    try:
        if reader is None:
            token = await calendar.drive_access_token(ctx, cid, clock=clock)
            reader = resolve(
                "knowledge.google_drive",
                current_mode(),
                token=token,
                net_policy=policy,
                clock=clock,
                wait=partial(
                    integrations.wait_for_slot, ctx, cid, clock, asyncio.sleep, provider=SCOPE
                ),
            )
        tokens = await calendar.account_tokens(ctx, cid)
        scopes = set((tokens.get("scope") or "").split())
        job = _Import(ctx, cid, reader, clock, emails, extract)
        await job.run(rows, scopes, folders=rules.folder_mode_allowed(policy.mode))
    except integrations.ReauthRequired:
        async with tenant_session(ctx) as s:
            await s.execute(
                update(links)
                .where(links.c.connection_id == cid, links.c.deleted_at.is_(None))
                .values(
                    status="error", status_detail="Reconnect this Google account to resume sync."
                )
            )


async def sources() -> list[tuple[str, str]]:
    async with db.app_sessionmaker()() as s, s.begin():
        workspaces = await audit.workspace_ids(s)
    found: list[tuple[str, str]] = []
    for wid in workspaces:
        async with tenant_session(WorkspaceContext(wid, SYSTEM_ACTOR)) as s:
            ids: Iterable[UUID] = await s.scalars(
                select(links.c.connection_id)
                .where(links.c.deleted_at.is_(None), links.c.parent_id.is_(None))
                .distinct()
            )
            found.extend((str(wid), str(cid)) for cid in ids)
    return found
