"""Security regression tests for daemon git worktree hardening (#219)."""

from __future__ import annotations

import subprocess
import uuid
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

    from tumnis_daemon.config import DaemonConfig


@pytest.mark.req("SEC-8")
@pytest.mark.wp("P2-07")
@pytest.mark.parametrize("kind", ["file_uri", "bare_path", "http", "git_proto", "ext"])
def test_issue_219_rejects_disallowed_clone_url_protocols(
    kind: str,
    cfg: DaemonConfig,
    tmp_path: Path,
    tmp_git_repo: tuple[Path, Path],
) -> None:
    """Default daemon config refuses file://, bare filesystem paths, http://, git://, and
    ext:: clone URLs with WorktreeRefused before invoking git."""
    from tumnis_daemon.protocol import RepoLocation  # noqa: PLC0415
    from tumnis_daemon.worktree import WorktreeRefused, prepare  # noqa: PLC0415

    _repo, remote = tmp_git_repo
    urls = {
        "file_uri": remote.as_uri(),
        "bare_path": str(remote),
        "http": "http://127.0.0.1:1/repo.git",
        "git_proto": "git://127.0.0.1:1/repo.git",
        "ext": "ext::sh -c true",
    }
    run_id = str(uuid.uuid4())
    with pytest.raises(WorktreeRefused):
        prepare(cfg, run_id, RepoLocation(kind="repo", clone_url=urls[kind]))


@pytest.mark.req("SEC-8")
@pytest.mark.wp("P2-07")
def test_issue_219_git_hardens_config_and_rejects_tampered_gitdir(
    cfg: DaemonConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_git disables protocol.allow by default plus core.fsmonitor and core.hooksPath;
    remove() ignores a tampered .git pointer targeting a path outside mirrors/allowed roots."""
    from tumnis_daemon import worktree as wt  # noqa: PLC0415

    seen_cmds: list[list[str]] = []

    def _fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen_cmds.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(wt.subprocess, "run", _fake_run)
    wt._git(None, "status")
    assert len(seen_cmds) == 1
    cmd = seen_cmds[0]
    assert "protocol.allow=never" in cmd
    assert "core.fsmonitor=false" in cmd
    assert "core.hooksPath=/dev/null" in cmd

    # Tampered .git pointer outside mirrors_dir and allowed_roots must not invoke git --git-dir.
    seen_cmds.clear()
    run_id = str(uuid.uuid4())
    wt_dir = wt.worktrees_dir(cfg) / run_id
    wt_dir.mkdir(parents=True)
    outside = tmp_path / "tampered" / "worktrees" / run_id
    (wt_dir / ".git").write_text(f"gitdir: {outside}\n", encoding="utf-8")
    repo = wt.remove(cfg, run_id)
    assert repo is None
    assert seen_cmds == []
    assert not wt_dir.exists()


@pytest.mark.req("SEC-2")
@pytest.mark.wp("P2-07")
def test_pack_removes_partial_archive_on_refusal(tmp_path: Path) -> None:
    """T-ISSUE-219-07
    If `_pack` refuses a tree mid-stream (e.g. absolute symlink), the partial destination
    file is removed so no truncated 0600 archive is left behind and retries do not hit
    FileExistsError (#219).
    """
    import tarfile  # noqa: PLC0415

    from tumnis_daemon.archive import _pack  # noqa: PLC0415

    root = tmp_path / "profile"
    root.mkdir()
    (root / "ok.txt").write_text("hello")
    (root / "escape").symlink_to("/etc/passwd")
    dest = tmp_path / "out.tar.zst"

    with pytest.raises(tarfile.FilterError):
        _pack(root, dest)
    assert not dest.exists()
