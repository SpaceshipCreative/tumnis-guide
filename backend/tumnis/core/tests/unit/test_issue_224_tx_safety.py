"""Idempotency target hashing, deadletter SessionDep, and post-commit data-key caching (#224)."""

from __future__ import annotations

import inspect
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from tumnis.core import crypto, deadletter, idempotency, settings_store


@pytest.mark.req("REL-2")
@pytest.mark.wp("P0-10")
def test_issue_224_idempotency_hash_includes_concrete_path_and_query() -> None:
    """T-ISSUE-224-01
    Idempotency request hashing distinguishes requests on the same route template that
    target different resource IDs or query parameters, while canonicalizing query order.
    """
    req_a = SimpleNamespace(
        url=SimpleNamespace(path="/v1/tasks/00000000-0000-0000-0000-000000000001", query=""),
        state=SimpleNamespace(route_template="/v1/tasks/{task_id}"),
    )
    req_b = SimpleNamespace(
        url=SimpleNamespace(path="/v1/tasks/00000000-0000-0000-0000-000000000002", query=""),
        state=SimpleNamespace(route_template="/v1/tasks/{task_id}"),
    )
    req_q1 = SimpleNamespace(
        url=SimpleNamespace(
            path="/v1/tasks/00000000-0000-0000-0000-000000000001/recurrence",
            query="version=1&b=2",
        ),
        state=SimpleNamespace(route_template="/v1/tasks/{task_id}/recurrence"),
    )
    req_q1_reordered = SimpleNamespace(
        url=SimpleNamespace(
            path="/v1/tasks/00000000-0000-0000-0000-000000000001/recurrence",
            query="b=2&version=1",
        ),
        state=SimpleNamespace(route_template="/v1/tasks/{task_id}/recurrence"),
    )
    req_q2 = SimpleNamespace(
        url=SimpleNamespace(
            path="/v1/tasks/00000000-0000-0000-0000-000000000001/recurrence",
            query="version=2&b=2",
        ),
        state=SimpleNamespace(route_template="/v1/tasks/{task_id}/recurrence"),
    )

    body = b'{"title": "Same"}'
    h_a = idempotency.request_hash("PATCH", idempotency._request_target(req_a), body)  # type: ignore[arg-type]
    h_b = idempotency.request_hash("PATCH", idempotency._request_target(req_b), body)  # type: ignore[arg-type]
    assert h_a != h_b

    h_q1 = idempotency.request_hash("DELETE", idempotency._request_target(req_q1), b"")  # type: ignore[arg-type]
    h_q1_same = idempotency.request_hash(
        "DELETE",
        idempotency._request_target(req_q1_reordered),  # type: ignore[arg-type]
        b"",
    )
    h_q2 = idempotency.request_hash("DELETE", idempotency._request_target(req_q2), b"")  # type: ignore[arg-type]
    assert h_q1 == h_q1_same
    assert h_q1 != h_q2


@pytest.mark.req("REL-2", "REL-3")
@pytest.mark.wp("P0-07")
def test_issue_224_deadletter_write_routes_use_session_dep() -> None:
    """T-ISSUE-224-02
    Idempotent dead-letter write routes (`post_retry`, `post_discard`) take `session: SessionDep`
    so the dead-letter transition, audit row, and idempotency record share one transaction.
    """
    for handler in (deadletter.post_retry, deadletter.post_discard):
        params = inspect.signature(handler).parameters
        assert "session" in params
    for fn in (deadletter.retry, deadletter.discard):
        params = inspect.signature(fn).parameters
        assert "session" in params


@pytest.mark.req("SEC-6")
@pytest.mark.wp("P0-08")
async def test_issue_224_settings_store_defers_data_key_cache_until_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-224-03
    Creating a workspace's first data key in `_sealing_key` does not publish the key to
    the process-wide cache until `after_commit`; a rollback discards it.
    """
    ws_id = uuid.uuid4()
    monkeypatch.setattr(crypto._state, "data_keys", {})
    master = crypto.MasterKeys(active=1, keys={1: b"\x11" * 32})
    monkeypatch.setattr(crypto, "master_keys", lambda: master)

    sync_session = SimpleNamespace(info={})
    calls = 0

    class FakeSession:
        def __init__(self) -> None:
            self.sync_session = sync_session

        async def execute(self, _stmt: Any, _params: Any = None) -> Any:
            nonlocal calls
            calls += 1
            if calls == 1:
                return SimpleNamespace(one_or_none=lambda: None)
            return SimpleNamespace(one_or_none=lambda: SimpleNamespace(key_version=1))

    fake_s = FakeSession()
    ver, key = await settings_store._sealing_key(fake_s, ws_id)  # type: ignore[arg-type]
    assert ver == 1
    # Before commit, process-wide cache MUST NOT hold the uncommitted key.
    assert crypto.remembered_data_key(ws_id, 1) is None

    # After rollback, the pending key is dropped and never cached.
    settings_store._drop_pending_data_keys(sync_session)
    assert crypto.remembered_data_key(ws_id, 1) is None

    # Re-create and commit: now it is published to the process-wide cache.
    calls = 0
    ver2, key2 = await settings_store._sealing_key(fake_s, ws_id)  # type: ignore[arg-type]
    assert ver2 == 1
    assert key2 != key
    assert crypto.remembered_data_key(ws_id, 1) is None
    settings_store._publish_data_keys(sync_session)
    assert crypto.remembered_data_key(ws_id, 1) == key2
