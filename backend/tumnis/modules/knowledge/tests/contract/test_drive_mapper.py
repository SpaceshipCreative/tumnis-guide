"""Recorded Drive v3 changes and their canonical, read-only documents."""

from importlib import import_module
from pathlib import Path
from typing import Any

import pytest

from tumnis.core.adapters.errors import AdapterRejected
from tumnis.core.clock import FixedClock
from tumnis.modules.integrations.connector_contract import load_recordings

CASES = Path(__file__).resolve().parents[1] / "recordings" / "google_drive"
MODULE = "tumnis.modules.knowledge.adapters.google_drive"
pytestmark = [pytest.mark.contract, pytest.mark.wp("P3-11"), pytest.mark.req("FR-15.9")]


@pytest.mark.req("FR-15.8")
def test_recordings_map_to_documents() -> None:
    """T-P3-11-04"""
    drive = import_module(MODULE)
    cases = load_recordings(CASES)
    assert {row.name for row in cases} >= {"document", "shared_slides", "spreadsheet"}
    for case in cases:
        result = drive.map_document(case.raw)
        assert [item.model_dump(mode="json") for item in result] == case.expected


async def test_only_linked_changes_advance_their_document_revision(clock: FixedClock) -> None:
    """T-P3-11-24"""
    drive = import_module(MODULE)
    fake = drive.GoogleDriveFake()
    cases = {case.name: case.raw.payload for case in load_recordings(CASES)}
    first, second = cases["changes_list_two_pages"]["pages"]
    fake.script("changes", first)
    fake.script(
        "changes",
        {
            **second,
            "changes": [
                *second["changes"],
                {"fileId": "sheet-c", "file": cases["spreadsheet"]},
                {"fileId": "gone", "removed": True},
                {"fileId": "other", "removed": True},
                {"fileId": "trash", "file": {"id": "trash", "trashed": True}},
            ],
        },
    )
    source = drive.GoogleDriveConnector(
        reader=fake,
        clock=clock,
        linked_ids={"doc-a", "slides-b", "gone", "trash"},
        revisions={"doc-a": "3", "slides-b": "4"},
    )
    page = await source.sync({"start_page_token": "begin"})
    assert not page.items
    assert not page.deleted
    assert page.has_more
    assert page.next_cursor == {"start_page_token": "middle"}
    final = await source.sync(page.next_cursor)
    assert [item.external_id for item in final.items] == ["slides-b"]
    assert final.items[0].payload == cases["shared_slides"]
    assert final.items[0].fetched_at == clock.now()
    assert set(final.deleted) == {"gone", "trash"}
    assert final.next_cursor == {"start_page_token": "last"}
    assert not final.has_more
    assert fake.calls == [("changes", "begin"), ("changes", "middle")]


async def test_invalid_change_page_does_not_advance_or_skip_items(clock: FixedClock) -> None:
    """T-P3-11-25"""
    drive = import_module(MODULE)
    reader = drive.GoogleDriveFake()
    connector = drive.GoogleDriveConnector(
        reader=reader, linked_ids={"doc-a"}, revisions={}, clock=clock
    )
    cursor = {"start_page_token": "begin"}
    body: dict[str, Any]
    for body in (
        {"changes": []},
        {"changes": [], "nextPageToken": "begin"},
        {"changes": [{"fileId": "doc-a", "file": {"id": "doc-b"}}], "newStartPageToken": "last"},
        {"changes": [{"fileId": "doc-a"}], "newStartPageToken": "last"},
    ):
        reader.script("changes", body)
        with pytest.raises(AdapterRejected):
            await connector.sync(cursor)
        assert cursor == {"start_page_token": "begin"}


@pytest.mark.req("FR-15.8", "SEC-7")
@pytest.mark.parametrize("invalid", ["next\x00page", "next\ud800page", "café"])
async def test_drive_rejects_malformed_or_repeated_page_tokens(invalid: str) -> None:
    """T-P3-11-51"""
    drive = import_module(MODULE)
    reader = drive.GoogleDriveFake()
    reader.script("changes", {"changes": [], "nextPageToken": invalid})
    reader.script("children", {"files": [], "nextPageToken": invalid})
    connector = drive.GoogleDriveConnector(reader=reader)
    with pytest.raises(AdapterRejected):
        await connector.sync({"start_page_token": "café"})
    with pytest.raises(AdapterRejected):
        await reader.children("root-a", "café")
