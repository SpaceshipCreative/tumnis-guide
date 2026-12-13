"""The project Inbox consumes existing canonical messages, including before live OAuth."""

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
    rows,
)

if TYPE_CHECKING:
    from tests._auth import SessionClient
    from tests._pg import DbUrls
    from tests.fixtures import WorkspaceHandle

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket]


async def _mailbox(db: DbUrls, workspace: WorkspaceHandle) -> UUID:
    from tumnis.modules.integrations.adapters.fake import ScriptedConnector  # noqa: PLC0415
    from tumnis.modules.integrations.api import ingest_page  # noqa: PLC0415

    connection = new_connection(db, workspace.id)
    source = ScriptedConnector()
    mail = page(
        item(
            "m1",
            "message",
            T0,
            subject="Quote",
            sent_at=T0.isoformat(),
            **{"from": "team@example.com"},
        ),
        item(
            "m2",
            "message",
            T0,
            subject="Timing",
            sent_at=LATER.isoformat(),
            text="When?",
            **{"from": "JO@EXAMPLE.ORG"},
        ),
        item("m3", "message", T0, subject="Wrong domain", **{"from": "team@notexample.com"}),
        item("m4", "message", T0, subject="Sent", labels=["SENT"], **{"from": "me@example.com"}),
        item("m5", "message", T0, subject="Gone", **{"from": "jo@example.org"}),
    )
    await ingest_page(workspace.ctx, connection, source, mail)
    await ingest_page(workspace.ctx, connection, source, mail)
    await ingest_page(workspace.ctx, connection, source, page(deleted=["m5"]))
    return connection


@pytest.mark.req("FR-2.1", "FR-2.6", "FR-14.2", "SAF-1")
@pytest.mark.wp("P3-15")
async def test_client_inbox_only_promotes_a_matching_message_to_a_tainted_follow_up(
    session_client: SessionClient, db: DbUrls, workspace: WorkspaceHandle
) -> None:
    """T-P3-15-01"""
    client = session_client
    person = {"kind": "person", "name": "Jo Green", "value": "jo@example.org"}
    company = {"kind": "domain", "name": "North Studio", "value": "example.com"}
    repo = {"kind": "repo", "value": "example/site"}
    created = await client.post("/v1/projects", json={"name": "Launch", "links": [repo]})
    project = created.json()
    path = f"/v1/projects/{project['id']}"
    links = [repo, person, company]
    edited = await client.patch(path, json={"version": project["version"], "links": links})
    assert edited.status_code == 200, edited.text
    assert (await client.get(path)).json()["links"] == links

    connection = await _mailbox(db, workspace)
    messages = f"{path}/client-messages"
    result = await client.get(messages, params={"limit": 1})
    assert result.status_code == 200, result.text
    first = result.json()
    [newest] = first["items"]
    assert (newest["subject"], newest["contact"], newest["preview"]) == (
        "Timing",
        "jo@example.org",
        "When?",
    )
    assert first["next_cursor"]
    second = await client.get(messages, params={"cursor": first["next_cursor"]})
    assert [(m["subject"], m["contact"]) for m in second.json()["items"]] == [
        ("Quote", "example.com")
    ]
    follow = f"{path}/follow-ups"
    body = {"contact": person["value"], "title": "Confirm delivery", "due_on": "2026-03-10"}
    ids = {row["external_id"]: str(row["id"]) for row in rows(db, "messages", connection)}
    for wrong in ("m1", "m3", "m4"):
        refused = await client.post(follow, json={**body, "message_id": ids[wrong]})
        assert refused.status_code == 404
    assert (
        await client.post(follow, json={**body, "contact": "outsider@example.net"})
    ).status_code == 404
    manual = await client.post(follow, json={**body, "title": "Call Jo"})
    assert manual.status_code == 201, manual.text
    assert manual.json()["client_contact"] == "jo@example.org"
    headers = {"Idempotency-Key": "follow-up-timing"}
    linked = {**body, "message_id": newest["id"]}
    response = await client.post(follow, json=linked, headers=headers)
    assert response.status_code == 201, response.text
    task = response.json()
    assert task["project_id"] == project["id"]
    assert (task["tainted"], task["label"], task["due_on"]) == (True, "human", body["due_on"])
    replay = await client.post(follow, json=linked, headers=headers)
    assert replay.json()["id"] == task["id"]
    assert (await client.get(messages)).json()["items"][0]["task_id"] == task["id"]
    assert (await client.get(f"/v1/tasks/{task['id']}")).json()["client_contact"] == person["value"]

    other = await client.post("/v1/projects", json={"name": "Shared", "links": [company]})
    other_path = f"/v1/projects/{other.json()['id']}"
    assert (await client.get(f"{other_path}/client-messages")).json()["items"] == []
    assert [m["id"] for m in (await client.get(messages)).json()["items"]] == [newest["id"]]
    assert (await client.get(f"/v1/projects/{UUID(int=0)}/client-messages")).status_code == 404
