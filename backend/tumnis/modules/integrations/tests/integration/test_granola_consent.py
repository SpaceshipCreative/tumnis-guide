"""Before browser sign-in, require informed consent tied to this connection."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tumnis.modules.integrations.tests.integration._connections import (
    poll_authorize_url,
    rows,
)

if TYPE_CHECKING:
    from dbos import DBOS, DBOSClient

    from tests._auth import SessionClient
    from tests._pg import DbUrls
    from tests.fixtures import WorkspaceHandle
    from tumnis.modules.integrations.adapters.fake_oauth import FakeOAuthServer

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket]


@pytest.mark.wp("P3-04")
@pytest.mark.req("SAAS-2", "FR-14.4")
@pytest.mark.xfail(strict=True, reason="spec:P3-04")
async def test_oauth_start_requires_consent(  # noqa: PLR0917
    session_client: SessionClient,
    db: DbUrls,
    workspace: WorkspaceHandle,
    dbos: DBOS,
    dbos_client: DBOSClient,
    oauth_server: FakeOAuthServer,
) -> None:
    """T-P3-04-10"""
    client = session_client
    made = await client.post(
        "/v1/connections", json={"provider": "granola", "account_label": "Team"}
    )
    assert made.status_code == 201
    base = "/v1/connections/" + made.json()["id"]
    refused = await client.post(base + "/oauth/start")
    assert refused.status_code == 422
    assert refused.json()["code"] == "consent_required"
    assert not oauth_server.calls
    assert (await client.post(base + "/consent")).status_code == 200
    [ack] = rows(db, "SELECT * FROM audit_log WHERE action = 'connector.consent_acknowledged'")
    assert ack["actor_id"] == workspace.user_id
    assert ack["details"]["notice_version"] == 1
    started = await client.post(base + "/oauth/start")
    assert started.status_code == 202
    url = await poll_authorize_url(client, made.json()["id"])
    assert "code_challenge_method=S256" in url
    assert ("discover", "https://mcp.granola.ai/mcp") in oauth_server.calls
    from urllib.parse import parse_qs, urlsplit  # noqa: PLC0415

    from tumnis.modules.integrations.tests.integration._connections import wait_for  # noqa: PLC0415

    code = oauth_server.approve(url, code="approved")
    accepted = await client.get(
        "/v1/connections/oauth/callback",
        params={"state": parse_qs(urlsplit(url).query)["state"][0], "code": code},
    )
    assert accepted.status_code == 302
    assert await wait_for(dbos_client, started.json()["workflow_id"]) == "SUCCESS"
    assert (await client.get(base)).json()["status"] == "ok"
