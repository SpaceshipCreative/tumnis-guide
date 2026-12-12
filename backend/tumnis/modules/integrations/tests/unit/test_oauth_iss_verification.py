"""RFC 9207 OAuth `iss` verification and callback base_url hardening (#216)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from tumnis.core.clock import FixedClock
from tumnis.core.errors import ProblemError
from tumnis.core.tenancy import WorkspaceContext
from tumnis.core.types import ActorRef
from tumnis.modules.integrations import api, router
from tumnis.modules.integrations.oauth_port import OAuthServer

NOW = datetime(2026, 3, 9, 12, 0, tzinfo=UTC)


@pytest.mark.req("SEC-9")
@pytest.mark.wp("P3-02")
async def test_issue_216_complete_oauth_rejects_mismatched_iss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-216-01
    When an OAuth callback supplies an RFC 9207 `iss` that does not match the discovered
    `OAuthServer.issuer`, `complete_oauth` consumes the grant, records a state-mismatch
    audit event, refuses to call `oauth.exchange`, and returns `pending_auth`.
    """
    ws_id = uuid.uuid4()
    conn_id = uuid.uuid4()
    pending_id = uuid.uuid4()
    ctx = WorkspaceContext(ws_id, ActorRef(f"user:{uuid.uuid4()}"))
    server = OAuthServer(
        resource="https://mcp.example.com",
        issuer="https://auth.example.com",
        authorization_endpoint="https://auth.example.com/authorize",
        token_endpoint="https://auth.example.com/token",
    )
    grant = api.OAuthGrant(
        provider="fake",
        code="secret-code",
        code_verifier="verifier",
        redirect_uri="https://app.example.com/v1/connections/oauth/callback",
        iss="https://evil-issuer.example.net",
    )

    consumed: list[uuid.UUID] = []
    audited: list[datetime] = []
    exchanged: list[str] = []

    async def fake_read_grant(_ctx: WorkspaceContext, _pid: uuid.UUID) -> api.OAuthGrant:
        return grant

    async def fake_server_of(_ctx: WorkspaceContext, _cid: uuid.UUID) -> OAuthServer:
        return server

    async def fake_client_info(_self: Any) -> Any:
        return SimpleNamespace(client_id="client-1")

    async def fake_consume(_ctx: WorkspaceContext, pid: uuid.UUID) -> None:
        consumed.append(pid)

    async def fake_audit(_ctx: WorkspaceContext, *, now: datetime) -> None:
        audited.append(now)

    class SpyOAuth:
        async def exchange(self, *_args: Any, **_kwargs: Any) -> Any:
            exchanged.append("called")
            raise AssertionError("oauth.exchange must not be called on iss mismatch")

    monkeypatch.setattr(api, "read_oauth_grant", fake_read_grant)
    monkeypatch.setattr(api, "oauth_server_of", fake_server_of)
    monkeypatch.setattr(api.ConnectionTokenStorage, "get_client_info", fake_client_info)
    monkeypatch.setattr(api, "consume_oauth_grant", fake_consume)
    monkeypatch.setattr(api, "audit_state_mismatch", fake_audit)

    status = await api.complete_oauth(
        ctx,
        conn_id,
        pending_id,
        oauth=SpyOAuth(),  # type: ignore[arg-type]
        clock=FixedClock(NOW),
        actor=str(ctx.actor),
    )
    assert status == api.ConnectionStatus.pending_auth
    assert consumed == [pending_id]
    assert audited == [NOW]
    assert exchanged == []


@pytest.mark.req("SEC-9")
@pytest.mark.wp("P3-02")
async def test_issue_216_complete_oauth_rejects_missing_iss_when_server_advertises_rfc9207(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-216-05
    When the discovered authorization server advertises RFC 9207
    (`authorization_response_iss_parameter_supported=True`), `complete_oauth` rejects a
    callback that omits `iss`.
    """
    ws_id = uuid.uuid4()
    conn_id = uuid.uuid4()
    pending_id = uuid.uuid4()
    ctx = WorkspaceContext(ws_id, ActorRef(f"user:{uuid.uuid4()}"))
    server = OAuthServer(
        resource="https://mcp.example.com",
        issuer="https://auth.example.com",
        authorization_endpoint="https://auth.example.com/authorize",
        token_endpoint="https://auth.example.com/token",
        iss_parameter_supported=True,
    )
    grant = api.OAuthGrant(
        provider="fake",
        code="secret-code",
        code_verifier="verifier",
        redirect_uri="https://app.example.com/v1/connections/oauth/callback",
        iss=None,
    )
    consumed: list[uuid.UUID] = []
    audited: list[datetime] = []

    async def fake_read_grant(_ctx: WorkspaceContext, _pid: uuid.UUID) -> api.OAuthGrant:
        return grant

    async def fake_server_of(_ctx: WorkspaceContext, _cid: uuid.UUID) -> OAuthServer:
        return server

    async def fake_client_info(_self: Any) -> Any:
        return SimpleNamespace(client_id="client-1")

    async def fake_consume(_ctx: WorkspaceContext, pid: uuid.UUID) -> None:
        consumed.append(pid)

    async def fake_audit(_ctx: WorkspaceContext, *, now: datetime) -> None:
        audited.append(now)

    class SpyOAuth:
        async def exchange(self, *_args: Any, **_kwargs: Any) -> Any:
            raise AssertionError("oauth.exchange must not be called when iss is missing")

    monkeypatch.setattr(api, "read_oauth_grant", fake_read_grant)
    monkeypatch.setattr(api, "oauth_server_of", fake_server_of)
    monkeypatch.setattr(api.ConnectionTokenStorage, "get_client_info", fake_client_info)
    monkeypatch.setattr(api, "consume_oauth_grant", fake_consume)
    monkeypatch.setattr(api, "audit_state_mismatch", fake_audit)

    status = await api.complete_oauth(
        ctx,
        conn_id,
        pending_id,
        oauth=SpyOAuth(),  # type: ignore[arg-type]
        clock=FixedClock(NOW),
        actor=str(ctx.actor),
    )
    assert status == api.ConnectionStatus.pending_auth
    assert consumed == [pending_id]
    assert audited == [NOW]


@pytest.mark.req("SEC-9")
@pytest.mark.wp("P3-02")
def test_issue_216_integrations_base_url_refuses_host_fallback_in_prod() -> None:
    """T-ISSUE-216-02
    `integrations.router._base_url` uses configured `PUBLIC_BASE_URL` and refuses to fall
    back to `request.base_url` in `prod`, `preview`, or `hosted` deployments.
    """
    for env, mode in (("prod", "self_hosted"), ("preview", "self_hosted"), ("dev", "hosted")):
        req = SimpleNamespace(
            base_url="https://attacker.example/",
            app=SimpleNamespace(
                state=SimpleNamespace(
                    settings=SimpleNamespace(
                        public_base_url=None, deployment_env=env, deployment_mode=mode
                    )
                )
            ),
        )
        with pytest.raises(ProblemError) as exc_info:
            router._base_url(req)  # type: ignore[arg-type]
        assert exc_info.value.code == "public_base_url_not_configured"
