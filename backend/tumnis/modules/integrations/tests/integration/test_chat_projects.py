"""Discord links identify channels, never a display name or email address."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

import pytest

from tests.fixtures import make_envelope
from tumnis.core.tenancy import tenant_session
from tumnis.modules.integrations import api
from tumnis.modules.integrations.adapters.fake import ScriptedConnector
from tumnis.modules.integrations.tests.integration._integrations import (
    T0,
    item,
    new_connection,
    page,
)
from tumnis.modules.projects import api as projects

if TYPE_CHECKING:
    from dbos import DBOS

    from tests._auth import SessionClient
    from tests._pg import DbUrls
    from tests.fixtures import MasterKeyFile, PepperFile, WorkspaceHandle
    from tumnis.core.clock import FixedClock
    from tumnis.core.events import EventEnvelope
    from tumnis.modules.integrations.tests.integration._triage import Inbox

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket, pytest.mark.wp("P3-05")]

CHANNEL = "111111111111111111"
LABEL = f"discord:{CHANNEL}"
LINK = {"kind": "chat_channel", "value": CHANNEL, "name": "Studio"}


async def _ingest(db: DbUrls, workspace: WorkspaceHandle, *, extras: bool = False) -> EventEnvelope:
    conn = new_connection(db, workspace.id, provider="discord", kind="chat")
    sender = {"from": "jo (333333333333333333)"}
    messages = [
        item(
            "request",
            "message",
            T0,
            labels=[LABEL],
            subject="Studio",
            text="Send a proof?",
            **sender,
        )
    ]
    if extras:
        messages.extend(
            [
                item("similar", "message", T0, labels=[LABEL + "1"], subject="Studio", **sender),
                item(
                    "wrong",
                    "message",
                    T0,
                    labels=["discord:555555555555555555"],
                    **{"from": "jo@example.org"},
                ),
                item("sent", "message", T0, labels=[LABEL, "sent"], **sender),
            ]
        )
        await api.ingest_page(
            workspace.ctx,
            new_connection(db, workspace.id),
            ScriptedConnector(),
            page(item("pretend", "message", T0, labels=[LABEL], **{"from": "a@unrelated.example"})),
        )
    ingested = await api.ingest_page(
        workspace.ctx, conn, ScriptedConnector(kind="chat", provider="discord"), page(*messages)
    )
    return make_envelope(
        "items.ingested",
        {"connection_id": str(conn), "item_ids": [str(i) for i in ingested.changed_ids]},
        workspace,
    )


@pytest.mark.req("FR-2.7", "Integrations: Chat")
@pytest.mark.xfail(strict=True, reason="spec:P3-05")
async def test_project_link_only_accepts_channel_ids(session_client: SessionClient) -> None:
    """T-P3-05-26"""
    client = session_client
    project = (await client.post("/v1/projects", json={"name": "Print"})).json()
    url = f"/v1/projects/{project['id']}"
    body = {"version": project["version"]}
    for bad in ("studio", "123", CHANNEL + "000", "\uff15" * 18):
        response = await client.patch(url, json={**body, "links": [{**LINK, "value": bad}]})
        assert response.status_code == 422
    response = await client.patch(url, json={**body, "links": [LINK]})
    assert response.status_code == 200, response.text
    assert (await client.get(url)).json()["links"] == [LINK]


@pytest.mark.req("FR-2.6", "FR-14.2", "Integrations: Chat")
@pytest.mark.xfail(strict=True, reason="spec:P3-05")
async def test_only_linked_discord_channels_are_in_messages_and_shared_once(
    session_client: SessionClient, db: DbUrls, workspace: WorkspaceHandle
) -> None:
    """T-P3-05-27"""
    client = session_client
    await _ingest(db, workspace, extras=True)
    base, count = "/v1/messages", "/v1/messages/unread-count"
    assert (await client.get(count)).json() == {"count": 0}
    created = await client.post(
        "/v1/projects",
        json={"name": "Print", "links": [LINK, {"kind": "domain", "value": "example.org"}]},
    )
    assert created.status_code == 201, created.text
    project = created.json()
    feed = f"/v1/projects/{project['id']}/client-messages"
    assert (await client.get(count)).json() == {"count": 1}
    [message] = (await client.get(base)).json()["items"]
    assert (message["contact"], message["project_id"], message["preview"]) == (
        LABEL,
        project["id"],
        "Send a proof?",
    )
    [matched] = (await client.get(feed)).json()["items"]
    assert matched["id"] == message["id"]
    url = f"{base}/{message['id']}"
    assert (await client.get(url)).json() == {"body_text": "Send a proof?"}
    other = (await client.post("/v1/projects", json={"name": "Shared", "links": [LINK]})).json()
    assert (await client.get(count)).json() == {"count": 1}
    [ambiguous] = (await client.get(base)).json()["items"]
    assert ambiguous["project_id"] is None
    assert not (await client.get(feed)).json()["items"]
    assert not (await client.get(f"/v1/projects/{other['id']}/client-messages")).json()["items"]
    assert (await client.post(f"{url}/read", json={"is_read": True})).status_code == 200
    assert (await client.get(count)).json() == {"count": 0}
    for row in (project, other):
        removed = await client.patch(
            f"/v1/projects/{row['id']}", json={"links": [], "version": row["version"]}
        )
        assert removed.status_code == 200
    assert (await client.get(url)).status_code == 404


@pytest.mark.req("FR-11.4", "FR-14.8", "Integrations: Chat")
@pytest.mark.xfail(strict=True, reason="spec:P3-05")
async def test_linked_private_channel_routes_to_its_project_locally(
    inbox: Inbox, dbos: DBOS
) -> None:
    """T-P3-05-28"""
    private = await inbox.project(private=True)
    async with tenant_session(inbox.ctx) as s:
        project = await projects.get_project(s, private, now=inbox.clock.now())
        await projects.update_project(
            s,
            inbox.ctx.actor,
            private,
            projects.ProjectPatch.model_validate({"version": project.version, "links": [LINK]}),
            project.version,
            now=inbox.clock.now(),
        )
    await inbox.project()
    assert await inbox.run(await _ingest(inbox.db, inbox.workspace)) == "proposal_run"
    assert inbox.jev.calls == []
    assert [call.point for call in inbox.local.calls] == ["project_match", "actionability"]
    assert [UUID(p["project_id"]) for p in inbox.proposals()] == [private]


@pytest.mark.req("FR-2.7", "Integrations: Chat")
@pytest.mark.xfail(strict=True, reason="spec:P3-05")
async def test_acceptance_acme_site_links_the_recorded_studio_channel(
    db: DbUrls, clock: FixedClock, master_key_file: MasterKeyFile, pepper_file: PepperFile
) -> None:
    """T-P3-05-31"""
    from tests.fixtures import _load_set  # noqa: PLC0415
    from tumnis.core.tenancy import WorkspaceContext  # noqa: PLC0415
    from tumnis.core.types import SYSTEM_ACTOR  # noqa: PLC0415
    from tumnis.seed import SEED_PATHS, SeedSet  # noqa: PLC0415

    del master_key_file, pepper_file
    world = await _load_set(SEED_PATHS[SeedSet.acceptance], db, clock)
    async with tenant_session(WorkspaceContext(world.ids["ws_main"], SYSTEM_ACTOR)) as s:
        links = await projects.project_links(s, world.ids["p_acme_site"])
        assert [link.value for link in links if str(link.kind) == "chat_channel"] == [CHANNEL]
