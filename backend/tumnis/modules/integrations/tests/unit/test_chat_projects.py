"""Exact project hints never bypass local processing or a shared-channel choice."""

from importlib import import_module
from uuid import UUID

import pytest


@pytest.mark.wp("P3-05")
@pytest.mark.req("FR-11.4", "FR-14.8", "Integrations: Chat")
@pytest.mark.xfail(strict=True, reason="spec:P3-05")
def test_private_shared_and_unknown_channel_hints() -> None:
    """T-P3-05-32"""
    rules = import_module("tumnis.modules.integrations.rules")
    channel = "111111111111111111"
    private = rules.ProjectLite(
        id=UUID(int=1), name="Clinic", local_only=True, chat_channels=(channel,), archived=True
    )
    first = rules.ProjectLite(
        id=UUID(int=2), name="Print", local_only=False, chat_channels=(channel,)
    )
    second = rules.ProjectLite(
        id=UUID(int=3), name="Web", local_only=False, chat_channels=(channel,)
    )
    other = rules.ProjectLite(
        id=UUID(int=4), name="Another", local_only=False, chat_channels=(channel + "1",)
    )
    chat = rules.CanonicalItem(kind="chat", channel=channel)
    assert rules.local_only_hint(chat, [first, other, private]) == private.id
    assert rules.match_options(chat, [other, private], local=True) == []
    assert rules.match_options(chat, [other, first], local=False) == [first]
    assert rules.match_options(chat, [first, second], local=False) == []
    assert rules.match_options(chat, [other], local=False) == [other]
    assert channel not in str(first.option())
    assert channel not in str(rules.match_inputs(chat))
