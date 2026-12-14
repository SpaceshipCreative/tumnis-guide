"""Client check-ins have a lifecycle independent of the work we promised."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tumnis.modules.tasks.tests.conftest import owner_rows

if TYPE_CHECKING:
    from tests._auth import SessionClient
    from tests._pg import DbUrls

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket]


@pytest.mark.wp("P3-18")
@pytest.mark.req("FR-2.6", "FR-14.2", "REL-2")
@pytest.mark.xfail(strict=True, reason="spec:P3-18")
async def test_project_requests_are_scoped_replayable_and_independent_of_task_and_mail(  # noqa: PLR0915
    session_client: SessionClient, db: DbUrls
) -> None:
    """T-P3-18-02"""
    client = session_client
    person, domain = "jo@example.org", "example.com"
    links = [{"kind": "person", "value": person}, {"kind": "domain", "value": domain}]
    projects = [
        (await client.post("/v1/projects", json={"name": name, "links": links})).json()
        for name in ("Print", "Other")
    ]
    base, other = [f"/v1/projects/{p['id']}" for p in projects]
    path = f"{base}/client-expectations"
    task = (
        await client.post(
            f"{base}/follow-ups",
            json={
                "contact": person,
                "title": "Send proof",
                "due_on": "2026-03-12",
            },
        )
    ).json()
    first = {
        "contact": person.upper(),
        "expected_response": "  Final artwork  ",
        "requested_on": "2026-03-04",
        "check_in_on": "2026-03-07",
        "task_id": task["id"],
        "source_url": "https://example.org/art",
    }
    headers = {"Idempotency-Key": "initial-art-request"}
    created = await client.post(path, json=first, headers=headers)
    assert created.status_code == 201, created.text
    record = created.json()
    assert (record["contact"], record["expected_response"], record["status"]) == (
        person,
        "Final artwork",
        "waiting",
    )
    assert record["task_id"] == task["id"]
    assert record["source_url"] == first["source_url"]
    assert (await client.post(path, json=first, headers=headers)).json() == record
    assert (await client.post(f"{other}/client-expectations", json=first)).status_code == 404
    assert (await client.post(path, json={**first, "contact": domain})).status_code == 404
    for bad in (
        {"source_url": "javascript:alert(1)"},
        {"source_url": "https://jo:pw@example.org"},
        {"expected_response": " "},
        {"check_in_on": "2026-03-03"},
    ):
        assert (await client.post(path, json={**first, **bad})).status_code == 422
    second = {
        "contact": domain,
        "expected_response": "Press slot",
        "requested_on": "2026-03-05",
        "check_in_on": "2026-03-06",
    }
    company = (await client.post(path, json=second)).json()
    assert company["task_id"] is None
    assert company["source_url"] is None
    page = (await client.get(path, params={"limit": 1})).json()
    assert page["items"] == [company]
    assert page["next_cursor"]
    rest = (await client.get(path, params={"cursor": page["next_cursor"]})).json()
    assert rest == {"items": [record], "next_cursor": None}
    assert (await client.get(f"{other}/client-expectations")).json()["items"] == []

    edit = f"{path}/{record['id']}"
    later = {"version": record["version"], "action": "check_later", "check_in_on": "2099-07-05"}
    wrong = f"{other}/client-expectations/{record['id']}"
    assert (await client.patch(wrong, json=later)).status_code == 404
    headers = {"Idempotency-Key": "postpone-art-request"}
    changed = (await client.patch(edit, json=later, headers=headers)).json()
    assert (changed["requested_on"], changed["check_in_on"], changed["status"]) == (
        first["requested_on"],
        later["check_in_on"],
        "waiting",
    )
    assert (await client.patch(edit, json=later, headers=headers)).json() == changed
    stale = await client.patch(edit, json={"version": record["version"], "action": "cancel"})
    assert (stale.status_code, stale.json()["code"]) == (409, "stale_version")
    assert stale.json()["current"]["version"] == changed["version"]
    version = (await client.get(base)).json()["version"]
    removed = await client.patch(base, json={"version": version, "links": []})
    assert removed.status_code == 200
    assert (await client.post(path, json=second)).status_code == 404
    assert len((await client.get(path)).json()["items"]) == 2

    received = (
        await client.patch(edit, json={"version": changed["version"], "action": "receive"})
    ).json()
    assert received["status"] == "received"
    closed = await client.patch(edit, json={"version": received["version"], "action": "cancel"})
    assert (closed.status_code, closed.json()["code"]) == (409, "expectation_closed")
    assert (await client.get(path)).json()["items"] == [company]
    cancelled = await client.patch(
        f"{path}/{company['id']}", json={"version": company["version"], "action": "cancel"}
    )
    assert cancelled.json()["status"] == "cancelled"
    assert (await client.get(path)).json()["items"] == []
    assert (await client.get(f"/v1/tasks/{task['id']}")).json()["version"] == task["version"]
    assert (await client.get("/v1/messages/unread-count")).json() == {"count": 0}
    events = owner_rows(db, "SELECT payload FROM outbox WHERE name = 'client_expectation.changed'")
    assert len(events) == 5
    assert all(
        set(event) == {"schema_version", "project_id", "expectation_id"} for (event,) in events
    )
    assert (await client.post(f"{other}/client-expectations", json=second)).status_code == 201
    current = (await client.get(other)).json()
    assert (
        await client.post(f"{other}/archive", json={"version": current["version"]})
    ).status_code == 200
    assert (await client.get(f"{other}/client-expectations")).status_code == 404
    assert (await client.post(f"{other}/client-expectations", json=second)).status_code == 404
