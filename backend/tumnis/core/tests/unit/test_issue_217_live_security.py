"""WebSocket /ws authorization, origin scheme validation, and revocation teardown (#217)."""

from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from tumnis.core import live
from tumnis.core.principal import Principal


@pytest.mark.req("SEC-1", "ADR-0004")
@pytest.mark.wp("P0-22")
def test_issue_217_origin_allowed_enforces_scheme() -> None:
    """T-ISSUE-217-01
    `origin_allowed` rejects non-HTTP(S) schemes and scheme mismatches (e.g. `http://`
    against a `wss://` handshake) when `PUBLIC_BASE_URL` is unset.
    """
    assert live.origin_allowed("http://app.example", "app.example", None, scheme="wss") is False
    assert live.origin_allowed("https://app.example", "app.example", None, scheme="ws") is False
    assert (
        live.origin_allowed("javascript://app.example", "app.example", None, scheme="ws") is False
    )
    assert live.origin_allowed("https://app.example", "app.example", None, scheme="wss") is True
    assert live.origin_allowed("http://testserver", "testserver", None, scheme="ws") is True


@pytest.mark.req("SEC-2", "R-28", "ADR-0004")
@pytest.mark.wp("P0-22")
async def test_issue_217_live_socket_rejects_project_limited_and_readless_keys() -> None:
    """T-ISSUE-217-02
    `WS /ws` refuses project-limited API keys (R-28) and keys without a read scope with
    1008 (`POLICY_VIOLATION`) before accepting the connection.
    """
    ws_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    forbidden = [
        Principal(
            kind="api_key",
            workspace_id=ws_id,
            subject_id=uuid.uuid4(),
            scopes=frozenset({"tasks:read"}),
            project_ids=frozenset({proj_id}),
        ),
        Principal(
            kind="api_key",
            workspace_id=ws_id,
            subject_id=uuid.uuid4(),
            scopes=frozenset({"tasks:write"}),
            project_ids=None,
        ),
        Principal(
            kind="api_key",
            workspace_id=ws_id,
            subject_id=uuid.uuid4(),
            scopes=frozenset({"context:read"}),
            project_ids=None,
        ),
    ]

    class FakeWebSocket:
        def __init__(self, principal: Principal) -> None:
            self.headers = {"origin": "https://tumnis.example", "host": "tumnis.example"}
            self.url = SimpleNamespace(scheme="wss")
            self.state = SimpleNamespace(principal=principal)
            self.app = SimpleNamespace(
                state=SimpleNamespace(
                    settings=SimpleNamespace(public_base_url="https://tumnis.example"),
                    live_hub=live.LiveHub("postgresql://unused"),
                )
            )
            self.accepted = False
            self.closed_codes: list[int] = []

        async def accept(self) -> None:
            self.accepted = True

        async def close(self, code: int = 1000) -> None:
            self.closed_codes.append(code)

    for principal in forbidden:
        ws = FakeWebSocket(principal)
        await live.live_socket(ws)  # type: ignore[arg-type]
        assert ws.accepted is False
        assert ws.closed_codes == [live.POLICY_VIOLATION]


@pytest.mark.req("SEC-2", "ADR-0004")
@pytest.mark.wp("P0-22")
async def test_issue_217_live_hub_revocation_closes_only_revoked_socket() -> None:
    """T-ISSUE-217-03
    A revocation notification on `tumnis_live` closes only the revoked session's or key's
    open WebSocket with 1008 (`POLICY_VIOLATION`) while leaving other sockets untouched.
    """
    ws_id = uuid.uuid4()
    user_id = uuid.uuid4()
    session_a = uuid.uuid4()
    session_b = uuid.uuid4()
    key_a = uuid.uuid4()

    hub = live.LiveHub("postgresql://unused")
    q_sess_a = hub.subscribe(
        ws_id, principal_kind="session", credential_id=session_a, subject_id=user_id
    )
    q_sess_b = hub.subscribe(
        ws_id, principal_kind="session", credential_id=session_b, subject_id=user_id
    )
    q_key_a = hub.subscribe(ws_id, principal_kind="api_key", credential_id=key_a, subject_id=key_a)

    hub.dispatch(json.dumps({"ws": str(ws_id), "revoke": "session", "id": str(session_a)}))
    await asyncio.sleep(0)
    assert q_sess_a.get_nowait() is live.REVOKED
    assert q_sess_b.empty()
    assert q_key_a.empty()

    hub.dispatch(json.dumps({"ws": str(ws_id), "revoke": "api_key", "id": str(key_a)}))
    await asyncio.sleep(0)
    assert q_key_a.get_nowait() is live.REVOKED
    assert q_sess_b.empty()

    closed_codes: list[int] = []
    sent: list[dict[str, Any]] = []
    q_serve: asyncio.Queue[live.LiveMessage] = asyncio.Queue()
    q_serve.put_nowait(live.REVOKED)

    class ClosingSocket:
        async def send_json(self, payload: dict[str, Any]) -> None:
            sent.append(payload)

        async def close(self, code: int = 1000) -> None:
            closed_codes.append(code)

        async def receive(self) -> dict[str, Any]:
            await asyncio.sleep(10)
            return {"type": "websocket.disconnect"}

    await live._serve(ClosingSocket(), q_serve)  # type: ignore[arg-type]
    assert sent == []
    assert closed_codes == [live.POLICY_VIOLATION]
