"""Read-only mail import, identity and address checks."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

import pytest

from tumnis.core.adapters.errors import AdapterUnavailable
from tumnis.modules.integrations.adapters.mcp_client import TOOL_ALLOWLISTS

if TYPE_CHECKING:
    from tumnis.core.clock import FixedClock

pytestmark = [pytest.mark.wp("P3-03"), pytest.mark.req("FR-14.9")]


@pytest.mark.req("FR-14.8")
@pytest.mark.xfail(strict=True, reason="spec:P3-03")
def test_message_key_same_across_mailboxes() -> None:
    """T-P3-03-06"""
    key = import_module("tumnis.modules.integrations.adapters.inbox_zero").message_key
    message = {
        "from": "Jo <JO@example.org>",
        "subject": "Plan",
        "date": "2026-03-09T09:00:00Z",
        "content": "a" * 200,
    }
    other = dict(message, content=message["content"] + "!", messageId="copy")
    assert key(message) == key(other)
    assert key(message) != key(dict(message, subject="Update"))
    assert key(dict(message, internetMessageId="<id@example.org>")) == key(
        {"internetMessageId": "<id@example.org>"}
    )


@pytest.mark.xfail(strict=True, reason="spec:P3-03")
def test_no_send_method_exists() -> None:
    """T-P3-03-09"""
    assert TOOL_ALLOWLISTS["inbox_zero"] == {"list_email_accounts", "search_inbox", "read_thread"}
    cls = import_module("tumnis.modules.integrations.adapters.inbox_zero").InboxZero
    assert not any("send" in attr or "draft" in attr for attr in dir(cls))


@pytest.mark.xfail(strict=True, reason="spec:P3-03")
async def test_pins_mailbox_across_pages_and_rejects_wrong_account(clock: FixedClock) -> None:
    """T-P3-03-14"""
    fake = import_module("tumnis.modules.integrations.adapters.fake_inbox_zero").InboxZeroFake(
        clock=clock
    )
    fake.script(
        "list_email_accounts",
        {"accounts": [{"id": "other", "email": "other@example.com"}, fake.account]},
    )
    fake.script(
        "search_inbox",
        {"emailAccount": fake.account, "messages": [], "hasMore": True, "nextPageToken": "two"},
    )
    page = await fake.sync({"since": "2026-03-09T11:40:00Z"})
    assert page.has_more
    assert fake.calls[-1][1]["emailAccountId"] == "box"
    fake.script("list_email_accounts", {"accounts": [dict(fake.account, id="changed")]})
    with pytest.raises(AdapterUnavailable):
        await fake.sync(page.next_cursor)
    assert fake.calls[-1][0] == "list_email_accounts"


@pytest.mark.xfail(strict=True, reason="spec:P3-03")
async def test_missing_or_partial_result_never_means_deleted(clock: FixedClock) -> None:
    """T-P3-03-15"""
    fake = import_module("tumnis.modules.integrations.adapters.fake_inbox_zero").InboxZeroFake(
        clock=clock
    )
    fake.script("search_inbox", {"emailAccount": fake.account, "messages": [], "hasMore": True})
    with pytest.raises(AdapterUnavailable):
        await fake.sync(None)
    fake.script("search_inbox", {"emailAccount": fake.account, "messages": [{"threadId": "t"}]})
    fake.script(
        "read_thread",
        {"emailAccount": dict(fake.account, id="wrong"), "threadId": "t", "messages": []},
    )
    with pytest.raises(AdapterUnavailable):
        await fake.sync(None)
