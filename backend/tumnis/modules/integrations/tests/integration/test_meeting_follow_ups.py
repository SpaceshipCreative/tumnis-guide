"""A meeting action becomes a real project follow-up only after confirmation."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

import pytest

from tumnis.modules.integrations.tests.integration._integrations import (
    LATER,
    T0,
    item,
    new_connection,
    page,
)

if TYPE_CHECKING:
    from tests._auth import SessionClient
    from tests._pg import DbUrls
    from tests.fixtures import WorkspaceHandle

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket]


@pytest.mark.wp("P3-17")
@pytest.mark.req("FR-2.6", "FR-14.2", "FR-14.3", "J5", "SAF-1")
@pytest.mark.xfail(strict=True, reason="spec:P3-17")
async def test_confirmed_meeting_follow_up_is_linked_once_and_rechecks_the_source(  # noqa: PLR0915
    session_client: SessionClient, db: DbUrls, workspace: WorkspaceHandle
) -> None:
    """T-P3-17-02"""
    from tumnis.core.tenancy import tenant_session  # noqa: PLC0415
    from tumnis.modules.integrations import api  # noqa: PLC0415
    from tumnis.modules.integrations.adapters.fake import ScriptedConnector  # noqa: PLC0415
    from tumnis.modules.tasks import api as tasks  # noqa: PLC0415

    client = session_client
    contact = "jo@example.org"
    links = [{"kind": "person", "value": v} for v in (contact, "absent@example.com")]
    project = (await client.post("/v1/projects", json={"name": "Press", "links": links})).json()
    other = (
        await client.post(
            "/v1/projects",
            json={"name": "Other", "links": [{"kind": "domain", "value": "example.org"}]},
        )
    ).json()
    connection = new_connection(db, workspace.id, kind="notes", provider="granola")
    source = ScriptedConnector()
    actions = ["Send proof", "Call Jo"]
    await api.ingest_page(
        workspace.ctx,
        connection,
        source,
        page(item("weekly", "note", T0, attendees=[contact], action_items=actions)),
    )
    [preview] = (await client.get("/v1/meeting-notes")).json()["items"]
    note_id = preview["id"]
    note_path = f"/v1/meeting-notes/{note_id}"
    options = (await client.get(note_path)).json()["follow_up"]
    assert options["project_id"] == project["id"]
    assert options["contacts"] == [contact]
    proof, call = options["actions"]
    assert (proof["title"], proof["task_id"]) == ("Send proof", None)
    path = f"/v1/projects/{project['id']}/follow-ups"
    ref = {"note_id": note_id, "action_id": proof["id"]}
    body = {
        "meeting": ref,
        "contact": contact,
        "title": "Send revised art to Jo",
        "due_on": "2026-03-16",
    }
    assert (
        await client.post(f"/v1/projects/{other['id']}/follow-ups", json=body)
    ).status_code == 404
    assert (
        await client.post(path, json={**body, "contact": "absent@example.com"})
    ).status_code == 404
    assert (await client.post(path, json={**body, "message_id": note_id})).status_code == 422
    assert (
        await client.post(path, json={**body, "meeting": {**ref, "action_id": note_id}})
    ).status_code == 404

    headers = {"Idempotency-Key": "confirm-meeting-proof"}
    created = await client.post(path, json=body, headers=headers)
    assert created.status_code == 201, created.text
    task = created.json()
    assert (task["title"], task["due_on"], task["client_contact"]) == (
        body["title"],
        body["due_on"],
        contact,
    )
    assert (task["tainted"], task["label"]) == (True, "human")
    assert (await client.post(path, json=body, headers=headers)).json()["id"] == task["id"]
    async with tenant_session(workspace.ctx) as session:
        [link] = await tasks.context_item_ids(session, UUID(task["id"]))
        target = await api.get_context_item_ref(workspace.ctx, link, session=session)
        assert target is not None
        assert (target.target_type, target.target_id, target.tainted) == (
            "note",
            UUID(note_id),
            True,
        )

    await api.ingest_page(
        workspace.ctx,
        connection,
        source,
        page(
            item(
                "weekly",
                "note",
                LATER,
                attendees=[contact],
                action_items=["Call Jo", " Send   proof "],
            )
        ),
    )
    first, second = (await client.get(note_path)).json()["follow_up"]["actions"]
    assert (first["id"], first["task_id"]) == (call["id"], None)
    assert (second["id"], second["task_id"]) == (proof["id"], task["id"])
    duplicate = await client.post(path, json=body)
    assert (duplicate.status_code, duplicate.json()["code"]) == (409, "meeting_action_tracked")
    assert (
        await client.post(
            path, json={**body, "title": "Call Jo", "meeting": {**ref, "action_id": call["id"]}}
        )
    ).status_code == 201
    assert (await client.get("/v1/messages/unread-count")).json() == {"count": 0}
    await client.post("/v1/projects", json={"name": "Shared", "links": links})
    assert (await client.get(note_path)).json().get("follow_up") is None
    assert (await client.post(path, json=body)).status_code == 404
    await api.ingest_page(workspace.ctx, connection, source, page(deleted=["weekly"]))
    assert (await client.post(path, json=body)).status_code == 404
    assert (await client.get(f"/v1/tasks/{task['id']}")).status_code == 200
