"""Workspace messages and the sidebar badge use the same incoming records as project Inbox."""

from __future__ import annotations

from typing import TYPE_CHECKING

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


@pytest.mark.wp("P3-16")
@pytest.mark.req("FR-2.6", "FR-14.1", "FR-14.3")
@pytest.mark.xfail(strict=True, reason="spec:P3-16")
async def test_messages_badge_counts_client_mail_once_and_read_state_survives_sync(
    session_client: SessionClient, db: DbUrls, workspace: WorkspaceHandle
) -> None:
    """T-P3-16-01"""
    from tumnis.modules.integrations.adapters.fake import ScriptedConnector  # noqa: PLC0415
    from tumnis.modules.integrations.api import ingest_page  # noqa: PLC0415

    client = session_client
    base = "/v1/messages"
    badge = f"{base}/unread-count"
    person = {"kind": "person", "value": "jo@example.org"}
    company = {"kind": "domain", "value": "example.org"}
    project = (
        await client.post("/v1/projects", json={"name": "Launch", "links": [person, company]})
    ).json()
    await client.post("/v1/projects", json={"name": "Shared", "links": [company]})
    connection = new_connection(db, workspace.id)
    connector = ScriptedConnector()
    source = page(
        item(
            "direct",
            "message",
            LATER,
            subject="Launch",
            text="One " * 120,
            **{"from": "JO@example.org"},
        ),
        item("shared", "message", T0, subject="Question", **{"from": "team@example.org"}),
        item("outgoing", "message", T0, labels=["Sent"], **{"from": "team@example.org"}),
        item("other", "message", T0, **{"from": "team@unrelated.example"}),
    )
    await ingest_page(workspace.ctx, connection, connector, source)
    assert (await client.get(badge)).json() == {"count": 2}
    first = (await client.get(base, params={"limit": 1})).json()
    [direct] = first["items"]
    assert (direct["project_id"], direct["project_name"], direct["is_read"]) == (
        project["id"],
        "Launch",
        False,
    )
    assert first["next_cursor"]
    [shared] = (await client.get(base, params={"cursor": first["next_cursor"]})).json()["items"]
    assert (shared["subject"], shared["project_id"]) == ("Question", None)
    url = f"{base}/{direct['id']}"
    assert (await client.get(url)).json()["body_text"] == "One " * 120
    assert (await client.get(badge)).json() == {"count": 2}
    headers = {"Idempotency-Key": "read-direct-message"}
    for _ in range(2):
        result = await client.post(f"{url}/read", json={"is_read": True}, headers=headers)
        assert result.status_code == 200
    await ingest_page(workspace.ctx, connection, connector, source)
    assert (await client.get(badge)).json() == {"count": 1}
    assert (await client.get(base, params={"unread_only": True})).json()["items"] == [shared]
    feed = f"/v1/projects/{project['id']}/client-messages"
    [same] = (await client.get(feed)).json()["items"]
    assert same["is_read"] is True
    assert (await client.post(f"{url}/read", json={"is_read": False})).status_code == 200
    assert (await client.get(badge)).json() == {"count": 2}
    unrelated = next(
        m["id"] for m in rows(db, "messages", connection) if m["external_id"] == "other"
    )
    assert (await client.get(f"{base}/{unrelated}")).status_code == 404
    assert (
        await client.post(f"{base}/{unrelated}/read", json={"is_read": True})
    ).status_code == 404
    await ingest_page(workspace.ctx, connection, connector, page(deleted=["direct", "shared"]))
    assert (await client.get(badge)).json() == {"count": 0}
    assert (await client.get(url)).status_code == 404
