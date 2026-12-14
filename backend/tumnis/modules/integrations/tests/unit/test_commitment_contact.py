"""Commitment contacts are evidence, never an arbitrary participant."""

from importlib import import_module

import pytest


@pytest.mark.req("FR-14.8")
@pytest.mark.wp("P3-21")
@pytest.mark.xfail(strict=True, reason="spec:P3-21")
def test_contact_is_one_external_address_or_unknown() -> None:
    """T-P3-21-09"""
    contact = import_module("tumnis.modules.integrations.rules").commitment_contact
    own = ["ME@example.org", "other@example.org"]
    assert (
        contact(["me@example.org", " JO@example.org ", "jo@example.org"], own) == "jo@example.org"
    )
    assert contact(["other@example.org", "", None, "Jo"], own) is None
    assert contact(["jo@example.org", "bea@example.org"], own) is None
