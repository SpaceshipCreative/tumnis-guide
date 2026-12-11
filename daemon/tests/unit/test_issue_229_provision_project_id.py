"""Provisioning seeds TUMNIS_PROJECT_ID into the created profile's .env (#229)."""

from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from tumnis_daemon import provision
from tumnis_daemon.config import DaemonConfig
from tumnis_daemon.protocol import Provision


@pytest.mark.req("FR-2.1", "FR-13.2")
@pytest.mark.wp("P1-06")
async def test_issue_229_provision_seeds_tumnis_project_id_in_profile_env(
    cfg: DaemonConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T-ISSUE-229-03
    `handle_provision` writes `TUMNIS_PROJECT_ID=<project_id>` into the newly provisioned
    profile's `.env` (mode 0600) so scheduled `project-digest` runs know their project UUID.
    """
    template_dir = tmp_path / "template"
    template_dir.mkdir()
    (template_dir / "VERSION").write_text("1.2.1\n", encoding="utf-8")
    source_env = tmp_path / "profile.env"
    source_env.write_text("TUMNIS_URL=https://tumnis.example\n", encoding="utf-8")
    profiles_dir = tmp_path / "hermes" / "profiles"

    local_cfg = dataclasses.replace(
        cfg,
        template_dir=template_dir,
        hermes_profiles_dir=profiles_dir,
        profile_env_file=source_env,
    )

    async def fake_hermes(_cfg: DaemonConfig, *args: str, **_kw: Any) -> tuple[int, str]:
        if args[:2] == ("profile", "show"):
            return (1, "")  # does not exist yet
        if args[:2] == ("profile", "install"):
            (profiles_dir / "acme-site").mkdir(parents=True, exist_ok=True)
            return (0, "installed")
        return (0, "")

    monkeypatch.setattr(provision, "_hermes", fake_hermes)

    project_id = uuid.uuid4()
    msg = Provision(
        message_id=uuid.uuid4(),
        correlation_id="prov-1",
        sent_at=datetime.now(UTC),
        request_id=uuid.uuid4(),
        profile="acme-site",
        mode="create",
        template="project-template",
        template_version="1.2.1",
        project_id=project_id,
    )
    res = await provision.handle_provision(msg, local_cfg)
    assert res.status == "created"
    env_text = (profiles_dir / "acme-site" / ".env").read_text(encoding="utf-8")
    assert f"TUMNIS_PROJECT_ID={project_id}" in env_text
    assert "TUMNIS_URL=https://tumnis.example" in env_text
