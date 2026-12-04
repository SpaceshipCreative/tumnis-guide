"""Per-run container isolation for Hermes executions inside single tumnis-daemon (#220)."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import stat
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest

from tumnis_daemon import config as config_mod
from tumnis_daemon import runner
from tumnis_daemon.protocol import Run, envelope

REPO = Path(__file__).resolve().parents[2]


def _make_run(profile: str = "acme-site", packet: dict[str, Any] | None = None) -> Run:
    run_id = uuid.uuid4()
    return Run(
        **envelope(f"run:{run_id}"),
        run_id=run_id,
        profile=profile,
        skill="work",
        packet=packet or {"prompt_text": "hello"},
        output_schema={"family": "results", "name": "task_result", "version": 1},
        workdir_policy="none",
        timeout_s=30,
    )


@pytest.mark.req("SEC-8", "R-26")
@pytest.mark.wp("P2-07")
def test_issue_220_container_argv_enforces_hardening_and_mount_isolation(
    cfg: config_mod.DaemonConfig, tmp_path: Path
) -> None:
    """T-ISSUE-220-01
    Container run argv drops all Linux capabilities, blocks privilege escalation, sets
    PID/memory/CPU limits and read-only rootfs, mounts ONLY the single target profile and
    workspace (never `/etc/tumnis`, `state.db`, `archives/`, parent `profiles/`, or
    `/var/run/docker.sock`), and passes `TUMNIS_TOKEN` by name only (never value in argv).
    """
    from tumnis_daemon import container  # noqa: PLC0415

    profiles_dir = tmp_path / "hermes" / "profiles"
    target_profile = profiles_dir / "acme-site"
    other_profile = profiles_dir / "tumnis-master"
    target_profile.mkdir(parents=True)
    other_profile.mkdir(parents=True)
    worktree_dir = cfg.state_dir / "worktrees" / "wt-1"
    worktree_dir.mkdir(parents=True)

    run_msg = _make_run(profile="acme-site")
    ccfg = container.ContainerConfig(
        enabled=True,
        runtime="docker",
        image="ghcr.io/spaceshipcreative/tumnis-agent:v1.0.0",
        memory_limit="2g",
        cpus="2.0",
        pids_limit=256,
        read_only_rootfs=True,
    )
    secret_token = "tmn_task_super_secret_value_12345"  # noqa: S105
    argv, cname = container.build_run_argv(
        ccfg,
        run_msg,
        profile_dir=target_profile,
        workspace_dir=worktree_dir,
        query_relpath=".tumnis/query.txt",
        env={"PATH": "/usr/bin", "TUMNIS_TOKEN": secret_token, "HERMES_FOO": "bar"},
        state_dir=cfg.state_dir,
        hermes_profiles_dir=profiles_dir,
        token_file=cfg.token_file,
    )

    assert cname == f"tumnis-run-{run_msg.run_id}"
    assert argv[:4] == ["docker", "run", "--rm", "--init"]
    assert "--user" in argv
    assert f"{os.getuid()}:{os.getgid()}" in argv
    assert "--cap-drop=ALL" in argv
    assert "--security-opt=no-new-privileges:true" in argv
    assert "--pids-limit=256" in argv
    assert "--memory=2g" in argv
    assert "--cpus=2.0" in argv
    assert "--read-only" in argv
    assert "--privileged" not in argv

    # Secret value must never appear in argv; only variable name `-e TUMNIS_TOKEN`.
    joined = " ".join(argv)
    assert secret_token not in joined
    assert "-e" in argv
    assert "TUMNIS_TOKEN" in argv
    assert "/etc/tumnis" not in joined
    assert "docker.sock" not in joined
    assert "state.db" not in joined
    assert "tumnis-master" not in joined

    # Writable cache/config tmpfs mounts match the host UID/GID under read-only rootfs.
    tmpfs_args = [argv[i + 1] for i, tok in enumerate(argv) if tok == "--tmpfs"]
    assert any(
        "/home/agent/.cache:" in arg and f"uid={os.getuid()},gid={os.getgid()}" in arg
        for arg in tmpfs_args
    )
    assert "XDG_CACHE_HOME=/home/agent/.cache" in argv

    mounts = [argv[i + 1] for i, tok in enumerate(argv) if tok == "--mount"]
    assert len(mounts) == 2
    assert f"src={target_profile.resolve()},dst=/home/agent/.hermes/profiles/acme-site" in mounts[0]
    assert f"src={worktree_dir.resolve()},dst=/workspace" in mounts[1]


@pytest.mark.req("SEC-8", "R-26")
@pytest.mark.wp("P2-07")
def test_issue_220_worktree_mirror_mount_pinning_and_env_guard(
    cfg: config_mod.DaemonConfig, tmp_path: Path
) -> None:
    """T-ISSUE-220-05
    Worktree runs mount only the daemon-owned mirror with read-only `config`/`hooks`
    overlays, fail closed on cross-repo pointers or missing overlays, and never let
    forwarded `HERMES_HOME` override the pinned container path (#220).
    """
    from tumnis_daemon import container  # noqa: PLC0415

    profiles_dir = tmp_path / "hermes" / "profiles"
    target_profile = profiles_dir / "acme-site"
    target_profile.mkdir(parents=True)
    worktree_dir = tmp_path / "worktree"
    (worktree_dir / ".tumnis").mkdir(parents=True)
    run_msg = _make_run(profile="acme-site")
    ccfg = container.ContainerConfig(enabled=True, image="tumnis-agent:v1")

    mirror_dir = cfg.state_dir / "repos" / "abc123.git"
    wt_gitdir = mirror_dir / "worktrees" / "wt-1"
    wt_gitdir.mkdir(parents=True)
    (mirror_dir / "config").write_text("[core]\n\tbare = true\n", encoding="utf-8")
    (mirror_dir / "hooks").mkdir()
    (wt_gitdir / "commondir").write_text("../..\n", encoding="utf-8")
    (worktree_dir / ".git").write_text(f"gitdir: {wt_gitdir.resolve()}\n", encoding="utf-8")
    wt_argv, _ = container.build_run_argv(
        ccfg,
        run_msg,
        profile_dir=target_profile,
        workspace_dir=worktree_dir,
        query_relpath=".tumnis/query.txt",
        env={"HERMES_HOME": "/host/should-not-override", "HERMES_MODEL": "ok"},
        state_dir=cfg.state_dir,
        hermes_profiles_dir=profiles_dir,
        token_file=cfg.token_file,
        expected_git_common=mirror_dir,
    )
    wt_mounts = [wt_argv[i + 1] for i, tok in enumerate(wt_argv) if tok == "--mount"]
    assert len(wt_mounts) == 5
    assert f"src={mirror_dir.resolve()},dst={mirror_dir.resolve()}" in wt_mounts[2]
    assert (
        f"src={(mirror_dir / 'config').resolve()},dst={(mirror_dir / 'config').resolve()},readonly"
        in wt_mounts[3]
    )
    assert (
        f"src={(mirror_dir / 'hooks').resolve()},dst={(mirror_dir / 'hooks').resolve()},readonly"
        in wt_mounts[4]
    )
    env_flags = [wt_argv[i + 1] for i, tok in enumerate(wt_argv) if tok == "-e"]
    assert "HERMES_HOME=/home/agent/.hermes" in env_flags
    assert "HERMES_HOME" not in env_flags
    assert "HERMES_MODEL" in env_flags

    other_mirror = cfg.state_dir / "repos" / "other.git"
    other_wt = other_mirror / "worktrees" / "wt-2"
    other_wt.mkdir(parents=True)
    (other_mirror / "config").write_text("", encoding="utf-8")
    (other_mirror / "hooks").mkdir()
    (other_wt / "commondir").write_text("../..\n", encoding="utf-8")
    (worktree_dir / ".git").write_text(f"gitdir: {other_wt.resolve()}\n", encoding="utf-8")
    with pytest.raises(container.ContainerIsolationError, match="expected mirror"):
        container.build_run_argv(
            ccfg,
            run_msg,
            profile_dir=target_profile,
            workspace_dir=worktree_dir,
            query_relpath=".tumnis/query.txt",
            env={},
            state_dir=cfg.state_dir,
            hermes_profiles_dir=profiles_dir,
            token_file=cfg.token_file,
            expected_git_common=mirror_dir,
        )

    (mirror_dir / "hooks").rmdir()
    (worktree_dir / ".git").write_text(f"gitdir: {wt_gitdir.resolve()}\n", encoding="utf-8")
    with pytest.raises(container.ContainerIsolationError, match="protected path"):
        container.build_run_argv(
            ccfg,
            run_msg,
            profile_dir=target_profile,
            workspace_dir=worktree_dir,
            query_relpath=".tumnis/query.txt",
            env={},
            state_dir=cfg.state_dir,
            hermes_profiles_dir=profiles_dir,
            token_file=cfg.token_file,
            expected_git_common=mirror_dir,
        )


@pytest.mark.req("SEC-8", "R-26")
@pytest.mark.wp("P2-07")
def test_issue_220_container_rejects_sensitive_mounts_and_host_network(
    cfg: config_mod.DaemonConfig, tmp_path: Path
) -> None:
    """T-ISSUE-220-02
    `build_run_argv` fails closed on empty image, host networking, or any mount targeting
    the parent `profiles/` dir, `state_dir`, `archives`, `token_file`, or `/etc/tumnis`.
    """
    from tumnis_daemon import container  # noqa: PLC0415

    profiles_dir = tmp_path / "hermes" / "profiles"
    target_profile = profiles_dir / "acme-site"
    target_profile.mkdir(parents=True)
    run_msg = _make_run(profile="acme-site")

    bad_no_image = container.ContainerConfig(enabled=True, image="")
    with pytest.raises(container.ContainerIsolationError):
        container.build_run_argv(
            bad_no_image,
            run_msg,
            profile_dir=target_profile,
            workspace_dir=tmp_path / "ws",
            query_relpath="query.txt",
            env={},
            state_dir=cfg.state_dir,
            hermes_profiles_dir=profiles_dir,
            token_file=cfg.token_file,
        )

    bad_host_net = container.ContainerConfig(enabled=True, image="tumnis-agent:v1", network="host")
    with pytest.raises(container.ContainerIsolationError):
        container.build_run_argv(
            bad_host_net,
            run_msg,
            profile_dir=target_profile,
            workspace_dir=tmp_path / "ws",
            query_relpath="query.txt",
            env={},
            state_dir=cfg.state_dir,
            hermes_profiles_dir=profiles_dir,
            token_file=cfg.token_file,
        )

    good_cfg = container.ContainerConfig(enabled=True, image="tumnis-agent:v1")
    for forbidden_ws in (
        cfg.state_dir,
        cfg.state_dir / "archives",
        cfg.token_file,
        profiles_dir,
    ):
        with pytest.raises(container.ContainerIsolationError):
            container.build_run_argv(
                good_cfg,
                run_msg,
                profile_dir=target_profile,
                workspace_dir=forbidden_ws,
                query_relpath="query.txt",
                env={},
                state_dir=cfg.state_dir,
                hermes_profiles_dir=profiles_dir,
                token_file=cfg.token_file,
            )


@pytest.mark.req("SEC-8", "R-26")
@pytest.mark.wp("P2-07")
async def test_issue_220_execute_runs_through_container_runtime_and_cleans_up(
    cfg: config_mod.DaemonConfig, tmp_path: Path
) -> None:
    """T-ISSUE-220-03
    With `container.enabled = True`, `runner.execute` launches the configured container
    runtime, passes `TUMNIS_TOKEN` via env (not argv), parses streamed JSONL output, and
    invokes `<runtime> rm -f <container_name>` in cleanup.
    """
    from tumnis_daemon import container  # noqa: PLC0415

    profiles_dir = tmp_path / "hermes" / "profiles"
    (profiles_dir / "acme-site").mkdir(parents=True)
    log_file = tmp_path / "runtime_calls.jsonl"
    fake_runtime = tmp_path / "fake-docker"
    fake_runtime.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "rec = {'argv': sys.argv[1:], 'token': os.environ.get('TUMNIS_TOKEN')}\n"
        f"with open({str(log_file)!r}, 'a', encoding='utf-8') as f:\n"
        "    f.write(json.dumps(rec) + '\\n')\n"
        "if len(sys.argv) > 1 and sys.argv[1] == 'run':\n"
        "    out = json.dumps({'outcome': 'done', 'summary': 'isolated ok'})\n"
        "    print(json.dumps({'type': 'result', 'text': out}), flush=True)\n",
        encoding="utf-8",
    )
    fake_runtime.chmod(stat.S_IRWXU)

    token_val = "tmn_task_tok_isolated_99"  # noqa: S105
    run_msg = _make_run(profile="acme-site").model_copy(
        update={"packet": {"prompt_text": "hello", "callback": {"task_token": token_val}}}
    )
    local_cfg = dataclasses.replace(
        cfg,
        hermes_profiles_dir=profiles_dir,
        container=container.ContainerConfig(
            enabled=True,
            runtime=str(fake_runtime),
            image="tumnis-agent:v1",
        ),
    )

    result = await asyncio.wait_for(runner.execute(run_msg, local_cfg), timeout=5.0)
    assert result.status == "succeeded"
    assert result.output_json == {"outcome": "done", "summary": "isolated ok"}

    calls = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
    assert len(calls) == 2
    run_call, rm_call = calls
    assert run_call["argv"][0] == "run"
    assert "--cap-drop=ALL" in run_call["argv"]
    assert token_val not in " ".join(run_call["argv"])
    assert run_call["token"] == token_val
    assert rm_call["argv"] == ["rm", "-f", f"tumnis-run-{run_msg.run_id}"]


@pytest.mark.req("SEC-8", "SEC-7", "R-26")
@pytest.mark.wp("P2-07")
def test_issue_220_systemd_load_credential_and_no_docker_in_template_mcp(
    cfg: config_mod.DaemonConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-ISSUE-220-04
    `tumnis-daemon.service` uses `LoadCredential=runner-token:/etc/tumnis/runner.token`,
    `DaemonConfig.read_token()` honors `CREDENTIALS_DIRECTORY/runner-token`, and
    `profiles/project-template/config.yaml` does not invoke `docker` for GitHub MCP.
    """
    unit_text = (REPO / "daemon/systemd/tumnis-daemon.service").read_text(encoding="utf-8")
    assert "LoadCredential=runner-token:/etc/tumnis/runner.token" in unit_text

    cred_dir = tmp_path / "creds"
    cred_dir.mkdir()
    (cred_dir / "runner-token").write_text("cred-token-value\n", encoding="utf-8")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(cred_dir))
    assert cfg.read_token() == "cred-token-value"
    assert os.access(REPO / "daemon/scripts/tumnis-github-mcp", os.X_OK)

    tpl_cfg = (REPO / "profiles/project-template/config.yaml").read_text(encoding="utf-8")
    assert "command: docker" not in tpl_cfg
    assert "command: tumnis-github-mcp" in tpl_cfg

    # `[container]` fails fast at load_config() time on missing image or unknown keys,
    # while configs omitting `[container]` keep backwards-compatible local execution.
    toml_path = tmp_path / "daemon.toml"
    toml_path.write_text(
        'server_url = "wss://tumnis.example"\n'
        'runner_name = "r1"\n'
        'token_file = "/etc/tumnis/runner.token"\n'
        'state_dir = "/var/lib/tumnis-daemon"\n',
        encoding="utf-8",
    )
    loaded = config_mod.load_config(toml_path)
    assert loaded.container.enabled is False

    enabled_no_image = tmp_path / "no_image.toml"
    enabled_no_image.write_text(
        toml_path.read_text(encoding="utf-8") + "\n[container]\nenabled = true\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="image"):
        config_mod.load_config(enabled_no_image)

    bad_toml = tmp_path / "bad.toml"
    bad_toml.write_text(
        toml_path.read_text(encoding="utf-8") + "\n[container]\nenabld = false\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unknown"):
        config_mod.load_config(bad_toml)
