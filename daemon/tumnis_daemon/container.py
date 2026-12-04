"""Isolated container execution for Hermes agent runs (#220, SEC-8, R-26).

`tumnis-daemon` stays a single host service managing WebSocket transport, SQLite outbox,
git mirror/worktree prep, and run lifecycle, while launching each Hermes execution inside
a separate hardened container that mounts ONLY:

1. The single target profile directory (`<hermes_profiles_dir>/<profile>`)
2. The single active worktree (or per-run query directory when `workdir_policy == "none"`)

The container never sees `/etc/tumnis`, `runner.token`, `/var/lib/tumnis-daemon/state.db`,
`archives/*.tar.zst`, other profiles (such as `tumnis-master`), or `/var/run/docker.sock`.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from tumnis_daemon.protocol import NAME_RE, SKILL_RE, Run

CONTAINER_HOME: Final = "/home/agent"
CONTAINER_HERMES_HOME: Final = f"{CONTAINER_HOME}/.hermes"
CONTAINER_WORKDIR: Final = "/workspace"

DEFAULT_MEMORY_LIMIT: Final = "2g"
DEFAULT_CPUS: Final = "2.0"
DEFAULT_PIDS_LIMIT: Final = 256
DEFAULT_TMPFS_SIZE: Final = "512m"

ALLOWED_RUNTIMES: Final = frozenset({"docker", "podman"})
_IMAGE_RE: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,255}$")
_LIMIT_RE: Final = re.compile(r"^[0-9]+(?:\.[0-9]+)?[kKmMgG]?$")
_CONTAINER_NAME_PREFIX: Final = "tumnis-run-"
_FORBIDDEN_HOST_PATHS: Final = (
    Path("/etc/tumnis"),
    Path("/var/run/docker.sock"),
    Path("/run/docker.sock"),
)


class ContainerIsolationError(ValueError):
    """Configuration or mount boundary violated container isolation invariants."""


@dataclass(frozen=True)
class ContainerConfig:
    """Per-run container isolation settings (`[container]` in `daemon.toml`)."""

    enabled: bool = False
    runtime: str = "docker"
    image: str = ""
    hermes_bin: str = "hermes"
    user: str | None = None  # defaults to `<os.getuid()>:<os.getgid()>` so 0700 mounts match
    memory_limit: str = DEFAULT_MEMORY_LIMIT
    cpus: str = DEFAULT_CPUS
    pids_limit: int = DEFAULT_PIDS_LIMIT
    read_only_rootfs: bool = True
    tmpfs_size: str = DEFAULT_TMPFS_SIZE
    network: str | None = None


def container_name_for(run_id: object) -> str:
    """Deterministic container name for one run so cancel/timeout/shutdown can stop it."""
    raw = re.sub(r"[^A-Za-z0-9_.-]", "-", str(run_id))
    return f"{_CONTAINER_NAME_PREFIX}{raw}"


def validate_config(cfg: ContainerConfig) -> None:
    if not cfg.enabled:
        raise ContainerIsolationError("container isolation is not enabled")
    runtime_name = Path(cfg.runtime).name
    if not cfg.runtime or (
        cfg.runtime not in ALLOWED_RUNTIMES
        and not (Path(cfg.runtime).is_absolute() and runtime_name)
    ):
        raise ContainerIsolationError(f"unsupported container runtime: {cfg.runtime!r}")
    if not cfg.image or not _IMAGE_RE.fullmatch(cfg.image):
        raise ContainerIsolationError("container.image must be a valid image reference")
    if cfg.pids_limit < 1:
        raise ContainerIsolationError("container.pids_limit must be positive")
    if not _LIMIT_RE.fullmatch(cfg.memory_limit):
        raise ContainerIsolationError(f"invalid memory_limit: {cfg.memory_limit!r}")
    if not _LIMIT_RE.fullmatch(cfg.cpus):
        raise ContainerIsolationError(f"invalid cpus: {cfg.cpus!r}")
    if not _LIMIT_RE.fullmatch(cfg.tmpfs_size):
        raise ContainerIsolationError(f"invalid tmpfs_size: {cfg.tmpfs_size!r}")
    if cfg.network == "host":
        raise ContainerIsolationError("host networking is forbidden for agent containers")


_validate_config = validate_config


def _resolve_worktree_git_mount(
    workspace_dir: Path,
    *,
    state_dir: Path,
    hermes_profiles_dir: Path,
    token_file: Path,
    expected_git_common: Path | None = None,
) -> Path | None:
    """When `workspace_dir` is a git worktree whose `.git` file points to a mirror gitdir
    outside the workspace, return that repository's common git directory only when it matches
    the daemon-owned `expected_git_common` under `state_dir/repos`, preventing cross-repo
    mirror mounts or arbitrary host mounts (#220)."""
    dot_git = workspace_dir / ".git"
    if not dot_git.is_file():
        return None
    try:
        first_line = dot_git.read_text(encoding="utf-8").splitlines()[0].strip()
    except (OSError, IndexError):
        return None
    if not first_line.startswith("gitdir:"):
        return None
    raw_gitdir = first_line.removeprefix("gitdir:").strip()
    if not raw_gitdir:
        return None
    gitdir = Path(raw_gitdir)
    if not gitdir.is_absolute():
        gitdir = workspace_dir / gitdir
    gitdir = gitdir.resolve()
    common = gitdir
    commondir_file = gitdir / "commondir"
    if commondir_file.is_file():
        try:
            rel_common = commondir_file.read_text(encoding="utf-8").strip()
        except OSError:
            rel_common = ""
        if rel_common:
            common = (gitdir / rel_common).resolve()
    if common == workspace_dir or common.is_relative_to(workspace_dir):
        return None
    if expected_git_common is None:
        raise ContainerIsolationError(
            f"refused unexpected external git mount without daemon-owned mirror: {common}"
        )
    expected = expected_git_common.resolve()
    repos_root = (state_dir / "repos").resolve()
    if common == repos_root or not common.is_relative_to(repos_root) or common != expected:
        raise ContainerIsolationError(f"refused git mount not matching expected mirror: {common}")
    return _assert_safe_mount(
        common,
        state_dir=state_dir,
        hermes_profiles_dir=hermes_profiles_dir,
        token_file=token_file,
    )


def _tmpfs_ownership(run_user: str) -> str:
    uid, sep, gid = run_user.partition(":")
    if sep and uid.isdigit() and gid.isdigit():
        return f",uid={uid},gid={gid}"
    return ""


def _assert_safe_mount(
    host_path: Path,
    *,
    state_dir: Path,
    hermes_profiles_dir: Path,
    token_file: Path,
) -> Path:
    resolved = host_path.resolve()
    state_root = state_dir.resolve()
    profiles_root = hermes_profiles_dir.resolve()
    token_path = token_file.resolve()
    forbidden_exact = (
        *(p.resolve() for p in _FORBIDDEN_HOST_PATHS),
        token_path,
        token_path.parent,
        (state_dir / "state.db").resolve(),
        (state_dir / "archives").resolve(),
        state_root,
        profiles_root,
    )
    for bad in forbidden_exact:
        if resolved == bad:
            raise ContainerIsolationError(f"refused forbidden container mount: {resolved}")
    # Also refuse any ancestor of sensitive paths (`/`, `/var/lib`, `$HOME`, ...) so a
    # compromised `.git`/`commondir` pointer can never mount a parent containing secrets.
    for sensitive in (
        *(p.resolve() for p in _FORBIDDEN_HOST_PATHS),
        token_path,
        (state_dir / "state.db").resolve(),
        (state_dir / "archives").resolve(),
        state_root,
        profiles_root,
    ):
        if sensitive.is_relative_to(resolved):
            raise ContainerIsolationError(f"refused ancestor of sensitive mount: {resolved}")
        if sensitive not in (state_root, profiles_root) and resolved.is_relative_to(sensitive):
            raise ContainerIsolationError(f"refused sensitive container mount: {resolved}")
    return resolved


def _append_git_mounts(argv: list[str], git_common: Path | None) -> None:
    if git_common is None:
        return
    argv.extend(["--mount", f"type=bind,src={git_common},dst={git_common}"])
    # Protect mirror `config` and `hooks` with read-only overlays so a compromised
    # agent cannot plant git hooks or `core.fsmonitor`/`core.sshCommand` on the host.
    # Fail closed if either protected path is absent so the container can never create it.
    for protected in ("config", "hooks"):
        target = git_common / protected
        if not target.exists():
            raise ContainerIsolationError(f"mirror is missing protected path: {target}")
        argv.extend(["--mount", f"type=bind,src={target},dst={target},readonly"])


def build_run_argv(
    container_cfg: ContainerConfig,
    msg: Run,
    *,
    profile_dir: Path,
    workspace_dir: Path,
    query_relpath: str,
    env: Mapping[str, str],
    state_dir: Path,
    hermes_profiles_dir: Path,
    token_file: Path,
    hermes_bin: str = "hermes",
    expected_git_common: Path | None = None,
) -> tuple[list[str], str]:
    """Build hardened `<runtime> run` argv isolating one Hermes run to its profile and
    workspace only. Secret values (like `TUMNIS_TOKEN`) are passed by env var name (`-e VAR`),
    never embedded in argv so they never appear in process listings or container inspect."""
    _validate_config(container_cfg)
    if not re.fullmatch(NAME_RE, msg.profile):
        raise ContainerIsolationError("invalid profile name")
    if not re.fullmatch(SKILL_RE, msg.skill):
        raise ContainerIsolationError("invalid skill name")
    if query_relpath.startswith("/") or ".." in Path(query_relpath).parts:
        raise ContainerIsolationError("query_relpath must stay inside workspace")

    safe_profile = _assert_safe_mount(
        profile_dir,
        state_dir=state_dir,
        hermes_profiles_dir=hermes_profiles_dir,
        token_file=token_file,
    )
    safe_workspace = _assert_safe_mount(
        workspace_dir,
        state_dir=state_dir,
        hermes_profiles_dir=hermes_profiles_dir,
        token_file=token_file,
    )
    if not safe_profile.is_relative_to(hermes_profiles_dir.resolve()):
        raise ContainerIsolationError("profile mount must sit under hermes_profiles_dir")

    cname = container_name_for(msg.run_id)
    run_user = container_cfg.user or f"{os.getuid()}:{os.getgid()}"
    argv: list[str] = [
        container_cfg.runtime,
        "run",
        "--rm",
        "--init",
        "--name",
        cname,
        "--user",
        run_user,
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        f"--pids-limit={container_cfg.pids_limit}",
        f"--memory={container_cfg.memory_limit}",
        f"--cpus={container_cfg.cpus}",
    ]
    if container_cfg.read_only_rootfs:
        owner = _tmpfs_ownership(run_user)
        argv.extend(
            [
                "--read-only",
                "--tmpfs",
                f"/tmp:rw,noexec,nosuid,size={container_cfg.tmpfs_size}",  # noqa: S108
                "--tmpfs",
                f"{CONTAINER_HOME}/.cache:rw,nosuid,nodev,mode=0700{owner},size={container_cfg.tmpfs_size}",
                "--tmpfs",
                f"{CONTAINER_HOME}/.config:rw,noexec,nosuid,nodev,mode=0700{owner},size=64m",
            ]
        )
    if container_cfg.network:
        if container_cfg.network == "host":
            raise ContainerIsolationError("host networking is forbidden for agent containers")
        argv.extend(["--network", container_cfg.network])

    git_common = _resolve_worktree_git_mount(
        safe_workspace,
        state_dir=state_dir,
        hermes_profiles_dir=hermes_profiles_dir,
        token_file=token_file,
        expected_git_common=expected_git_common,
    )

    container_profile = f"{CONTAINER_HERMES_HOME}/profiles/{msg.profile}"
    argv.extend(
        [
            "--mount",
            f"type=bind,src={safe_profile},dst={container_profile}",
            "--mount",
            f"type=bind,src={safe_workspace},dst={CONTAINER_WORKDIR}",
        ]
    )
    _append_git_mounts(argv, git_common)
    argv.extend(
        [
            "--workdir",
            CONTAINER_WORKDIR,
            "-e",
            f"HOME={CONTAINER_HOME}",
            "-e",
            f"HERMES_HOME={CONTAINER_HERMES_HOME}",
            "-e",
            f"XDG_CACHE_HOME={CONTAINER_HOME}/.cache",
            "-e",
            f"XDG_CONFIG_HOME={CONTAINER_HOME}/.config",
        ]
    )
    # Forward only TUMNIS_TOKEN and non-pinned HERMES_* by name (values live in subprocess env).
    pinned_env = {"HERMES_HOME"}
    for key in sorted(env):
        if key in pinned_env:
            continue
        if key == "TUMNIS_TOKEN" or key.startswith("HERMES_"):
            argv.extend(["-e", key])

    container_query = f"{CONTAINER_WORKDIR}/{query_relpath}"
    in_container_hermes = container_cfg.hermes_bin or hermes_bin
    argv.extend(
        [
            container_cfg.image,
            in_container_hermes,
            "-p",
            msg.profile,
            "chat",
            "--query-file",
            container_query,
            "-s",
            msg.skill,
            "--format",
            "stream-json",
            "--source",
            "tool",
        ]
    )
    return argv, cname


async def force_remove_container(
    runtime: str, container_name: str, *, timeout_s: float = 10.0
) -> None:
    """Best-effort `rm -f <container_name>` so cancelled or timed-out runs never leave
    orphaned agent containers behind."""
    with contextlib.suppress(OSError, TimeoutError):
        proc = await asyncio.create_subprocess_exec(
            runtime,
            "rm",
            "-f",
            container_name,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), timeout=timeout_s)
