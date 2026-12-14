"""Google Drive consent uses the existing Calendar account and client (P3-11)."""

from __future__ import annotations

from datetime import timedelta
from importlib import import_module
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

import pytest

from tumnis.core.errors import ProblemError
from tumnis.core.settings_store import put_setting
from tumnis.core.tenancy import tenant_session
from tumnis.modules.calendar import api as calendar
from tumnis.modules.integrations import api as integrations

if TYPE_CHECKING:
    from uuid import UUID

    from tests._auth import SessionClient
    from tests.fixtures import WorkspaceHandle
    from tumnis.core.clock import FixedClock
    from tumnis.core.tenancy import WorkspaceContext

pytestmark = [
    pytest.mark.integration,
    pytest.mark.enable_socket,
    pytest.mark.wp("P3-11"),
    pytest.mark.req("FR-15.9"),
]
API = "tumnis.modules.calendar.api"
BASE = "https://board.example.org"
FILE = "https://www.googleapis.com/auth/drive.file"
EMAIL = "avery@example.com"
CLIENT = {"client_id": "web.apps.example.org", "client_secret": "synthetic-only"}


async def _account(ctx: WorkspaceContext, clock: FixedClock) -> UUID:
    await put_setting(
        ctx,
        calendar.OAUTH_SECTION,
        calendar.GoogleOAuthClient.model_validate(CLIENT),
        expected_version=None,
    )
    api = import_module(API)
    account = await calendar.connect_account(
        ctx,
        api.TokenSet(
            access_token="calendar-only",
            refresh_token="fake-refresh-a",
            expires_at=clock.now() + timedelta(hours=1),
            scope=" ".join(sorted(api.READONLY_SCOPES)),
        ),
        [api.CalendarInfo(id=EMAIL, summary="Calendar", primary=True)],
    )
    return account.connection_id


@pytest.mark.xfail(strict=True, reason="spec:P3-11")
async def test_picker_mode_requests_only_drive_file(
    knowledge_ws: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-11-02"""
    ctx = knowledge_ws.ctx
    connection_id = await _account(ctx, clock)
    async with tenant_session(ctx) as session:
        url = await import_module(API).request_scope(
            ctx, connection_id, FILE, base_url=BASE, now=clock.now(), session=session
        )
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    assert parts.scheme == "https"
    assert parts.netloc == "accounts.google.com"
    assert query["scope"] == [FILE]
    assert query["login_hint"] == [EMAIL]
    assert query["include_granted_scopes"] == ["true"]
    assert query["client_id"] == [CLIENT["client_id"]]
    assert query["redirect_uri"] == [BASE + "/v1/calendar/oauth/callback"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["access_type"] == ["offline"]
    assert query["state"][0]
    assert query["code_challenge"][0]
    assert CLIENT["client_secret"] not in url
    ordinary = await calendar.start_connect(ctx, base_url=BASE, now=clock.now())
    assert set(parse_qs(urlsplit(ordinary).query)["scope"][0].split()) == {
        "https://www.googleapis.com/auth/calendar.events.readonly",
        "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
    }
    assert FILE not in (await calendar.account_tokens(ctx, connection_id))["scope"]


@pytest.mark.xfail(strict=True, reason="spec:P3-11")
async def test_scope_request_rejects_arbitrary_google_permissions(
    knowledge_ws: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-11-30"""
    ctx = knowledge_ws.ctx
    connection_id = await _account(ctx, clock)
    async with tenant_session(ctx) as session:
        with pytest.raises(ProblemError) as refused:
            await import_module(API).request_scope(
                ctx,
                connection_id,
                FILE + " https://www.googleapis.com/auth/drive",
                base_url=BASE,
                now=clock.now(),
                session=session,
            )
    assert refused.value.status == 422


@pytest.mark.xfail(strict=True, reason="spec:P3-11")
async def test_picker_receives_browser_configuration_without_oauth_secrets(
    session_client: SessionClient, workspace: WorkspaceHandle
) -> None:
    """T-P3-11-31"""
    picker = {"picker_api_key": "synthetic-browser-key", "project_number": "111222333"}
    saved = await session_client.put(
        "/v1/settings/calendar.google", json={"values": {**CLIENT, **picker}, "version": None}
    )
    assert saved.status_code == 200
    assert CLIENT["client_secret"] not in saved.text
    assert picker["picker_api_key"] not in saved.text
    assert "picker_api_key" in saved.json()["secrets_set"]
    assert await import_module(API).picker_config(workspace.ctx) == {
        **picker,
        "client_id": CLIENT["client_id"],
    }


@pytest.mark.xfail(strict=True, reason="spec:P3-11")
async def test_calendar_only_grant_never_leaves_worker_as_drive_credentials(
    knowledge_ws: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-11-32"""
    ctx = knowledge_ws.ctx
    connection_id = await _account(ctx, clock)
    with pytest.raises(integrations.ReauthRequired):
        await import_module(API).drive_access_token(ctx, connection_id, clock=clock)
    assert await calendar.account_status(ctx, connection_id) == "connected"
