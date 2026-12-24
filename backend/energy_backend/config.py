"""Backend configuration and secrets (docs/PROJECT.md).

File: ~/.config/energy-monitor/config.toml (template: backend/config.example.toml),
mode 600. The path can be changed with the ENERGY_MONITOR_CONFIG variable.

History cache: ~/.local/share/energy-monitor/history.sqlite3 (ENERGY_MONITOR_CACHE variable).

The LEDVANCE/Tuya account password is not in the file: first the keyring (Secret Service,
handled by KWallet on KDE), as a fallback the LEDVANCE_PASSWORD variable (docs/TUYA_API.md §4).

Diagnostics:
    python -m energy_backend.config check
    python -m energy_backend.config set-password
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

APP_NAME = "energy-monitor"
KEYRING_SERVICE = APP_NAME
ENV_CONFIG_PATH = "ENERGY_MONITOR_CONFIG"
ENV_PASSWORD = "LEDVANCE_PASSWORD"
ENV_CACHE_PATH = "ENERGY_MONITOR_CACHE"

_PLACEHOLDER_PREFIX = "ENTER_YOUR"
_PLACEHOLDER_VALUES = {"your@email"}
_LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}


class ConfigError(Exception):
    """Configuration error; the message is meant for the user."""


@dataclass(frozen=True)
class DeviceConfig:
    dev_id: str
    ip: str | None = None
    # Secret: excluded from repr(), so it will not leak into logs.
    local_key: str | None = field(default=None, repr=False)
    protocol_version: str = "3.3"


@dataclass(frozen=True)
class CloudConfig:
    username: str
    country_code: int = 48
    request_pause_seconds: float = 2.0
    rate_limit_backoff_seconds: float = 60.0
    refresh_current_month_minutes: float = 45.0


@dataclass(frozen=True)
class LiveConfig:
    poll_interval_seconds: float = 5.0
    buffer_minutes: float = 15.0


@dataclass(frozen=True)
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8787


@dataclass(frozen=True)
class Config:
    device: DeviceConfig
    cloud: CloudConfig
    live: LiveConfig = field(default_factory=LiveConfig)
    server: ServerConfig = field(default_factory=ServerConfig)

    def require_local(self) -> tuple[str, str]:
        """(ip, local_key) needed for live readings; error when missing."""
        missing = [name for name, value in (("ip", self.device.ip), ("local_key", self.device.local_key)) if not value]
        if missing:
            raise ConfigError("Live readings require the keys in [device]: " + ", ".join(missing))
        return self.device.ip, self.device.local_key  # type: ignore[return-value]


# --------------------------------------------------------------------------
# Parsing

_SECTIONS: dict[str, set[str]] = {
    "device": {"dev_id", "ip", "local_key", "protocol_version"},
    "cloud": {
        "username",
        "country_code",
        "request_pause_seconds",
        "rate_limit_backoff_seconds",
        "refresh_current_month_minutes",
    },
    "live": {"poll_interval_seconds", "buffer_minutes"},
    "server": {"host", "port"},
}
_REQUIRED = object()


def _missing(section: str, key: str) -> ConfigError:
    return ConfigError(f"Missing required key [{section}] {key}")


def _text(table: Mapping[str, Any], section: str, key: str, default: Any) -> Any:
    if key not in table:
        if default is _REQUIRED:
            raise _missing(section, key)
        return default
    value = table[key]
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"[{section}] {key} must be non-empty text")
    value = value.strip()
    if value.startswith(_PLACEHOLDER_PREFIX) or value in _PLACEHOLDER_VALUES:
        raise ConfigError(f"[{section}] {key} still has the placeholder value; enter your own")
    return value


def _number(table: Mapping[str, Any], section: str, key: str, default: float) -> float:
    if key not in table:
        return default
    value = table[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ConfigError(f"[{section}] {key} must be a number greater than zero")
    return float(value)


def _integer(table: Mapping[str, Any], section: str, key: str, default: int, *, lo: int, hi: int) -> int:
    if key not in table:
        return default
    value = table[key]
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise ConfigError(f"[{section}] {key} must be an integer in the range {lo}-{hi}")
    return value


# Values shipped in backend/config.example.toml that mean "not filled in yet".
TEMPLATE_PLACEHOLDERS = frozenset({"ENTER_YOUR_DEV_ID", "ENTER_YOUR_LOCAL_KEY", "your@email"})


def is_configured(config: Config) -> bool:
    """True when the plug and account are actually filled in (not the template).

    The widget uses this (via `/health`) to show a first-run "configure me"
    state instead of connection errors. The password is deliberately not
    part of the check — reading the keyring on every health poll would be
    wasteful and can block on a locked wallet.
    """
    return bool(
        config.device.dev_id.strip()
        and config.device.dev_id not in TEMPLATE_PLACEHOLDERS
        and config.device.local_key
        and config.device.local_key not in TEMPLATE_PLACEHOLDERS
        and config.cloud.username.strip()
        and config.cloud.username not in TEMPLATE_PLACEHOLDERS
    )


def parse_config(data: Mapping[str, Any]) -> Config:
    """Validates already-loaded TOML data and returns a Config object."""
    unknown = set(data) - set(_SECTIONS)
    if unknown:
        raise ConfigError("Unknown sections: " + ", ".join(sorted(unknown)))

    tables: dict[str, Mapping[str, Any]] = {}
    for name, allowed in _SECTIONS.items():
        table = data.get(name, {})
        if not isinstance(table, Mapping):
            raise ConfigError(f"[{name}] must be a table")
        extra = set(table) - allowed
        if extra:
            raise ConfigError(f"Unknown keys in [{name}]: " + ", ".join(sorted(extra)))
        tables[name] = table

    dev, cloud, live, srv = tables["device"], tables["cloud"], tables["live"], tables["server"]

    protocol_version = _text(dev, "device", "protocol_version", "3.3")
    try:
        version_number = float(protocol_version)
    except ValueError:
        version_number = 0.0
    if version_number <= 0:
        raise ConfigError('[device] protocol_version must be a positive number (e.g. "3.3")')

    device = DeviceConfig(
        dev_id=_text(dev, "device", "dev_id", _REQUIRED),
        ip=_text(dev, "device", "ip", None),
        local_key=_text(dev, "device", "local_key", None),
        protocol_version=protocol_version,
    )
    cloud_cfg = CloudConfig(
        username=_text(cloud, "cloud", "username", _REQUIRED),
        country_code=_integer(cloud, "cloud", "country_code", 48, lo=1, hi=999),
        request_pause_seconds=_number(cloud, "cloud", "request_pause_seconds", 2.0),
        rate_limit_backoff_seconds=_number(cloud, "cloud", "rate_limit_backoff_seconds", 60.0),
        refresh_current_month_minutes=_number(cloud, "cloud", "refresh_current_month_minutes", 45.0),
    )
    live_cfg = LiveConfig(
        poll_interval_seconds=_number(live, "live", "poll_interval_seconds", 5.0),
        buffer_minutes=_number(live, "live", "buffer_minutes", 15.0),
    )
    host = _text(srv, "server", "host", "127.0.0.1")
    if host not in _LOCAL_HOSTS:
        raise ConfigError("[server] host must be a local address (127.0.0.1, ::1 or localhost); the backend should not listen on the network")
    server_cfg = ServerConfig(host=host, port=_integer(srv, "server", "port", 8787, lo=1, hi=65535))
    return Config(device=device, cloud=cloud_cfg, live=live_cfg, server=server_cfg)


# --------------------------------------------------------------------------
# Configuration file


def default_config_path(environ: Mapping[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    override = env.get(ENV_CONFIG_PATH)
    if override:
        return Path(override).expanduser()
    base = env.get("XDG_CONFIG_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".config"
    return root / APP_NAME / "config.toml"


def default_cache_path(environ: Mapping[str, str] | None = None) -> Path:
    """History cache file: ~/.local/share/energy-monitor/history.sqlite3 (XDG_DATA_HOME)."""
    env = os.environ if environ is None else environ
    override = env.get(ENV_CACHE_PATH)
    if override:
        return Path(override).expanduser()
    base = env.get("XDG_DATA_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".local" / "share"
    return root / APP_NAME / "history.sqlite3"


def _check_permissions(path: Path) -> None:
    if os.name != "posix":
        return
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise ConfigError(f"File {path} has overly broad permissions ({mode:03o}) and contains secrets. Set: chmod 600 {path}")


def load_config(
    path: str | os.PathLike[str] | None = None,
    *,
    strict_permissions: bool = True,
    environ: Mapping[str, str] | None = None,
) -> Config:
    """Loads the TOML file, checks its permissions and validates its contents."""
    resolved = Path(path).expanduser() if path else default_config_path(environ)
    if not resolved.is_file():
        raise ConfigError(f"Missing configuration file: {resolved}. Copy backend/config.example.toml there and fill it in.")
    if strict_permissions:
        _check_permissions(resolved)
    try:
        with resolved.open("rb") as fh:
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"TOML syntax error in {resolved}: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"Cannot read {resolved}: {exc}") from exc
    return parse_config(data)


# --------------------------------------------------------------------------
# Updating the file (widget and installer): only non-secret keys
# --------------------------------------------------------------------------


def _patch_toml_value(lines: list[str], section: str, key: str, rendered: str) -> None:
    """Replaces a key's value in a section, preserving the rest of the file (comments)."""
    key_re = re.compile(rf"^(\s*{re.escape(key)}\s*=\s*)(\"[^\"]*\"|'[^']*'|[^\s#\n]+)")
    section_re = re.compile(r"^\s*\[([A-Za-z0-9_-]+)\]")
    current = None
    header_at = None
    for i, line in enumerate(lines):
        header = section_re.match(line)
        if header:
            current = header.group(1)
            if current == section:
                header_at = i
            continue
        if current == section:
            new_line, count = key_re.subn(rf"\g<1>{rendered}", line, count=1)
            if count:
                lines[i] = new_line
                return
    new_line = f"{key} = {rendered}\n"
    if header_at is not None:
        lines.insert(header_at + 1, new_line)
    else:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines.extend([f"[{section}]\n", new_line])


def update_config_file(
    path: str | os.PathLike[str],
    *,
    ip: str | None = None,
    username: str | None = None,
    country_code: int | None = None,
    local_key: str | None = None,
    dev_id: str | None = None,
    protocol_version: str | None = None,
) -> dict[str, Any]:
    """Updates selected keys in the TOML file, preserving comments and file permissions.

    Returns a dict of the values actually written. The cloud password is
    deliberately absent here: it goes only to the keyring. `local_key` can be
    set through POST /config (needed to finish the first-run setup from the
    widget settings) but is never returned by any endpoint.
    """
    resolved = Path(path).expanduser()
    if not resolved.is_file():
        raise ConfigError(f"Missing configuration file: {resolved}")
    plan: list[tuple[str, str, str, str, Any]] = []
    if ip is not None:
        plan.append(("device", "ip", json.dumps(ip, ensure_ascii=False), "ip", ip))
    if country_code is not None:
        if isinstance(country_code, bool) or not isinstance(country_code, int) or not 1 <= country_code <= 999:
            raise ConfigError("[cloud] country_code must be an integer in the range 1-999")
        plan.append(("cloud", "country_code", str(country_code), "country_code", country_code))
    if username is not None:
        plan.append(("cloud", "username", json.dumps(username, ensure_ascii=False), "username", username))
    if local_key is not None:
        plan.append(("device", "local_key", json.dumps(local_key, ensure_ascii=False), "local_key", local_key))
    if dev_id is not None:
        plan.append(("device", "dev_id", json.dumps(dev_id, ensure_ascii=False), "dev_id", dev_id))
    if protocol_version is not None:
        try:
            version_number = float(protocol_version)
        except (TypeError, ValueError):
            version_number = 0.0
        if version_number <= 0:
            raise ConfigError('[device] protocol_version must be a positive number (e.g. "3.3")')
        plan.append(("device", "protocol_version", json.dumps(str(protocol_version), ensure_ascii=False), "protocol_version", str(protocol_version)))
    lines = resolved.read_text(encoding="utf-8").splitlines(keepends=True)
    applied: dict[str, Any] = {}
    for section, key, rendered, out_key, value in plan:
        _patch_toml_value(lines, section, key, rendered)
        applied[out_key] = value
    resolved.write_text("".join(lines), encoding="utf-8")
    return applied


def read_public_config(path: str | os.PathLike[str]) -> dict[str, str | None]:
    """Socket address and login from the configuration file (no secrets)."""
    resolved = Path(path).expanduser()
    if not resolved.is_file():
        return {"ip": None, "username": None, "dev_id": None}
    try:
        with resolved.open("rb") as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return {"ip": None, "username": None, "dev_id": None}
    device = data.get("device") if isinstance(data.get("device"), dict) else {}
    cloud = data.get("cloud") if isinstance(data.get("cloud"), dict) else {}
    ip = device.get("ip")
    username = cloud.get("username")
    dev_id = device.get("dev_id")
    return {
        "ip": ip if isinstance(ip, str) else None,
        "username": username if isinstance(username, str) else None,
        # The device id is not a secret (the local_key next to it is, and is
        # never returned here).
        "dev_id": dev_id if isinstance(dev_id, str) else None,
    }


# --------------------------------------------------------------------------
# Password

_AUTO = object()


def _import_keyring() -> Any:
    try:
        import keyring
    except ImportError:
        return None
    return keyring


def _lookup_password(username: str, keyring_module: Any, environ: Mapping[str, str]) -> tuple[str, str] | None:
    kr = _import_keyring() if keyring_module is _AUTO else keyring_module
    if kr is not None:
        try:
            value = kr.get_password(KEYRING_SERVICE, username)
        except Exception:  # a missing working keyring backend is not a critical error
            value = None
        if value:
            return value, "keyring"
    value = environ.get(ENV_PASSWORD)
    if value:
        return value, "environment variable"
    return None


def get_password(
    username: str,
    *,
    keyring_module: Any = _AUTO,
    environ: Mapping[str, str] | None = None,
) -> str:
    """Password from the keyring, or from the LEDVANCE_PASSWORD variable if not there."""
    env = os.environ if environ is None else environ
    found = _lookup_password(username, keyring_module, env)
    if found is None:
        raise ConfigError(f"Password not found. Store it in the keyring (python -m energy_backend.config set-password) or set the {ENV_PASSWORD} variable.")
    return found[0]


def password_source(
    username: str,
    *,
    keyring_module: Any = _AUTO,
    environ: Mapping[str, str] | None = None,
) -> str | None:
    """Where the password comes from ("keyring" / "environment variable"), or None."""
    env = os.environ if environ is None else environ
    found = _lookup_password(username, keyring_module, env)
    return found[1] if found else None


def store_password(username: str, password: str, *, keyring_module: Any = _AUTO) -> None:
    kr = _import_keyring() if keyring_module is _AUTO else keyring_module
    if kr is None:
        raise ConfigError("Missing keyring library (pip install keyring).")
    try:
        kr.set_password(KEYRING_SERVICE, username, password)
    except Exception as exc:
        raise ConfigError(f"Failed to store the password in the keyring: {exc}") from exc


# --------------------------------------------------------------------------
# Command-line diagnostics


def _cli(argv: list[str] | None = None) -> int:
    import argparse
    import getpass

    parser = argparse.ArgumentParser(
        prog="python -m energy_backend.config",
        description="Backend configuration diagnostics.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("check", "check the configuration file and show a safe summary"),
        ("set-password", "store the LEDVANCE password in the keyring (KWallet)"),
    ):
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("--config", help="path to config.toml")
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
        if args.command == "check":
            source = password_source(config.cloud.username)
            print("Configuration OK.")
            print(f"  server:    {config.server.host}:{config.server.port}")
            print(f"  socket:  ip={config.device.ip or 'missing'}, local_key={'set' if config.device.local_key else 'missing'}")
            print(f"  cloud:    account {config.cloud.username}, country {config.cloud.country_code}")
            print(f"  password:     {source or 'MISSING (neither keyring nor environment variable)'}")
            return 0
        password = getpass.getpass(f"LEDVANCE password for {config.cloud.username}: ")
        if not password:
            raise ConfigError("Empty password, nothing stored.")
        store_password(config.cloud.username, password)
        print("Password stored in the keyring.")
        return 0
    except ConfigError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(_cli())
