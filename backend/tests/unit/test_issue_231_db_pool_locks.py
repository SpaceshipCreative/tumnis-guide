"""Regression and performance tests for #231: release DB connections/locks across slow I/O,
Argon2id, and file streaming; eliminate nested tenant_session; cache session lookups."""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from tumnis.core import agent_surface, cache
from tumnis.core.clock import FixedClock
from tumnis.core.net import NetPolicy
from tumnis.core.principal import Principal
from tumnis.core.tenancy import WorkspaceContext
from tumnis.core.types import ActorRef
from tumnis.modules.auth import api as auth_api
from tumnis.modules.auth import sessions, throttle
from tumnis.modules.integrations import api as integrations_api
from tumnis.modules.knowledge import api as knowledge_api


@pytest.mark.req("PERF-1", "REL-2")
@pytest.mark.wp("P1-15")
async def test_issue_231_stream_file_releases_db_session_before_reading_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-231-01
    `knowledge.api.stream_file` must close `tenant_session` before streaming bytes from
    `backend.read` so slow downloads never hold a Postgres connection open.
    """
    events: list[str] = []
    session_open = False

    @contextlib.asynccontextmanager
    async def fake_tenant_session(_ctx: WorkspaceContext) -> AsyncIterator[object]:
        nonlocal session_open
        session_open = True
        events.append("session_enter")
        try:
            yield object()
        finally:
            session_open = False
            events.append("session_exit")

    async def fake_prepare(_s: Any, _loc_id: uuid.UUID) -> Any:
        assert session_open is True
        return object()

    class FakeBackend:
        async def read(self, _path: str) -> AsyncIterator[bytes]:
            assert session_open is False
            events.append("read_chunk_1")
            yield b"hello "
            assert session_open is False
            events.append("read_chunk_2")
            yield b"world"

    @contextlib.asynccontextmanager
    async def fake_open_prepared(_prep: Any, **_kw: Any) -> AsyncIterator[FakeBackend]:
        yield FakeBackend()

    monkeypatch.setattr(knowledge_api, "tenant_session", fake_tenant_session)
    monkeypatch.setattr(knowledge_api, "_prepare_backend", fake_prepare)
    monkeypatch.setattr(knowledge_api, "_open_prepared", fake_open_prepared)

    ctx = WorkspaceContext(uuid.uuid4(), ActorRef(f"user:{uuid.uuid4()}"))
    info = knowledge_api.DownloadInfo(
        name="file.bin",
        project_id=uuid.uuid4(),
        location_id=uuid.uuid4(),
        path="p/file.bin",
        size=11,
        pdf=False,
    )
    chunks = [
        chunk async for chunk in knowledge_api.stream_file(ctx, info, net=NetPolicy("self_hosted"))
    ]
    assert b"".join(chunks) == b"hello world"
    assert events == ["session_enter", "session_exit", "read_chunk_1", "read_chunk_2"]


@pytest.mark.req("PERF-1", "SEC-1")
@pytest.mark.wp("P0-13")
async def test_issue_231_throttle_attempt_releases_db_session_during_password_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-231-02
    `auth.throttle.Attempt` closes its DB session after checking lockouts and before the
    body runs (so Argon2id holds no DB connection or row lock), then reopens a short
    transaction in `__aexit__` to record the outcome.
    """
    active_sessions = 0
    puts: list[dict[str, Any]] = []

    class FakeResult:
        def all(self) -> list[Any]:
            return []

    class FakeSession:
        async def __aenter__(self) -> FakeSession:
            nonlocal active_sessions
            active_sessions += 1
            return self

        async def __aexit__(self, *_a: Any) -> None:
            nonlocal active_sessions
            active_sessions -= 1

        def begin(self) -> Any:
            return contextlib.asynccontextmanager(_empty_cm)()

        async def execute(self, stmt: Any, params: dict[str, Any]) -> FakeResult:
            if "auth_throttle_put" in str(stmt):
                puts.append(params)
            return FakeResult()

    async def _empty_cm() -> AsyncIterator[None]:
        yield None

    monkeypatch.setattr(throttle.db, "app_sessionmaker", lambda: FakeSession)

    now = datetime(2026, 3, 9, 12, 0, tzinfo=UTC)
    key = throttle.email_key("user@example.test")
    async with throttle.Attempt([key], now) as attempt:
        assert active_sessions == 0  # DB connection already released before Argon2id!
        attempt.failed()
    assert active_sessions == 0
    assert len(puts) == 1
    assert puts[0]["failures"] == 1


@pytest.mark.req("PERF-1", "REL-2")
@pytest.mark.wp("P3-01")
async def test_issue_231_oauth_access_token_releases_db_session_during_refresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-231-03
    `integrations.api.access_token` releases `tenant_session` before invoking external
    `oauth.refresh(...)` and opens a separate short transaction to persist rotated tokens.
    """
    session_open = False
    stored_tokens: list[dict[str, Any]] = []
    now = datetime(2026, 3, 9, 12, 0, tzinfo=UTC)

    @contextlib.asynccontextmanager
    async def fake_tenant_session(_ctx: WorkspaceContext) -> AsyncIterator[object]:
        nonlocal session_open
        session_open = True
        try:
            yield object()
        finally:
            session_open = False

    class FakeRow:
        provider = "google"

    async def fake_row(_s: Any, _cid: uuid.UUID, *, lock: bool = False) -> FakeRow:
        return FakeRow()

    async def fake_blob(_s: Any, _ctx: WorkspaceContext, _cid: uuid.UUID) -> dict[str, Any]:
        return {
            "tokens": {
                "access_token": "old-tok",
                "refresh_token": "rt-1",
                "expires_at": (now + timedelta(seconds=10)).isoformat(),
            },
            "server": {
                "resource": "https://api.example",
                "issuer": "https://accounts.example",
                "authorization_endpoint": "https://accounts.example/auth",
                "token_endpoint": "https://accounts.example/token",
            },
            "client_info": {
                "client_id": "cid",
                "redirect_uris": ["https://tumnis.example/cb"],
            },
        }

    async def fake_put_creds(
        _ctx: WorkspaceContext, _cid: uuid.UUID, blob: dict[str, Any], *, session: Any = None
    ) -> None:
        assert session is not None
        assert session_open is True
        stored_tokens.append(blob["tokens"])

    class FakeOAuth:
        async def refresh(self, _srv: Any, _cli: Any, *, refresh_token: str) -> Any:
            assert session_open is False  # Zero DB connections held during HTTPS refresh!
            assert refresh_token == "rt-1"
            from mcp.shared.auth import OAuthToken  # noqa: PLC0415

            return OAuthToken(access_token="new-tok", token_type="Bearer", expires_in=3600)

    monkeypatch.setattr(integrations_api, "tenant_session", fake_tenant_session)
    monkeypatch.setattr(integrations_api, "_row", fake_row)
    monkeypatch.setattr(integrations_api, "_blob", fake_blob)
    monkeypatch.setattr(integrations_api, "put_credentials", fake_put_creds)

    ctx = WorkspaceContext(uuid.uuid4(), ActorRef(f"user:{uuid.uuid4()}"))
    tok = await integrations_api.access_token(
        ctx,
        uuid.uuid4(),
        oauth=FakeOAuth(),
        clock=FixedClock(now),  # type: ignore[arg-type]
    )
    assert tok == "new-tok"
    assert stored_tokens
    assert stored_tokens[0]["access_token"] == "new-tok"


@pytest.mark.req("PERF-1", "REL-2")
@pytest.mark.wp("P2-01")
async def test_issue_231_resolve_caller_reuses_passed_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-231-04
    `agent_surface.resolve_caller` forwards the caller's existing `session` to resolvers
    that accept it so REST twins never open a nested `tenant_session`.
    """
    seen_sessions: list[Any] = []

    async def resolver(_principal: Principal, *, session: Any = None) -> agent_surface.CallerFacts:
        seen_sessions.append(session)
        return agent_surface.CallerFacts(is_master=True)

    monkeypatch.setattr(agent_surface, "_facts", {})
    agent_surface.register_caller_facts("test.issue231", resolver)
    try:
        sentinel = object()
        principal = Principal(
            kind="api_key",
            workspace_id=uuid.uuid4(),
            subject_id=uuid.uuid4(),
            scopes=frozenset({"tasks:read"}),
        )
        caller = await agent_surface.resolve_caller(principal, session=sentinel)  # type: ignore[arg-type]
        assert caller.is_master is True
        assert seen_sessions == [sentinel]
    finally:
        agent_surface.unregister_caller_facts("test.issue231")

    # Verify auth.api.task_token_run reuses a passed session without opening tenant_session.
    async def fail_tenant_session(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("nested tenant_session must not be opened")

    class FakeSession:
        async def scalar(self, _stmt: Any) -> uuid.UUID:
            return run_id

    run_id = uuid.uuid4()
    tt_principal = Principal(
        kind="task_token",
        workspace_id=uuid.uuid4(),
        subject_id=uuid.uuid4(),
    )
    monkeypatch.setattr(auth_api, "tenant_session", fail_tenant_session)
    got = await auth_api.task_token_run(tt_principal, session=FakeSession())  # type: ignore[arg-type]
    assert got == run_id


@pytest.mark.req("PERF-1", "SEC-1")
@pytest.mark.wp("P0-13")
async def test_issue_231_session_resolve_uses_cache_and_invalidates_on_revoke(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-231-05
    `auth.sessions.resolve` caches session lookups in `auth.session_by_hmac` so repeated
    requests avoid Postgres round trips, and `revoke` calls `invalidate_on_commit`.
    """
    now = datetime(2026, 3, 9, 12, 0, tzinfo=UTC)
    ws_id = uuid.uuid4()
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    token = "session-token-value-issue-231"
    token_hmac = b"\xab" * 32
    db_queries = 0

    class FakeRow:
        def __init__(self) -> None:
            self.session_id = session_id
            self.user_id = user_id
            self.workspace_id = ws_id
            self.last_seen_at = now
            self.expires_at = now + timedelta(days=30)
            self.revoked_at = None

    class FakeResult:
        def first(self) -> FakeRow:
            return FakeRow()

    class FakeSession:
        async def __aenter__(self) -> FakeSession:
            return self

        async def __aexit__(self, *_a: Any) -> None:
            return None

        def begin(self) -> Any:
            return contextlib.asynccontextmanager(_empty_cm)()

        async def execute(self, *_a: Any, **_kw: Any) -> FakeResult:
            nonlocal db_queries
            db_queries += 1
            return FakeResult()

    async def _empty_cm() -> AsyncIterator[None]:
        yield None

    local_cache = cache.InProcessCache(FixedClock(now))
    monkeypatch.setattr(sessions, "session_token_hmac", lambda _t: token_hmac)
    monkeypatch.setattr(sessions, "csrf_token", lambda sid: f"csrf-{sid}")
    monkeypatch.setattr(sessions.db, "app_sessionmaker", lambda: FakeSession)

    with cache.use_backend(local_cache):
        p1 = await sessions.resolve(token, now)
        p2 = await sessions.resolve(token, now)
        assert isinstance(p1, Principal)
        assert isinstance(p2, Principal)
        assert p1.session_id == session_id
        assert db_queries == 1  # second lookup served from SESSION_CACHE

        invalidated: list[cache.CacheKey] = []

        async def spy_invalidate(_s: Any, key: cache.CacheKey) -> None:
            invalidated.append(key)

        class RevokeRow:
            id = session_id

            def __init__(self) -> None:
                self.token_hmac = token_hmac

        class RevokeResult:
            def first(self) -> RevokeRow:
                return RevokeRow()

        class RevokeSession:
            async def execute(self, *_a: Any, **_kw: Any) -> RevokeResult:
                return RevokeResult()

        monkeypatch.setattr(sessions, "invalidate_on_commit", spy_invalidate)
        assert await sessions.revoke(RevokeSession(), user_id, session_id, now) is True  # type: ignore[arg-type]
        assert invalidated == [sessions._cache_key(token_hmac)]
