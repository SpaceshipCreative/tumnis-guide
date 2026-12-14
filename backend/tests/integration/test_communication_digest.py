"""The dashboard's digest is a live projection across project, task and inbox data."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

import pytest

from tumnis.modules.integrations.tests.integration._integrations import (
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


@pytest.mark.wp("P3-19")
@pytest.mark.req("FR-1.1", "FR-2.6", "FR-14.1")
@pytest.mark.xfail(strict=True, reason="spec:P3-19")
async def test_digest_groups_current_work_once_without_guessing_reply_state(
    session_client: SessionClient, db: DbUrls, workspace: WorkspaceHandle
) -> None:
    """T-P3-19-02"""
    from tumnis.modules.integrations.adapters.fake import ScriptedConnector  # noqa: PLC0415
    from tumnis.modules.integrations.api import ingest_page  # noqa: PLC0415

    client = session_client
    path = "/v1/communication-digest"
    response = await client.get(path)
    assert response.status_code == 200, response.text
    assert response.json()["reply_status"] == "unavailable"
    assert response.json()["day"] == "2026-03-09"
    contact = "jo@example.org"
    links = [
        {"kind": "person", "value": contact, "name": "Jo Green"},
        {"kind": "domain", "value": "example.org"},
    ]
    base = "/v1/projects"
    project = (await client.post(base, json={"name": "Print", "links": links})).json()
    url = f"{base}/{project['id']}"
    old_mail = page(
        item("proof", "message", T0 - timedelta(days=40), subject="Proof?", **{"from": contact})
    )
    connection = new_connection(db, workspace.id)
    for _ in range(2):
        await ingest_page(workspace.ctx, connection, ScriptedConnector(), old_mail)
    assert (await client.get("/v1/messages/unread-count")).json() == {"count": 1}

    for title, due in [("Today", "09"), ("Later", "10"), ("Late", "08")]:
        body = {"contact": contact, "title": title, "due_on": f"2026-03-{due}"}
        headers = {"Idempotency-Key": f"promise-{title}"}
        for _ in range(2):
            task = await client.post(f"{url}/follow-ups", json=body, headers=headers)
            assert task.status_code == 201, task.text
    reminders = f"{url}/client-expectations"
    for title, requested, due in [
        ("Due today", "01", "09"),
        ("Recent", "04", "06"),
        ("First", "02", "08"),
        ("Future", "03", "10"),
    ]:
        reminder = await client.post(
            reminders,
            json={
                "contact": contact,
                "expected_response": title,
                "requested_on": f"2026-03-{requested}",
                "check_in_on": f"2026-03-{due}",
                "source_url": "https://example.org/proof",
            },
        )
        assert reminder.status_code == 201, reminder.text
    digest = (await client.get(path)).json()
    assert digest["reply_status"] == "unavailable"
    assert [p["title"] for p in digest["promises"]] == ["Late", "Today"]
    assert [c["expected_response"] for c in digest["check_ins"]] == ["First", "Recent", "Due today"]
    for row in digest["promises"] + digest["check_ins"]:
        assert (row["project_name"], row["contact_name"]) == ("Print", "Jo Green")
    first, second, _ = digest["check_ins"]
    assert first["source_url"] == "https://example.org/proof"
    for record, change in [
        (first, {"action": "check_later", "check_in_on": "2026-04-01"}),
        (second, {"action": "receive"}),
    ]:
        saved = await client.patch(
            f"{reminders}/{record['id']}", json={"version": record["version"], **change}
        )
        assert saved.status_code == 200, saved.text
    finished = task.json()
    for status in ("in_progress", "done"):
        changed = await client.post(
            f"/v1/tasks/{finished['id']}/status",
            json={"version": finished["version"], "to": status},
        )
        assert changed.status_code == 200, changed.text
        finished = changed.json()
    updated = (await client.get(path)).json()
    assert [p["title"] for p in updated["promises"]] == ["Today"]
    assert [c["expected_response"] for c in updated["check_ins"]] == ["Due today"]
    assert (await client.get("/v1/messages/unread-count")).json() == {"count": 1}
    version = (await client.get(url)).json()["version"]
    assert (await client.post(f"{url}/archive", json={"version": version})).status_code == 200
    archived = (await client.get(path)).json()
    assert archived["promises"] == archived["check_ins"] == []
