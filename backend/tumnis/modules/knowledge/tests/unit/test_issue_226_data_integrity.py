"""Knowledge purge_trash FK, post-commit archive deletes & re-embed, and record_file (#226)."""

from __future__ import annotations

import contextlib
import json
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql

from tumnis.core import archive_blobs as blobs
from tumnis.modules.knowledge import api, archive
from tumnis.modules.knowledge.storage import FileStat

NOW = datetime(2026, 3, 9, 12, 0, tzinfo=UTC)
PG_DIALECT: Any = postgresql.dialect()  # type: ignore[no-untyped-call]


@pytest.mark.req("FR-15.1", "REL-2")
@pytest.mark.wp("P1-15")
async def test_issue_226_purge_trash_deletes_delete_confirmations_before_documents() -> None:
    """T-ISSUE-226-01
    `purge_trash` deletes referencing `delete_confirmations` rows before hard-deleting
    trashed `documents`, avoiding a non-cascading FK violation poison pill.
    """
    doc_id = uuid.uuid4()
    executed: list[str] = []

    class FakeSession:
        async def scalars(self, _stmt: Any) -> list[uuid.UUID]:
            return [doc_id]

        async def execute(self, stmt: Any) -> Any:
            sql = str(stmt.compile(dialect=PG_DIALECT))
            executed.append(sql)
            return SimpleNamespace(all=lambda: [(doc_id,)])

    purged = await api.purge_trash(FakeSession(), NOW, limit=10)  # type: ignore[arg-type]
    assert purged == 1
    confirm_idx = next(
        (i for i, sql in enumerate(executed) if "DELETE FROM delete_confirmations" in sql),
        None,
    )
    doc_idx = next(
        (i for i, sql in enumerate(executed) if "DELETE FROM documents" in sql),
        None,
    )
    assert confirm_idx is not None
    assert doc_idx is not None
    assert confirm_idx < doc_idx


@pytest.mark.req("FR-15.4")
@pytest.mark.wp("P1-15")
async def test_issue_226_record_file_resets_deleted_at_on_conflict() -> None:
    """T-ISSUE-226-02
    `record_file` resets `deleted_at = NULL` in its `ON CONFLICT DO UPDATE` clause so a
    recreated file at a previously soft-deleted path becomes live again.
    """
    captured: list[str] = []

    class FakeSession:
        async def execute(self, stmt: Any) -> None:
            captured.append(
                str(stmt.compile(dialect=PG_DIALECT, compile_kwargs={"literal_binds": True}))
            )

    await api.record_file(
        FakeSession(),  # type: ignore[arg-type]
        uuid.uuid4(),
        FileStat(path="notes/recreated.md", size=12, mtime=NOW, etag="etag-1"),
        content_hash="abc",
        origin="external",
        document_id=uuid.uuid4(),
        synced_version=1,
        last_op="sync",
    )
    assert len(captured) == 1
    sql = captured[0]
    assert "ON CONFLICT" in sql
    update_clause = sql.split("DO UPDATE SET", 1)[1]
    assert "deleted_at = NULL" in update_clause


class _FakeArchiveBackend:
    def __init__(
        self,
        folder_id: uuid.UUID,
        files_map: dict[str, bytes],
        pack_bytes: bytes,
        *,
        pack_present: bool,
        on_delete: Any,
    ) -> None:
        self._pack_path = archive.pack_path(folder_id)
        self._files_map = files_map
        self._pack_bytes = pack_bytes
        self._pack_present = pack_present
        self._on_delete = on_delete

    async def stat(self, path: str) -> Any:
        if path == self._pack_path:
            return SimpleNamespace(etag="e1") if self._pack_present else None
        return None

    async def ensure_folder(self, _path: str) -> None:
        return None

    async def write(self, path: str, chunks: Any, _etag: Any) -> None:
        async for _ in chunks:
            pass
        if path == self._pack_path:
            self._pack_present = True

    async def read(self, path: str) -> Any:
        if path == self._pack_path:
            yield self._pack_bytes
        else:
            yield self._files_map["a.md"]

    async def delete(self, path: str) -> None:
        self._on_delete(path)


@pytest.mark.req("FR-15.6", "REL-2")
@pytest.mark.wp("P2-18")
async def test_issue_226_archive_defers_storage_delete_until_after_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-226-03
    `archive_folder` does not delete live storage files before the DB transaction commits:
    a commit failure leaves every original file intact.
    """
    ws_id = uuid.uuid4()
    project_id = uuid.uuid4()
    folder_id = uuid.uuid4()
    folder_row = {
        "id": folder_id,
        "project_id": project_id,
        "location_id": uuid.uuid4(),
        "root_path": "proj",
        "mode": "tumnis_made",
    }
    deletes: list[str] = []
    files_map = {"a.md": b"hello"}
    backend = _FakeArchiveBackend(
        folder_id,
        files_map,
        archive._pack(files_map),
        pack_present=False,
        on_delete=deletes.append,
    )

    @contextlib.asynccontextmanager
    async def failing_commit_session(_ctx: Any) -> Any:
        yield object()
        raise RuntimeError("simulated DB commit failure")

    async def fake_folder(_s: Any, _pid: uuid.UUID) -> dict[str, Any]:
        return folder_row

    async def fake_tree(_backend: Any, _root: str) -> dict[str, bytes]:
        return dict(files_map)

    async def fake_put_blob(*_args: Any, **_kwargs: Any) -> None:
        return None

    @contextlib.asynccontextmanager
    async def open_backend(*_args: Any, **_kwargs: Any) -> Any:
        yield backend

    monkeypatch.setattr(archive, "tenant_session", failing_commit_session)
    monkeypatch.setattr(archive, "_folder", fake_folder)
    monkeypatch.setattr(archive, "_tree", fake_tree)
    monkeypatch.setattr(api, "open_backend", open_backend)
    monkeypatch.setattr(blobs, "put_blob", fake_put_blob)

    with pytest.raises(RuntimeError, match="simulated DB commit failure"):
        await archive.archive_folder(ws_id, project_id)
    assert deletes == []


@pytest.mark.req("FR-15.12", "REL-2")
@pytest.mark.wp("P2-18")
async def test_issue_226_unarchive_deletes_pack_after_commit_and_reembeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-226-04
    `unarchive_folder` deletes the archive pack only after DB commit and invokes
    `embed_document` for every restored chunk's document version.
    """
    ws_id = uuid.uuid4()
    project_id = uuid.uuid4()
    folder_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    ver_id = uuid.uuid4()
    folder_row = {
        "id": folder_id,
        "project_id": project_id,
        "location_id": uuid.uuid4(),
        "root_path": "proj",
        "mode": "tumnis_made",
    }
    files_map = {"a.md": b"hello"}
    manifest = blobs.Manifest.of_files(files_map)
    events: list[str] = []
    embedded: list[tuple[uuid.UUID, uuid.UUID | None]] = []
    backend = _FakeArchiveBackend(
        folder_id,
        files_map,
        archive._pack(files_map),
        pack_present=True,
        on_delete=lambda p: events.append(f"delete:{p}"),
    )

    @contextlib.asynccontextmanager
    async def tracking_session(_ctx: Any) -> Any:
        yield object()
        events.append("commit")

    @contextlib.asynccontextmanager
    async def open_backend(*_args: Any, **_kwargs: Any) -> Any:
        yield backend

    pack_meta = json.dumps(
        {"path": archive.pack_path(folder_id), "root": "proj", "manifest": manifest.entries}
    ).encode()
    chunk_rows = blobs.encode_rows(
        [{"id": str(uuid.uuid4()), "document_id": str(doc_id), "document_version_id": str(ver_id)}]
    )

    async def fake_folder(_s: Any, _pid: uuid.UUID) -> dict[str, Any]:
        return folder_row

    async def fake_tree(_backend: Any, _root: str) -> dict[str, bytes]:
        return dict(files_map)

    async def fake_blobs(_s: Any, *, module: str, kind: str, project_id: uuid.UUID) -> list[Any]:
        if kind == archive.FOLDER_PACK:
            return [(str(folder_id), pack_meta)]
        if kind == archive.CHUNKS:
            return [("project", chunk_rows)]
        return []

    async def noop(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def spy_embed(_ctx: Any, did: uuid.UUID, vid: uuid.UUID | None = None) -> int:
        embedded.append((did, vid))
        return 1

    monkeypatch.setattr(archive, "tenant_session", tracking_session)
    monkeypatch.setattr(archive, "_folder", fake_folder)
    monkeypatch.setattr(archive, "_tree", fake_tree)
    monkeypatch.setattr(api, "open_backend", open_backend)
    monkeypatch.setattr(blobs, "blobs", fake_blobs)
    monkeypatch.setattr(blobs, "delete_blobs", noop)
    monkeypatch.setattr(blobs, "restore_rows", noop)
    monkeypatch.setattr(api, "embed_document", spy_embed)

    await archive.unarchive_folder(ws_id, project_id)
    pack_key = f"delete:{archive.pack_path(folder_id)}"
    assert pack_key in events
    assert events.index("commit") < events.index(pack_key)
    assert embedded == [(doc_id, ver_id)]
