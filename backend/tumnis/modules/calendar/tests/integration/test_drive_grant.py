"""Grant upgrades must preserve the original account and its Calendar selection."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from importlib import import_module
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit

import pytest

from tumnis.core.tenancy import WorkspaceContext, tenant_session
from tumnis.core.types import ActorRef
from tumnis.modules.calendar import api
from tumnis.modules.calendar.adapters.port import CalendarInfo, TokenSet
from tumnis.modules.calendar.rules import READONLY_SCOPES
from tumnis.modules.calendar.tests.integration._calendar import (
    ACCOUNTS,
    all_rows,
    connect,
    refresh_token,
    wait_for_workflows,
)
from tumnis.modules.integrations import api as integrations

if TYPE_CHECKING:
    from uuid import UUID

    from dbos import DBOSClient

    from tests._auth import SessionClient
    from tests._pg import DbUrls
    from tests.fixtures import WorkspaceHandle
    from tumnis.core.clock import FixedClock
    from tumnis.modules.calendar.adapters.fake import FakeGoogleCalendar

pytestmark = [
    pytest.mark.integration,
    pytest.mark.enable_socket,
    pytest.mark.wp("P3-11"),
    pytest.mark.req("FR-15.9", "Data flow rule 5"),
]
API = "tumnis.modules.calendar.api"
FILE = "https://www.googleapis.com/auth/drive.file"
FOLDER = "https://www.googleapis.com/auth/drive.readonly"
COMBINED = " ".join(sorted(READONLY_SCOPES | {FILE}))


async def _consent(ctx: WorkspaceContext, cid: UUID, clock: FixedClock, scope: str) -> str:
    async with tenant_session(ctx) as session:
        url: str = await import_module(API).request_scope(
            ctx, cid, scope, base_url="https://board.example.org", now=clock.now(), session=session
        )
    return parse_qs(urlsplit(url).query)["state"][0]


async def _callback(
    client: SessionClient, dbos: DBOSClient, state: str, google: Any, tokens: TokenSet
) -> None:
    google.script_exchange(tokens)
    response = await client.get(
        "/v1/calendar/oauth/callback", params={"state": state, "code": "code-a"}
    )
    assert response.status_code == 302
    (workflow,) = await wait_for_workflows(dbos, api.EXCHANGE_WORKFLOW)
    assert workflow.status == "SUCCESS"


async def test_drive_consent_preserves_calendar_selection_and_refresh_token(  # noqa: PLR0917
    session_client: SessionClient,
    dbos_client: DBOSClient,
    google: FakeGoogleCalendar,
    oauth_client: None,
    workspace: WorkspaceHandle,
    clock: FixedClock,
) -> None:
    """T-P3-11-33"""
    ctx = workspace.ctx
    extra = CalendarInfo(id="shared@example.org", summary="Shared")
    cid = await connect(ctx, "a", also_listed=[extra])
    (account,) = await api.list_accounts(ctx)
    await api.select_calendars(ctx, account.id, [extra.id], expected_version=account.version)
    state = await _consent(ctx, cid, clock, FILE)
    # The exchange verifies the primary calendar. Its list may have changed since selection.
    tokens = TokenSet(
        access_token="fake-access-a", scope=COMBINED, expires_at=clock.now() + timedelta(hours=1)
    )
    await _callback(session_client, dbos_client, state, google, tokens)
    (updated,) = await api.list_accounts(ctx)
    assert updated.connection_id == cid
    assert updated.selected_calendar_ids == [extra.id]
    stored = await api.account_tokens(ctx, cid)
    assert stored["refresh_token"] == refresh_token("a")
    assert stored["scope"] == COMBINED


@pytest.mark.parametrize(
    ("account", "requested", "returned"),
    [("b", FILE, COMBINED), ("a", FOLDER, COMBINED), ("a", FILE, FILE)],
)
async def test_wrong_account_or_partial_grant_leaves_existing_credentials_intact(  # noqa: PLR0917
    session_client: SessionClient,
    dbos_client: DBOSClient,
    google: FakeGoogleCalendar,
    oauth_client: None,
    workspace: WorkspaceHandle,
    clock: FixedClock,
    account: str,
    requested: str,
    returned: str,
) -> None:
    """T-P3-11-34"""
    ctx = workspace.ctx
    cid = await connect(ctx, "a")
    before = await api.account_tokens(ctx, cid)
    state = await _consent(ctx, cid, clock, requested)
    tokens = TokenSet(
        access_token=f"fake-access-{account}",
        refresh_token="different",
        scope=returned,
        expires_at=clock.now() + timedelta(hours=1),
    )
    await _callback(session_client, dbos_client, state, google, tokens)
    assert await api.account_tokens(ctx, cid) == before
    assert [a.google_email for a in await api.list_accounts(ctx)] == [ACCOUNTS["a"]]


async def _expiring(ctx: WorkspaceContext, clock: FixedClock) -> UUID:
    cid = await connect(ctx, "a")
    await api.store_tokens(
        ctx, cid, TokenSet(access_token="old", expires_at=clock.now(), scope=COMBINED)
    )
    return cid


async def test_overlapping_drive_refreshes_keep_scope_and_rotate_once(
    google: FakeGoogleCalendar, oauth_client: None, workspace: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-11-35"""
    ctx = workspace.ctx
    cid = await _expiring(ctx, clock)
    fake: Any = google
    fake.script_refresh(
        TokenSet(
            access_token="fresh",
            refresh_token="rotated",
            expires_at=clock.now() + timedelta(hours=1),
        )
    )
    access = import_module(API).drive_access_token
    results = await asyncio.gather(
        access(ctx, cid, clock=clock, google=google), access(ctx, cid, clock=clock, google=google)
    )
    assert list(results) == ["fresh", "fresh"]
    assert google.refreshed == [refresh_token("a")]
    stored = await api.account_tokens(ctx, cid)
    assert stored["refresh_token"] == "rotated"
    assert stored["scope"] == COMBINED


async def test_revoked_google_refresh_marks_account_needing_new_consent(
    google: FakeGoogleCalendar, oauth_client: None, workspace: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-11-36"""
    ctx = workspace.ctx
    cid = await _expiring(ctx, clock)
    google.revoke(refresh_token("a"))
    with pytest.raises(integrations.ReauthRequired):
        await import_module(API).drive_access_token(ctx, cid, clock=clock, google=google)
    assert await api.account_status(ctx, cid) == "needs_reauth"


async def test_drive_consent_state_cannot_be_consumed_by_an_mcp_callback(
    oauth_client: None, workspace: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-11-37"""
    ctx = workspace.ctx
    cid = await connect(ctx, "a")
    state = await _consent(ctx, cid, clock, FILE)
    accepted = await integrations.accept_connection_callback(
        ctx, state=state, code="unrelated", iss=None, now=clock.now()
    )
    assert accepted.outcome == "mismatch"
    declined = await api.accept_callback(ctx, state=state, code=None, now=clock.now())
    assert declined.outcome == "declined"


async def test_drive_calls_using_a_calendar_grant_have_their_own_provider_limit(
    oauth_client: None, workspace: WorkspaceHandle, clock: FixedClock
) -> None:
    """T-P3-11-38"""
    ctx = workspace.ctx
    cid = await integrations.upsert_connection(
        ctx, kind="calendar", provider="google_calendar", account=f"{workspace.id}@example.org"
    )
    waits = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        clock.advance(seconds=seconds)

    limit = integrations.PROVIDER_LIMITS["google_drive"]
    for _ in range(limit.requests):
        await integrations.wait_for_slot(ctx, cid, clock, sleep, provider="google_drive")
    await integrations.wait_for_slot(ctx, cid, clock, sleep)
    assert waits == []
    await integrations.wait_for_slot(ctx, cid, clock, sleep, provider="google_drive")
    assert waits == [limit.period_s]


@pytest.mark.req("SEC-3")
async def test_drive_grant_records_the_granting_user_without_credentials(  # noqa: PLR0917
    session_client: SessionClient,
    dbos_client: DBOSClient,
    google: FakeGoogleCalendar,
    oauth_client: None,
    workspace: WorkspaceHandle,
    clock: FixedClock,
    db: DbUrls,
) -> None:
    """T-P3-11-39"""
    ctx = WorkspaceContext(workspace.id, ActorRef(f"user:{workspace.user_id}"))
    cid = await connect(ctx, "a")
    state = await _consent(ctx, cid, clock, FOLDER)
    tokens = TokenSet(
        access_token="fake-access-a",
        scope=f"{COMBINED} {FOLDER}",
        expires_at=clock.now() + timedelta(hours=1),
    )
    await _callback(session_client, dbos_client, state, google, tokens)
    (row,) = all_rows(
        db, "SELECT * FROM audit_log WHERE action='connector.connected' AND target_id=%s", cid
    )
    assert row["actor_type"] == "user"
    assert row["actor_id"] == workspace.user_id
    assert row["details"] == {"kind": "knowledge", "provider": "google_drive", "scope": FOLDER}
