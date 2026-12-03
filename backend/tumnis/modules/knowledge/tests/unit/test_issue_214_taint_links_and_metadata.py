"""Taint propagation on knowledge links and metadata-only document edits (#214)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from tumnis.modules.knowledge import api


@pytest.mark.req("SAF-1", "FR-15.5")
@pytest.mark.wp("P2-08")
async def test_issue_214_add_link_propagates_agent_origin_and_taint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-214-01
    `knowledge.api.add_link` called with `origin="agent"` or `tainted=True` writes
    `trust="untrusted"` / `tainted=True` rather than hardcoded `trusted` / `False`.
    """
    captured: list[dict[str, Any]] = []

    async def fake_check_project(_s: Any, _pid: uuid.UUID | None) -> None:
        return None

    class FakeSession:
        async def execute(self, stmt: Any) -> Any:
            params = stmt.compile().params
            captured.append(dict(params))

            class _Res:
                def mappings(self) -> Any:
                    return self

                def one(self) -> dict[str, Any]:
                    return {"id": uuid.uuid4(), "project_id": params.get("project_id")}

            return _Res()

    monkeypatch.setattr(api, "_check_project", fake_check_project)
    monkeypatch.setattr(api, "announce", lambda *_a, **_kw: None)
    monkeypatch.setattr(api, "_dto", lambda row: row)

    await api.add_link(
        FakeSession(),  # type: ignore[arg-type]
        uuid.uuid4(),
        "https://example.com/spec",
        "External spec",
        origin="agent",
        tainted=True,
    )
    assert captured[0]["trust"] == "untrusted"
    assert captured[0]["tainted"] is True


@pytest.mark.req("SAF-1", "FR-15.5")
@pytest.mark.wp("P2-08")
async def test_issue_214_metadata_only_edit_propagates_taint_and_trust(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-214-02
    A metadata-only `edit_document` (`body_md=None`, e.g. changing title/tags/pinned)
    by a tainted or agent caller sets `tainted=True` and `trust="untrusted"`.
    """
    seen_values: list[dict[str, Any]] = []

    async def fake_refuse_synced(_s: Any, _doc_id: uuid.UUID) -> None:
        return None

    async def fake_set_fields(
        _s: Any, _doc_id: uuid.UUID, values: dict[str, Any], _ver: int
    ) -> Any:
        seen_values.append(dict(values))
        return type("Doc", (), {"version": 2})()

    monkeypatch.setattr(api, "_refuse_synced", fake_refuse_synced)
    monkeypatch.setattr(api, "_set_fields", fake_set_fields)

    await api.edit_document(
        object(),  # type: ignore[arg-type]
        uuid.uuid4(),
        expected_version=1,
        title="Retitled by tainted agent",
        origin="agent",
        tainted=True,
    )
    assert len(seen_values) == 1
    assert seen_values[0]["tainted"] is True
    assert seen_values[0]["trust"] == "untrusted"
