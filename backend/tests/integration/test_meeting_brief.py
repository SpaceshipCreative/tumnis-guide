"""Read meeting preparation from live sources without authorising by calendar title."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING
from uuid import UUID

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


@pytest.mark.wp("P3-20")
@pytest.mark.req("FR-1.3", "FR-2.3", "FR-2.6", "FR-14.2")
@pytest.mark.xfail(strict=True, reason="spec:P3-20")
async def test_meeting_brief_rechecks_occurrence_project_and_each_source(  # noqa: PLR0915
    session_client: SessionClient, db: DbUrls, workspace: WorkspaceHandle
) -> None:
    """T-P3-20-02"""
    from tumnis.core.tenancy import WorkspaceContext, tenant_session  # noqa: PLC0415
    from tumnis.core.types import ActorRef  # noqa: PLC0415
    from tumnis.modules.calendar import api as calendar  # noqa: PLC0415
    from tumnis.modules.integrations import api as integrations  # noqa: PLC0415
    from tumnis.modules.integrations.adapters.fake import ScriptedConnector  # noqa: PLC0415
    from tumnis.modules.knowledge import api as knowledge  # noqa: PLC0415
    from tumnis.modules.tasks import api as tasks  # noqa: PLC0415

    client = session_client
    ctx = WorkspaceContext(workspace.id, ActorRef(f"user:{workspace.user_id}"))
    cal = new_connection(db, workspace.id, kind="calendar")
    mail = new_connection(db, workspace.id)
    jo, pat = "jo@example.org", "pat@example.net"
    a, b, c = [
        (
            await client.post(
                "/v1/projects", json={"name": name, "links": [{"kind": "person", "value": addr}]}
            )
        ).json()["id"]
        for name, addr in [("Press", jo), ("Design", pat), ("Other", "abc@example.com")]
    ]
    event = calendar.EventRecord(
        external_id="series:1",
        title="Press",
        attendees=[jo],
        start_at=T0,
        end_at=T0 + timedelta(hours=1),
        fetched_at=T0,
    )
    second = event.model_copy(
        update={
            "external_id": "series:2",
            "start_at": T0 + timedelta(days=1),
            "end_at": T0 + timedelta(days=1, hours=1),
            "attendees": [jo, pat],
        }
    )
    await calendar.upsert_events(ctx, cal, [event, second])
    first, other = await calendar.events_between(ctx, T0, T0 + timedelta(days=2))
    url = f"/v1/plan/meetings/{first.id}/brief"
    conflict = f"/v1/plan/meetings/{other.id}/brief"
    async with tenant_session(ctx) as s:
        await knowledge.put_text_document(
            s, UUID(a), title="Brief", body_md="Launch only on paper", role="brief"
        )
        await knowledge.put_text_document(
            s, UUID(b), title="Brief", body_md="Private design", role="brief"
        )
    initial = await client.get(url)
    assert initial.status_code == 200, initial.text
    body = initial.json()
    assert body["attendees"] == [jo]
    assert body["material"]["project_id"] == a
    assert body["material"]["brief"]["body_md"] == "Launch only on paper"
    assert body["material"]["threads"] == []
    assert (await client.get(url, params={"project_id": b})).status_code == 404
    choices = await client.get(conflict)
    assert choices.json()["material"] is None
    assert {p["id"] for p in choices.json()["choices"]} == {a, b}
    assert "Launch only" not in choices.text
    assert "Private design" not in choices.text
    assert (await client.get(conflict, params={"project_id": c})).status_code == 404
    selected = await client.get(conflict, params={"project_id": b})
    assert selected.json()["material"]["project_id"] == b
    assert "Launch only" not in selected.text
    assert (await client.get(conflict)).json()["material"] is None

    task = (
        await client.post(
            f"/v1/projects/{a}/follow-ups",
            json={"contact": jo, "title": "Send proof", "due_on": "2099-05-05"},
        )
    ).json()
    reminder = (
        await client.post(
            f"/v1/projects/{a}/client-expectations",
            json={
                "contact": jo,
                "expected_response": "Artwork",
                "requested_on": "2026-03-08",
                "check_in_on": "2099-05-04",
            },
        )
    ).json()
    async with tenant_session(ctx) as s:
        target = tasks.TargetRef(type="task", id=UUID(task["id"]))
        await tasks.add_review_item(
            "question",
            target=target,
            project_id=None,
            payload={"question_id": a, "run_id": b, "prompt": "Which size?"},
            session=s,
        )
        approval = await tasks.add_review_item(
            "approval",
            target=target,
            project_id=None,
            payload={
                "approval_id": c,
                "run_id": b,
                "action_class": "print",
                "description": "Print 12 copies",
                "rule": "gated_by_policy",
            },
            session=s,
        )
        await tasks.decide_review_item(
            approval,
            action="approve",
            payload={"reason": "Confirmed"},
            version=1,
            snooze_until=None,
            actor=ctx.actor,
            session=s,
        )
    connector = ScriptedConnector()
    await integrations.ingest_page(
        ctx,
        mail,
        connector,
        page(
            item("one", "message", T0, subject="Proof?", text="Send before five", **{"from": jo}),
            item("two", "message", T0, subject="Private design", **{"from": pat}),
        ),
    )
    linked = await client.get(url)
    material = linked.json()["material"]
    assert "Private design" not in linked.text
    assert [t["subject"] for t in material["threads"]] == ["Proof?"]
    assert [p["id"] for p in material["promises"]] == [task["id"]]
    assert [r["id"] for r in material["requests"]] == [reminder["id"]]
    assert [q["text"] for q in material["questions"]] == ["Which size?"]
    assert [d["text"] for d in material["decisions"]] == ["Print 12 copies"]
    assert (await client.get("/v1/messages/unread-count")).json()["count"] == 2
    await integrations.ingest_page(ctx, mail, connector, page(deleted=["one"]))
    await client.patch(
        f"/v1/projects/{a}/client-expectations/{reminder['id']}",
        json={"action": "receive", "version": reminder["version"]},
    )
    moved = event.model_copy(
        update={
            "start_at": T0 + timedelta(hours=3),
            "end_at": T0 + timedelta(hours=4),
            "fetched_at": T0 + timedelta(hours=1),
        }
    )
    await calendar.upsert_events(ctx, cal, [moved])
    refreshed = (await client.get(url)).json()
    assert refreshed["start"] == "2026-03-09T15:00:00Z"
    assert refreshed["material"]["threads"] == refreshed["material"]["requests"] == []
    await integrations.link_context(
        ctx,
        owner_type="project",
        owner_id=UUID(b),
        target_type="event",
        target_id=first.id,
        added_by=ctx.actor,
    )
    assert (await client.get(url)).json()["material"]["project_id"] == b
    assert (await client.get(url, params={"project_id": a})).status_code == 404
    await calendar.ingest_events_page(
        ctx, cal, calendar.GoogleCalendar(), page(deleted=["series:1"])
    )
    assert (await client.get(url)).status_code == 404
    assert (await client.get(conflict)).json()["material"] is None
