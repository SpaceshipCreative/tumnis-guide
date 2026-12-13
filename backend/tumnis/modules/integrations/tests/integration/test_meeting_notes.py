"""Meeting notes belong to the signed-in workspace independently of unread mail."""

from __future__ import annotations

from typing import TYPE_CHECKING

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


@pytest.mark.wp("P3-16")
@pytest.mark.req("FR-14.1", "FR-14.3", "FR-2.6")
@pytest.mark.xfail(strict=True, reason="spec:P3-16")
async def test_saved_meetings_show_actions_and_only_suggest_unambiguous_projects(
    session_client: SessionClient, db: DbUrls, workspace: WorkspaceHandle
) -> None:
    """T-P3-16-03"""
    from tumnis.modules.integrations.adapters.fake import ScriptedConnector  # noqa: PLC0415
    from tumnis.modules.integrations.api import ingest_page  # noqa: PLC0415

    client = session_client
    base = "/v1/meeting-notes"
    for name, kind, value in (
        ("Launch", "person", "jo@example.org"),
        ("Press", "domain", "example.org"),
    ):
        response = await client.post(
            "/v1/projects", json={"name": name, "links": [{"kind": kind, "value": value}]}
        )
        assert response.status_code == 201
    connection = new_connection(db, workspace.id, kind="notes", provider="granola")
    connector = ScriptedConnector()
    body = "Discussed the new proof. " * 25
    actions = ["Share final artwork by Friday"]
    source = page(
        item(
            "weekly",
            "note",
            T0,
            start=LATER.isoformat(),
            title="Weekly",
            attendees=["JO@example.org", "owner@example.net"],
            action_items=actions,
            text=body,
            url="https://example.org/notes",
        ),
        item(
            "shared",
            "note",
            T0,
            start=T0.isoformat(),
            title="Planning",
            attendees=["jo@example.org", "press@example.org"],
        ),
        item("solo", "note", T0, title="Personal notes"),
    )
    for _ in range(2):
        await ingest_page(workspace.ctx, connection, connector, source)
    first = (await client.get(base, params={"limit": 1})).json()
    [weekly] = first["items"]
    assert (weekly["project_name"], weekly["title"], weekly["provider"]) == (
        "Launch",
        "Weekly",
        "granola",
    )
    assert weekly["project_id"]
    assert weekly["action_count"] == 1
    assert "body_text" not in weekly
    detail = f"{base}/{weekly['id']}"
    note = (await client.get(detail)).json()
    assert (note["body_text"], note["action_items"], note["provider_url"]) == (
        body,
        actions,
        "https://example.org/notes",
    )
    assert note["attendees"] == ["JO@example.org", "owner@example.net"]
    rest = (await client.get(base, params={"cursor": first["next_cursor"]})).json()["items"]
    assert {n["title"]: n["project_id"] for n in rest} == {"Planning": None, "Personal notes": None}
    assert (await client.get("/v1/messages/unread-count")).json() == {"count": 0}
    await ingest_page(workspace.ctx, connection, connector, page(deleted=["weekly"]))
    assert (await client.get(detail)).status_code == 404
    assert len((await client.get(base)).json()["items"]) == 2
