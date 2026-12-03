"""Unscanned/quarantined synced files must never overwrite documents.body_md before ClamAV
clears the version (#209)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from tumnis.modules.knowledge import api, store, sync
from tumnis.modules.knowledge.sync_rules import Action, SyncDecision

pytestmark = [pytest.mark.req("SEC-10", "FR-15.6"), pytest.mark.wp("P1-16")]


class _FakeSession:
    def __init__(self, *, returning_version: int = 4) -> None:
        self.scalar_stmts: list[Any] = []
        self.exec_stmts: list[Any] = []
        self._returning_version = returning_version

    async def scalar(self, stmt: Any) -> Any:
        self.scalar_stmts.append(stmt)
        return self._returning_version

    async def execute(self, stmt: Any) -> Any:
        self.exec_stmts.append(stmt)
        return SimpleNamespace(
            one=lambda: SimpleNamespace(body_md="verified clean text", content_hash=b"\xab" * 32)
        )


def _apply(session: _FakeSession, doc: dict[str, Any]) -> sync._Apply:
    item = {
        "path": "acme/report.txt",
        "decision": SyncDecision(action=Action.NEW_VERSION_FROM_FOLDER).model_dump(mode="json"),
        "prev": None,
        "remote": None,
        "local": None,
        "project_id": str(uuid4()),
    }
    return sync._Apply(
        session,  # type: ignore[arg-type]
        backend=SimpleNamespace(),
        location_id=uuid4(),
        item=item,
        record=None,
        doc=doc,  # type: ignore[arg-type]
    )


async def test_issue_209_from_folder_never_writes_unscanned_file_body_to_documents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When a synced file already has a released version, `from_folder` queues a new
    `pending_scan` version without overwriting `documents.body_md` or `content_hash`.
    Only `store.mark_ready` promotes the verified version's text and hash onto `documents`."""
    new_version_id = uuid4()
    add_version_calls: list[dict[str, Any]] = []

    async def _fake_add_version(
        s: Any,
        document_id: UUID,
        data: bytes,
        body_md: str | None,
        *,
        status: str = "pending_scan",
        source_name: str | None = None,
    ) -> UUID:
        add_version_calls.append(
            {
                "document_id": document_id,
                "data": data,
                "body_md": body_md,
                "status": status,
                "source_name": source_name,
            }
        )
        return new_version_id

    monkeypatch.setattr(api, "add_version", _fake_add_version)

    doc: dict[str, Any] = {
        "id": uuid4(),
        "kind": "file",
        "source": "folder",
        "status": "ready",
        "current_version_id": uuid4(),
        "body_md": "previous clean text",
        "version": 3,
    }
    fake_s = _FakeSession(returning_version=4)
    apply = _apply(fake_s, doc)

    version = await apply.from_folder(doc, b"UNSCANNED-MALWARE-TEXT", restore=False)

    assert len(add_version_calls) == 1
    assert add_version_calls[0]["status"] == "pending_scan"
    assert add_version_calls[0]["body_md"] is None
    # `documents` must not be touched with unscanned body_md/content_hash.
    assert fake_s.scalar_stmts == []
    assert version == 3
    assert apply.extract == [[str(new_version_id), "acme/report.txt"]]

    # With restore=True, only deleted_at=None is written (still never body_md or content_hash).
    fake_restore = _FakeSession(returning_version=4)
    apply_restore = _apply(fake_restore, doc)
    await apply_restore.from_folder(doc, b"UNSCANNED-MALWARE-TEXT", restore=True)
    assert len(fake_restore.scalar_stmts) == 1
    compiled = fake_restore.scalar_stmts[0].compile()
    assert "body_md" not in compiled.params
    assert "content_hash" not in compiled.params
    assert compiled.params.get("deleted_at") is None

    # Once ClamAV + Docling complete, `store.mark_ready` promotes body_md and content_hash.
    fake_ready = _FakeSession()
    info = store.VersionInfo(
        version_id=new_version_id,
        document_id=doc["id"],
        version_no=2,
        size=19,
        status="extracting",
        source_name="report.txt",
        mime="text/plain",
        project_id=uuid4(),
        title="report.txt",
        kind="file",
        trust="untrusted",
        path="report.txt",
        location_id=uuid4(),
        current_version_id=doc["current_version_id"],
    )

    async def _fake_info(_s: Any, _vid: UUID) -> store.VersionInfo:
        return info

    async def _fake_emit(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(store, "version_info", _fake_info)
    monkeypatch.setattr(store, "emit", _fake_emit)
    await store.mark_ready(fake_ready, new_version_id)  # type: ignore[arg-type]
    doc_update = fake_ready.exec_stmts[1].compile()
    assert doc_update.params.get("body_md") == "verified clean text"
    assert doc_update.params.get("content_hash") == b"\xab" * 32
