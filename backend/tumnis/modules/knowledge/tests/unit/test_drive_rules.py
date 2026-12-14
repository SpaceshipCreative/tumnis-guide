"""Google Workspace export and trust decisions at the import boundary."""

from importlib import import_module

import pytest

pytestmark = [pytest.mark.wp("P3-11"), pytest.mark.req("FR-15.9")]
RULES = "tumnis.modules.knowledge.rules"


@pytest.mark.xfail(strict=True, reason="spec:P3-11")
def test_export_mime_table() -> None:
    """T-P3-11-01"""
    export = import_module(RULES).export_mime_for
    assert export("application/vnd.google-apps.document") == "text/markdown"
    assert export("application/vnd.google-apps.spreadsheet") == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert export("application/vnd.google-apps.presentation") == "text/plain"
    assert export("application/vnd.google-apps.folder") is None
    assert export("application/pdf") is None


@pytest.mark.req("SAF-1")
@pytest.mark.xfail(strict=True, reason="spec:P3-11")
def test_files_shared_by_others_are_tainted() -> None:
    """T-P3-11-06"""
    trust = import_module(RULES).drive_trust
    connected = {"OWNER@example.com"}
    mine = {"emailAddress": "owner@example.com"}
    theirs = {"emailAddress": "owner@example.com.invalid"}
    assert trust({"owners": [mine]}, connected) == "trusted"
    assert trust({"owners": [theirs, mine]}, connected) == "trusted"
    assert trust({"owners": [theirs]}, connected) == "untrusted"
    assert trust({"owners": [{"me": True}]}, connected) == "untrusted"
    assert trust({"owners": []}, connected) == "untrusted"
    assert trust({}, connected) == "untrusted"
    assert trust({"owners": [mine]}, set()) == "untrusted"


@pytest.mark.xfail(strict=True, reason="spec:P3-11")
def test_only_self_hosted_deployments_allow_folder_imports() -> None:
    """T-P3-11-20"""
    allowed = import_module(RULES).folder_mode_allowed
    assert allowed("self-hosted")
    assert not allowed("hosted")
    assert not allowed("")
