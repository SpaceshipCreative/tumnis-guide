"""A Calendar account's selected files become project knowledge (P3-11)."""

from __future__ import annotations

from datetime import timedelta
from importlib import import_module
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest

from tumnis.core.tenancy import tenant_session
from tumnis.modules.calendar import api as calendar
from tumnis.modules.integrations import api as integrations
from tumnis.modules.knowledge.tests.integration._s3_source import (
    ExtractLog,
    source_documents,
    version_numbers,
    wait_terminal,
)
from tumnis.modules.projects import api as projects

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi import FastAPI

    from tests._auth import SessionClient
    from tests.fixtures import Recording, WorkerKillerFactory, WorkspaceHandle
    from tumnis.core.clock import FixedClock

pytestmark = [
    pytest.mark.integration,
    pytest.mark.enable_socket,
    pytest.mark.wp("P3-11"),
    pytest.mark.req("FR-15.9"),
]
ROOT = "/v1/knowledge/sources/google"
DOC = "application/vnd.google-apps.document"
SLIDES = "application/vnd.google-apps.presentation"
FILE = "https://www.googleapis.com/auth/drive.file"
FOLDER = "https://www.googleapis.com/auth/drive.readonly"
DRIVE = "tumnis.modules.knowledge.adapters.google_drive"
SYNC = "tumnis.modules.knowledge.drive_sync"


async def _account(ws: WorkspaceHandle, clock: FixedClock, scope: str = FILE) -> dict[str, str]:
    api = import_module("tumnis.modules.calendar.api")
    account = await calendar.connect_account(
        ws.ctx,
        api.TokenSet(
            access_token="synthetic-only",
            expires_at=clock.now() + timedelta(days=3650),
            scope=scope,
        ),
        [api.CalendarInfo(id="owner@example.com", summary="Studio", primary=True)],
    )
    async with tenant_session(ws.ctx) as session:
        project = await projects.create_project(
            session, ws.ctx.actor, projects.ProjectCreate(name=f"Studio {uuid4()}"), now=clock.now()
        )
    return {"connection_id": str(account.connection_id), "project_id": str(project.id)}


def _pick(key: str = "doc-a", mime: str = DOC) -> dict[str, str]:
    return {"id": key, "name": "Browser suggestion", "mimeType": mime}


def _doc(key: str = "doc-a") -> dict[str, Any]:
    return {
        "id": key,
        "name": "Studio brief",
        "mimeType": DOC,
        "version": "3",
        "owners": [{"emailAddress": "owner@example.com"}],
        "webViewLink": f"https://docs.google.com/document/d/{key}/edit",
    }


async def _link(
    http: SessionClient, ws: WorkspaceHandle, clock: FixedClock, *, slides: bool = False
) -> UUID:
    ids = await _account(ws, clock)
    picks = [_pick(), _pick("slides-b", SLIDES)] if slides else [_pick()]
    added = await http.post(ROOT + "/picks", json={**ids, "files": picks})
    assert added.status_code == 201
    assert len(added.json()["links"]) == len(picks)
    assert "synthetic-only" not in added.text
    return UUID(ids["connection_id"])


async def _sync(ws: WorkspaceHandle, cid: UUID, reader: Any, clock: FixedClock) -> None:
    await import_module(SYNC).sync_source(
        ws.ctx, cid, reader=reader, clock=clock, extract=ExtractLog([])
    )


def _reader() -> Any:
    fake = import_module(DRIVE).GoogleDriveFake()
    fake.script("start_page_token", "begin")
    fake.script("metadata", _doc())
    fake.script("export", b"# Studio brief")
    return fake


async def test_folder_mode_refused_in_hosted_mode(
    app: FastAPI, session_client: SessionClient, knowledge_ws: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-11-03"""
    app.state.settings.deployment_mode = "hosted"
    ids = await _account(knowledge_ws, clock, FOLDER)
    for endpoint, body in (
        ("/folders", {**ids, "folder_id": "folder-a"}),
        ("/authorize", {"connection_id": ids["connection_id"], "folder": True}),
    ):
        response = await session_client.post(ROOT + endpoint, json=body)
        assert response.status_code == 403
        assert response.json()["code"] == "folder_mode_unavailable"
    result = await session_client.get(ROOT, params={"project_id": ids["project_id"]})
    assert result.json()["folder_mode_allowed"] is False
    assert result.json()["links"] == []


async def test_changes_feed_skips_unchanged_files(
    session_client: SessionClient,
    knowledge_ws: WorkspaceHandle,
    clock: FixedClock,
    recordings: Callable[[str], list[Recording]],
) -> None:
    """T-P3-11-05"""
    cid = await _link(session_client, knowledge_ws, clock, slides=True)
    pages = next(
        raw["payload"]["pages"]
        for raw, _ in recordings("google_drive")
        if raw["record_type"] == "changes"
    )
    reader = _reader()
    reader.script("metadata", pages[1]["changes"][0]["file"] | {"version": "4"})
    reader.script("export", b"Older")
    await _sync(knowledge_ws, cid, reader, clock)
    reader.calls.clear()
    for page in pages:
        reader.script("changes", page)
    reader.script("export", b"Newer")
    await _sync(knowledge_ws, cid, reader, clock)
    assert reader.calls == [
        ("changes", "begin"),
        ("changes", "middle"),
        ("export", "slides-b", "text/plain"),
    ]
    assert await integrations.get_sync_cursor(knowledge_ws.ctx, cid, scope="google_drive") == {
        "start_page_token": "last"
    }
    docs = await source_documents(knowledge_ws, cid)
    assert await version_numbers(knowledge_ws, docs["doc-a"]["id"]) == [1]
    assert await version_numbers(knowledge_ws, docs["slides-b"]["id"]) == [1, 2]
    assert docs["slides-b"]["source_revision"] == "5"
    assert docs["slides-b"]["tainted"]
    assert not docs["doc-a"]["tainted"]


@pytest.mark.req("FR-15.8")
async def test_synced_items_are_read_only(
    session_client: SessionClient, knowledge_ws: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-11-07"""
    cid = await _link(session_client, knowledge_ws, clock)
    await _sync(knowledge_ws, cid, _reader(), clock)
    doc = (await source_documents(knowledge_ws, cid))["doc-a"]
    assert doc["title"] == "Studio brief"
    assert doc["kind"] == "synced"
    assert doc["source"] == "google_drive"
    assert doc["provider_url"] == _doc()["webViewLink"]
    edited = await session_client.patch(
        f"/v1/knowledge/documents/{doc['id']}", json={"title": "New", "version": doc["version"]}
    )
    assert edited.status_code == 409
    assert edited.json()["code"] == "read_only_source"


@pytest.mark.req("FR-15.8")
async def test_removed_at_source_moves_to_trash(
    session_client: SessionClient, knowledge_ws: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-11-08"""
    cid = await _link(session_client, knowledge_ws, clock)
    reader = _reader()
    await _sync(knowledge_ws, cid, reader, clock)
    reader.script(
        "changes", {"changes": [{"fileId": "doc-a", "removed": True}], "newStartPageToken": "gone"}
    )
    await _sync(knowledge_ws, cid, reader, clock)
    assert not await source_documents(knowledge_ws, cid)
    assert "doc-a" in await source_documents(knowledge_ws, cid, trashed=True)


async def test_export_over_10mb_marks_item_error(
    session_client: SessionClient, knowledge_ws: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-11-09"""
    ids = await _account(knowledge_ws, clock)
    await session_client.post(ROOT + "/picks", json={**ids, "files": [_pick()]})
    drive = import_module(DRIVE)
    reader = drive.GoogleDriveFake()
    reader.script("start_page_token", "begin")
    reader.script("metadata", _doc())
    reader.script("export", drive.DriveTooLarge())
    await _sync(knowledge_ws, UUID(ids["connection_id"]), reader, clock)
    listed = await session_client.get(ROOT, params={"project_id": ids["project_id"]})
    [item] = listed.json()["links"]
    assert item["status"] == "error"
    assert item["status_detail"] == "Too large to export from Google"
    assert item["document_id"] is None


async def test_sync_cadence_default_10_minutes() -> None:
    """T-P3-11-11"""
    schedules = import_module("tumnis.modules.knowledge.workflows").schedules()
    [drive] = [s for s in schedules if s["schedule_name"] == "knowledge-google-drive-tick"]
    assert drive["schedule"] == "*/10 * * * *"
    assert drive["queue_name"] == "sync"


async def test_linking_requires_grant_and_rejects_browser_tokens(
    session_client: SessionClient, knowledge_ws: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-11-12"""
    ids = await _account(
        knowledge_ws, clock, "https://www.googleapis.com/auth/calendar.events.readonly"
    )
    body = {**ids, "files": [_pick()]}
    response = await session_client.post(ROOT + "/picks", json=body)
    assert response.status_code == 403
    assert response.json()["code"] == "drive_consent_required"
    for invalid in (
        {"access_token": "never-store"},
        {"files": [_pick("../other")]},
        {"files": [_pick(mime="application/zip")]},
    ):
        refused = await session_client.post(ROOT + "/picks", json=body | invalid)
        assert refused.status_code == 422


async def test_duplicate_picks_do_not_reassign_files_and_unlink_trashes_only_the_local_copy(
    session_client: SessionClient, knowledge_ws: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-11-13"""
    ids = await _account(knowledge_ws, clock)
    body = {**ids, "files": [_pick()]}
    added = await session_client.post(ROOT + "/picks", json=body)
    assert added.status_code == 201
    [link] = added.json()["links"]
    duplicate = await session_client.post(ROOT + "/picks", json=body)
    assert [x["id"] for x in duplicate.json()["links"]] == [link["id"]]
    other = await _account(knowledge_ws, clock)
    conflict = await session_client.post(ROOT + "/picks", json={**other, "files": [_pick()]})
    assert conflict.status_code == 409
    cid = UUID(ids["connection_id"])
    await _sync(knowledge_ws, cid, _reader(), clock)
    removed = await session_client.delete(ROOT + "/picks/" + link["id"])
    assert removed.status_code == 204
    assert "doc-a" in await source_documents(knowledge_ws, cid, trashed=True)
    assert (await session_client.get(ROOT, params={"project_id": ids["project_id"]})).json()[
        "links"
    ] == []


async def test_folder_sync_follows_children_and_reconciles_departures(
    session_client: SessionClient, knowledge_ws: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-11-14"""
    ids = await _account(knowledge_ws, clock, FOLDER)
    cid = UUID(ids["connection_id"])
    folder = await session_client.post(ROOT + "/folders", json={**ids, "folder_id": "folder-a"})
    assert folder.status_code == 201
    reader = import_module(DRIVE).GoogleDriveFake()
    reader.script("start_page_token", "begin")
    reader.script(
        "children",
        {
            "files": [_doc(), _doc("pdf") | {"mimeType": "application/pdf", "name": "Proof.pdf"}],
            "nextPageToken": "next",
        },
    )
    reader.script(
        "children", {"files": [_doc("nested") | {"mimeType": "application/vnd.google-apps.folder"}]}
    )
    reader.script("export", b"# Brief")
    reader.script("download", b"%PDF-1.7")
    await _sync(knowledge_ws, cid, reader, clock)
    assert set(await source_documents(knowledge_ws, cid)) == {"doc-a", "pdf"}
    reader.script(
        "children", {"files": [_doc("pdf") | {"mimeType": "application/pdf", "name": "Proof.pdf"}]}
    )
    reader.script("changes", {"changes": [], "newStartPageToken": "next"})
    await _sync(knowledge_ws, cid, reader, clock)
    assert set(await source_documents(knowledge_ws, cid)) == {"pdf"}
    assert "doc-a" in await source_documents(knowledge_ws, cid, trashed=True)


@pytest.mark.req("REL-3")
async def test_drive_page_commit_survives_a_worker_kill(
    session_client: SessionClient,
    knowledge_ws: WorkspaceHandle,
    clock: FixedClock,
    worker_killer: WorkerKillerFactory,
) -> None:
    """T-P3-11-15"""
    cid = await _link(session_client, knowledge_ws, clock)
    killer = worker_killer("knowledge.drive.page_committed", events=0)
    workflow_id = f"drive-restart:{cid}"
    code = await killer.enqueue_until_killed(
        queue_name="sync",
        workflow_name="knowledge_google_drive_sync",
        workflow_id=workflow_id,
        args=[str(knowledge_ws.id), str(cid)],
    )
    assert code == 137, killer.log_tail()
    assert await killer.restart_until_done(workflow_id) == "SUCCESS", killer.log_tail()
    doc = (await source_documents(knowledge_ws, cid))["doc-a"]
    assert await version_numbers(knowledge_ws, doc["id"]) == [1]
    assert await integrations.get_sync_cursor(knowledge_ws.ctx, cid, scope="google_drive") == {
        "start_page_token": "begin"
    }


@pytest.mark.req("REL-3")
async def test_scheduled_drive_poll_enqueues_one_sync_across_worker_restart(
    session_client: SessionClient,
    knowledge_ws: WorkspaceHandle,
    clock: FixedClock,
    worker_killer: WorkerKillerFactory,
) -> None:
    """T-P3-11-16"""
    cid = await _link(session_client, knowledge_ws, clock)
    killer = worker_killer("knowledge.drive.tick_enqueued", events=0)
    workflow_id = f"drive-tick:{cid}"
    at = clock.now()
    result = await killer.enqueue_until_killed(
        queue_name="sync",
        workflow_name="knowledge_google_drive_tick",
        workflow_id=workflow_id,
        args=[at, None],
        timeout_s=25,
    )
    assert result == 137, killer.log_tail()
    assert await killer.restart_until_done(workflow_id) == "SUCCESS", killer.log_tail()
    jobs = killer.dbos_client().list_workflows(name="knowledge_google_drive_sync")
    assert [job.workflow_id for job in jobs] == [f"google-drive:{cid}:{at.isoformat()}"]


@pytest.mark.req("SEC-10", "FR-15.8")
async def test_import_runs_the_scan_and_extraction_pipeline_before_reading(
    session_client: SessionClient, extract_env: Any, clock: FixedClock, dbos: Any, db: Any
) -> None:
    """T-P3-11-17"""
    ws = extract_env.ws
    cid = await _link(session_client, ws, clock)
    await import_module(SYNC).sync_source(ws.ctx, cid, reader=_reader(), clock=clock)
    doc = (await source_documents(ws, cid))["doc-a"]
    assert await wait_terminal(db, doc["id"]) == "ready"
    current = (await source_documents(ws, cid))["doc-a"]
    assert current["kind"] == "synced"
    assert current["source_revision"] == "3"
    assert "Studio brief" in current["body_md"]
    assert current["current_version_id"]
    assert "scan" in extract_env.steps


async def test_drive_reconnect_clears_error_without_duplicate_export(
    session_client: SessionClient, knowledge_ws: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-11-18"""
    ids = await _account(knowledge_ws, clock)
    cid = UUID(ids["connection_id"])
    await session_client.post(ROOT + "/picks", json={**ids, "files": [_pick()]})
    reader = _reader()
    await _sync(knowledge_ws, cid, reader, clock)
    reader.script("changes", integrations.ReauthRequired("google_drive", "revoked"))
    await _sync(knowledge_ws, cid, reader, clock)
    params = {"project_id": ids["project_id"]}
    assert (await session_client.get(ROOT, params=params)).json()["links"][0]["status"] == "error"
    reader.script("metadata", _doc())
    reader.calls.clear()
    await _sync(knowledge_ws, cid, reader, clock)
    [link] = (await session_client.get(ROOT, params=params)).json()["links"]
    assert link["status"] == "synced"
    assert link["status_detail"] is None
    assert all(call[0] != "export" for call in reader.calls)


async def test_drive_restoration_on_later_page_keeps_the_project_copy(
    session_client: SessionClient, knowledge_ws: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-11-19"""
    cid = await _link(session_client, knowledge_ws, clock)
    reader = _reader()
    await _sync(knowledge_ws, cid, reader, clock)
    reader.script(
        "changes", {"changes": [{"fileId": "doc-a", "removed": True}], "nextPageToken": "later"}
    )
    reader.script(
        "changes", {"changes": [{"fileId": "doc-a", "file": _doc()}], "newStartPageToken": "end"}
    )
    reader.script("export", b"# Studio brief")
    await _sync(knowledge_ws, cid, reader, clock)
    assert "doc-a" in await source_documents(knowledge_ws, cid)
    assert not await source_documents(knowledge_ws, cid, trashed=True)


async def test_drive_folder_shows_a_failed_child_and_recovers_after_retry(
    session_client: SessionClient, knowledge_ws: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-11-50"""
    ids = await _account(knowledge_ws, clock, FOLDER)
    cid = UUID(ids["connection_id"])
    await session_client.post(ROOT + "/folders", json={**ids, "folder_id": "a-folder"})
    drive = import_module(DRIVE)
    reader = drive.GoogleDriveFake()
    reader.script("children", {"files": [_doc()]})
    reader.script("export", drive.DriveTooLarge())
    await _sync(knowledge_ws, cid, reader, clock)
    params = {"project_id": ids["project_id"]}
    [link] = (await session_client.get(ROOT, params=params)).json()["links"]
    assert "a-folder" in link["name"]
    assert link["status"] == "error"
    assert "Studio brief" in link["status_detail"]
    assert "Too large" in link["status_detail"]
    reader.script("children", {"files": [_doc() | {"version": "4"}]})
    reader.script("export", b"# Smaller brief")
    await _sync(knowledge_ws, cid, reader, clock)
    [recovered] = (await session_client.get(ROOT, params=params)).json()["links"]
    assert recovered["status"] == "synced"
    assert recovered["status_detail"] is None
