"""Release buildx setup, extract SBOM verification, and rollback rehearsal key minting (#230)."""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[3]
RELEASE_YML = REPO / ".github" / "workflows" / "release.yml"
VERIFY = REPO / "scripts" / "release" / "verify_assets.py"
REHEARSAL = REPO / "scripts" / "release" / "rollback_rehearsal.sh"


def _load_verify() -> Any:
    spec = importlib.util.spec_from_file_location("verify_assets_230", VERIFY)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["verify_assets_230"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.req("REL-4", "SEC-7")
@pytest.mark.wp("P0-30")
def test_issue_230_release_yml_uses_buildx_without_push_load_conflict() -> None:
    """T-ISSUE-230-01
    `release.yml` sets up Buildx with a commit-SHA-pinned `docker/setup-buildx-action`
    before `docker/build-push-action`, never combines `push: true` with `load: true`, and
    runs `verify_assets.py --with-extract`.
    """
    steps: list[dict[str, Any]] = yaml.safe_load(RELEASE_YML.read_text(encoding="utf-8"))["jobs"][
        "release"
    ]["steps"]
    buildx_indices = [
        i
        for i, s in enumerate(steps)
        if re.match(r"^docker/setup-buildx-action@[0-9a-f]{40}$", str(s.get("uses", "")))
    ]
    build_indices = [
        i
        for i, s in enumerate(steps)
        if str(s.get("uses", "")).startswith("docker/build-push-action")
    ]
    assert buildx_indices, "release.yml must invoke SHA-pinned docker/setup-buildx-action"
    assert build_indices
    assert buildx_indices[0] < build_indices[0]
    for idx in build_indices:
        with_cfg = steps[idx].get("with") or {}
        assert not (with_cfg.get("push") is True and with_cfg.get("load") is True)
    verify_step = next(s for s in steps if s.get("id") == "verify-assets")
    assert "--with-extract" in str(verify_step.get("run", ""))


@pytest.mark.req("SEC-7", "SAAS-1")
@pytest.mark.wp("P4-06")
def test_issue_230_verify_assets_requires_extract_sbom_with_flag() -> None:
    """T-ISSUE-230-02
    `verify_assets.missing_assets(..., include_extract=True)` requires `sbom-extract.cdx.json`
    in addition to `sbom.cdx.json`, `openapi-<tag>.json`, and `schemas-<tag>.tar.gz`.
    """
    mod = _load_verify()
    tag = "v1.0.0"
    base_assets = [
        {"name": "sbom.cdx.json", "size": 100},
        {"name": f"openapi-{tag}.json", "size": 100},
        {"name": f"schemas-{tag}.tar.gz", "size": 100},
    ]
    assert mod.missing_assets(tag, base_assets, include_extract=True) == ["sbom-extract.cdx.json"]
    full_assets = [*base_assets, {"name": "sbom-extract.cdx.json", "size": 100}]
    assert mod.missing_assets(tag, full_assets, include_extract=True) == []


@pytest.mark.req("REL-4")
@pytest.mark.wp("P0-30")
def test_issue_230_rollback_rehearsal_mints_key_and_never_silently_skips_data_smoke() -> None:
    """T-ISSUE-230-03
    `rollback_rehearsal.sh` passes `bash -n`, mints a throwaway `TUMNIS_KEY` when unset,
    and fails instead of silently skipping `data_smoke` with a warning.
    """
    text = REHEARSAL.read_text(encoding="utf-8")
    assert "mint_rehearsal_key" in text
    assert "TUMNIS_KEY unset; data smoke skipped" not in text
    res = subprocess.run(  # noqa: S603
        ["bash", "-n", str(REHEARSAL)],  # noqa: S607
        check=False,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr
