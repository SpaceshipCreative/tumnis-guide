"""Session and API key revocations trigger open `/ws` teardown (#217)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from tumnis.core import audit, live
from tumnis.core.principal import Principal
from tumnis.modules.auth import api, sessions

NOW = datetime(2026, 3, 9, 12, 0, tzinfo=UTC)


@pytest.mark.req("SEC-2", "ADR-0004")
@pytest.mark.wp("P0-13")
async def test_issue_217_logout_and_revoke_session_emit_live_revocation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-217-04
    `logout`, `revoke_session`, and `revoke_other_sessions` queue live WebSocket teardown
    notifications for every revoked session.
    """
    ws_id = uuid.uuid4()
    user_id = uuid.uuid4()
    sess_1 = uuid.uuid4()
    sess_2 = uuid.uuid4()
    sess_3 = uuid.uuid4()
    principal = Principal(kind="session", workspace_id=ws_id, subject_id=user_id, session_id=sess_1)

    revoked_calls: list[tuple[str, uuid.UUID, uuid.UUID | None]] = []

    def spy_revoke_live(
        _s: Any, kind: str, target_id: uuid.UUID, *, workspace_id: uuid.UUID | None = None
    ) -> None:
        revoked_calls.append((kind, target_id, workspace_id))

    async def fake_revoke(_s: Any, _uid: uuid.UUID, _sid: uuid.UUID, _now: datetime) -> bool:
        return True

    async def fake_revoke_others(
        _s: Any, _uid: uuid.UUID, _keep: uuid.UUID, _now: datetime
    ) -> list[uuid.UUID]:
        return [sess_2, sess_3]

    async def fake_audit(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(live, "revoke_live", spy_revoke_live)
    monkeypatch.setattr(sessions, "revoke", fake_revoke)
    monkeypatch.setattr(sessions, "revoke_others", fake_revoke_others)
    monkeypatch.setattr(audit, "record", fake_audit)

    fake_s: Any = object()
    await api.logout(fake_s, principal, now=NOW)
    await api.revoke_session(fake_s, principal, sess_2, now=NOW)
    await api.revoke_other_sessions(fake_s, principal, now=NOW)

    assert revoked_calls == [
        ("session", sess_1, ws_id),
        ("session", sess_2, ws_id),
        ("session", sess_2, ws_id),
        ("session", sess_3, ws_id),
    ]
