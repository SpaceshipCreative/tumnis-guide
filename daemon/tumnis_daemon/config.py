"""The daemon's configuration (`/etc/tumnis/daemon.toml`, P1-04, P2-07).

```toml
server_url = "wss://tumnis.example.org"   # /ws/runner is appended
runner_name = "homelab-hermes"
token_file = "/etc/tumnis/runner.token"    # the device token, mode 0600; never in the env
state_dir = "/var/lib/tumnis-daemon"
hermes_bin = "hermes"
profiles = ["tumnis-master", "acme-site"]
max_concurrent_runs = 2
# P1-06: provisioning project profiles
template_dir = "/opt/tumnis-daemon/share/profiles/project-template"
hermes_profiles_dir = "/home/tumnis-agent/.hermes/profiles"
profile_env_file = "/etc/tumnis/profile.env"   # copied to each new profile's .env, 0600
# P2-07 (defaults shown)
agent_home = "/home/tumnis-agent"          # a `path` code location must sit under it...
paths_dropin = "/etc/systemd/system/tumnis-daemon.service.d/paths.conf"  # ...or be listed
kill_grace_s = 10.0                        # SIGTERM to SIGKILL on cancel
outbox_max_bytes = 52428800                # 50 MiB; past it, old log lines give way
hermes_home = "/home/tumnis-agent/.hermes"  # P2-10; default: ~/.hermes of the daemon's user
```
"""

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from tumnis_daemon.container import (
    DEFAULT_CPUS,
    DEFAULT_MEMORY_LIMIT,
    DEFAULT_PIDS_LIMIT,
    DEFAULT_TMPFS_SIZE,
    ContainerConfig,
    validate_config,
)

AGENT_HOME: Final = Path("/home/tumnis-agent")  # R-26
PATHS_DROPIN: Final = Path("/etc/systemd/system/tumnis-daemon.service.d/paths.conf")
KILL_GRACE_S: Final = 10.0  # plan default
OUTBOX_MAX_BYTES: Final = 50 * 1024 * 1024  # plan default

TEMPLATE_DIR = Path("/opt/tumnis-daemon/share/profiles/project-template")
PROFILE_ENV_FILE = Path("/etc/tumnis/profile.env")


@dataclass(frozen=True)
class DaemonConfig:
    server_url: str
    runner_name: str
    token_file: Path
    state_dir: Path
    hermes_bin: str = "hermes"
    profiles: tuple[str, ...] = field(default_factory=tuple)
    max_concurrent_runs: int = 2  # plan default
    template_dir: Path = TEMPLATE_DIR  # the project template of this release (P1-06)
    hermes_profiles_dir: Path = field(default_factory=lambda: Path.home() / ".hermes" / "profiles")
    profile_env_file: Path | None = PROFILE_ENV_FILE
    agent_home: Path = AGENT_HOME
    paths_dropin: Path = PATHS_DROPIN
    kill_grace_s: float = KILL_GRACE_S
    outbox_max_bytes: int = OUTBOX_MAX_BYTES
    # Hermes's home; a profile lives in <hermes_home>/profiles/<name> (P2-10's probes)
    hermes_home: Path = field(default_factory=lambda: Path.home() / ".hermes")
    # Test-only escape hatch for offline file:// bare-repo fixtures; never enabled from TOML.
    allow_local_clone_urls: bool = False
    # Per-run container isolation for Hermes executions (#220)
    container: ContainerConfig = field(default_factory=ContainerConfig)

    def read_token(self) -> str:
        """Read the device token from systemd's `CREDENTIALS_DIRECTORY/runner-token` when
        provided via `LoadCredential=`, else from `token_file` (#220)."""
        cred_dir = os.environ.get("CREDENTIALS_DIRECTORY")
        if cred_dir:
            cred = Path(cred_dir) / "runner-token"
            if cred.is_file():
                return cred.read_text(encoding="utf-8").strip()
        return self.token_file.read_text(encoding="utf-8").strip()

    @property
    def bundled_template_version(self) -> str | None:
        """The shipped template's VERSION; None when no template is installed."""
        try:
            return (self.template_dir / "VERSION").read_text(encoding="utf-8").strip() or None
        except OSError:
            return None


_CONTAINER_KEYS: Final = frozenset(
    {
        "enabled",
        "runtime",
        "image",
        "hermes_bin",
        "user",
        "memory_limit",
        "cpus",
        "pids_limit",
        "read_only_rootfs",
        "tmpfs_size",
        "network",
    }
)


def _load_container(raw: Any) -> ContainerConfig:
    """Parse and validate `[container]` from `daemon.toml` (#220).

    When `[container]` is omitted, isolation stays disabled for backwards-compatible
    local/test configs (such as stub-hermes E2E suites); `daemon.toml.example` enables it
    by default for production installs. When `[container]` is present, it must be a table
    with known keys, defaults to `enabled = True`, and fails fast at startup if its image,
    runtime, network, or limits are invalid.
    """
    if raw is None:
        return ContainerConfig(enabled=False)
    if not isinstance(raw, dict):
        raise ValueError("[container] in daemon.toml must be a table")
    unknown = set(raw) - _CONTAINER_KEYS
    if unknown:
        raise ValueError(f"unknown [container] keys in daemon.toml: {sorted(unknown)}")
    network = raw.get("network")
    user = raw.get("user")
    cfg = ContainerConfig(
        enabled=bool(raw.get("enabled", True)),
        runtime=str(raw.get("runtime", "docker")),
        image=str(raw.get("image", "")),
        hermes_bin=str(raw.get("hermes_bin", "hermes")),
        user=None if user is None else str(user),
        memory_limit=str(raw.get("memory_limit", DEFAULT_MEMORY_LIMIT)),
        cpus=str(raw.get("cpus", DEFAULT_CPUS)),
        pids_limit=int(raw.get("pids_limit", DEFAULT_PIDS_LIMIT)),
        read_only_rootfs=bool(raw.get("read_only_rootfs", True)),
        tmpfs_size=str(raw.get("tmpfs_size", DEFAULT_TMPFS_SIZE)),
        network=None if network is None else str(network),
    )
    if cfg.enabled:
        validate_config(cfg)
    return cfg


def load_config(path: Path) -> DaemonConfig:
    data: dict[str, Any] = tomllib.loads(path.read_text(encoding="utf-8"))
    return DaemonConfig(
        server_url=str(data["server_url"]).rstrip("/"),
        runner_name=str(data["runner_name"]),
        token_file=Path(data["token_file"]),
        state_dir=Path(data["state_dir"]),
        hermes_bin=str(data.get("hermes_bin", "hermes")),
        profiles=tuple(str(p) for p in data.get("profiles", ())),
        max_concurrent_runs=int(data.get("max_concurrent_runs", 2)),
        template_dir=Path(data.get("template_dir", TEMPLATE_DIR)),
        hermes_profiles_dir=Path(
            data.get("hermes_profiles_dir", Path.home() / ".hermes" / "profiles")
        ),
        profile_env_file=Path(data.get("profile_env_file", PROFILE_ENV_FILE)),
        agent_home=Path(data.get("agent_home", AGENT_HOME)),
        paths_dropin=Path(data.get("paths_dropin", PATHS_DROPIN)),
        kill_grace_s=float(data.get("kill_grace_s", KILL_GRACE_S)),
        outbox_max_bytes=int(data.get("outbox_max_bytes", OUTBOX_MAX_BYTES)),
        hermes_home=Path(data.get("hermes_home", Path.home() / ".hermes")),
        container=_load_container(data.get("container")),
    )
