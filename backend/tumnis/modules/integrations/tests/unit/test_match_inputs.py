"""The actual catalogue is the allow-list for both questions."""

import json
from importlib import import_module
from pathlib import Path
from uuid import UUID

import pytest


@pytest.mark.req("FR-11.4", "FR-14.8")
@pytest.mark.wp("P3-06")
@pytest.mark.xfail(strict=True, reason="spec:P3-06")
def test_inputs_use_only_catalogue_fields() -> None:
    """T-P3-06-07"""
    rules = import_module("tumnis.modules.integrations.rules")
    catalogue = import_module("tumnis.modules.decisions.catalog").CATALOGUE
    for source in ("inbox_zero", "granola"):
        for path in (Path(__file__).parents[1] / "recordings" / source).glob("*.json"):
            for rec in json.loads(path.read_text())["expected"]:
                if rec["record_type"] not in ("note", "message"):
                    continue
                title = rec.get("title") or rec.get("subject")
                participants = rec.get("attendees", rec.get("to_addrs", []))
                item = rules.CanonicalItem(
                    kind="note" if source == "granola" else "email",
                    sender_email=rec.get("from_addr"),
                    subject=title,
                    participants=tuple(participants),
                    body="x" * 2000 + "attachment-secret",
                )
                match = rules.match_inputs(item)
                assert match["subject"] == title
                assert match["participants"] == participants
                for point, fields in (
                    ("project_match", match),
                    ("actionability", rules.actionability_inputs(item)),
                ):
                    assert fields.keys() <= catalogue[point].fields.keys()
                    assert fields["body_head"] == "x" * 2000
                    assert "attachment-secret" not in str(fields)
    clinic = rules.ProjectLite(
        id=UUID(int=1), name="Clinic", local_only=True, domains=("example.org",)
    )
    item = rules.CanonicalItem(
        kind="note", participants=tuple(["a@example.com"] * 20 + ["Jo@EXAMPLE.ORG"])
    )
    assert rules.local_only_hint(item, [clinic]) == clinic.id
    assert len(rules.match_inputs(item)["participants"]) == 20
    assert (
        rules.local_only_hint(
            rules.CanonicalItem(kind="email", sender_email="a@wrongexample.org"), [clinic]
        )
        is None
    )
