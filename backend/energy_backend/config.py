"""Konfiguracja i sekrety backendu (PLAN.md, etap 3).

Plik: ~/.config/energy-monitor/config.toml (wzór: backend/config.example.toml),
prawa 600. Ścieżkę można zmienić zmienną ENERGY_MONITOR_CONFIG.

Cache historii: ~/.local/share/energy-monitor/history.sqlite3 (zmienna ENERGY_MONITOR_CACHE).

Hasła do konta LEDVANCE/Tuya nie ma w pliku: najpierw keyring (Secret Service,
w KDE obsługuje go KWallet), awaryjnie zmienna LEDVANCE_PASSWORD (docs/TUYA_API.md §4).

Diagnostyka:
    python -m energy_backend.config check
    python -m energy_backend.config set-password
"""

from __future__ import annotations

import os
import stat
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

APP_NAME = "energy-monitor"
KEYRING_SERVICE = APP_NAME
ENV_CONFIG_PATH = "ENERGY_MONITOR_CONFIG"
ENV_PASSWORD = "LEDVANCE_PASSWORD"
ENV_CACHE_PATH = "ENERGY_MONITOR_CACHE"

_PLACEHOLDER_PREFIX = "TU_WPISZ"
_PLACEHOLDER_VALUES = {"twoj@email"}
_LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}


class ConfigError(Exception):
    """Błąd konfiguracji; komunikat jest przeznaczony dla użytkownika."""


@dataclass(frozen=True)
class DeviceConfig:
    dev_id: str
    ip: str | None = None
    # Sekret: nie trafia do repr(), więc nie wycieknie do logów.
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
        """(ip, local_key) potrzebne do odczytów na żywo; błąd, gdy brakuje."""
        missing = [
            name
            for name, value in (("ip", self.device.ip), ("local_key", self.device.local_key))
            if not value
        ]
        if missing:
            raise ConfigError(
                "Do odczytów na żywo potrzebne są klucze w [device]: " + ", ".join(missing)
            )
        return self.device.ip, self.device.local_key  # type: ignore[return-value]


# --------------------------------------------------------------------------
# Parsowanie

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
    return ConfigError(f"Brak wymaganego klucza [{section}] {key}")


def _text(table: Mapping[str, Any], section: str, key: str, default: Any) -> Any:
    if key not in table:
        if default is _REQUIRED:
            raise _missing(section, key)
        return default
    value = table[key]
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"[{section}] {key} musi być niepustym tekstem")
    value = value.strip()
    if value.startswith(_PLACEHOLDER_PREFIX) or value in _PLACEHOLDER_VALUES:
        raise ConfigError(f"[{section}] {key} nadal ma wartość przykładową; wpisz własną")
    return value


def _number(table: Mapping[str, Any], section: str, key: str, default: float) -> float:
    if key not in table:
        return default
    value = table[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ConfigError(f"[{section}] {key} musi być liczbą większą od zera")
    return float(value)


def _integer(
    table: Mapping[str, Any], section: str, key: str, default: int, *, lo: int, hi: int
) -> int:
    if key not in table:
        return default
    value = table[key]
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise ConfigError(f"[{section}] {key} musi być liczbą całkowitą z zakresu {lo}-{hi}")
    return value


def parse_config(data: Mapping[str, Any]) -> Config:
    """Waliduje już wczytane dane TOML i zwraca obiekt Config."""
    unknown = set(data) - set(_SECTIONS)
    if unknown:
        raise ConfigError("Nieznane sekcje: " + ", ".join(sorted(unknown)))

    tables: dict[str, Mapping[str, Any]] = {}
    for name, allowed in _SECTIONS.items():
        table = data.get(name, {})
        if not isinstance(table, Mapping):
            raise ConfigError(f"[{name}] musi być tabelą")
        extra = set(table) - allowed
        if extra:
            raise ConfigError(f"Nieznane klucze w [{name}]: " + ", ".join(sorted(extra)))
        tables[name] = table

    dev, cloud, live, srv = tables["device"], tables["cloud"], tables["live"], tables["server"]

    device = DeviceConfig(
        dev_id=_text(dev, "device", "dev_id", _REQUIRED),
        ip=_text(dev, "device", "ip", None),
        local_key=_text(dev, "device", "local_key", None),
        protocol_version=_text(dev, "device", "protocol_version", "3.3"),
    )
    cloud_cfg = CloudConfig(
        username=_text(cloud, "cloud", "username", _REQUIRED),
        country_code=_integer(cloud, "cloud", "country_code", 48, lo=1, hi=999),
        request_pause_seconds=_number(cloud, "cloud", "request_pause_seconds", 2.0),
        rate_limit_backoff_seconds=_number(cloud, "cloud", "rate_limit_backoff_seconds", 60.0),
        refresh_current_month_minutes=_number(
            cloud, "cloud", "refresh_current_month_minutes", 45.0
        ),
    )
    live_cfg = LiveConfig(
        poll_interval_seconds=_number(live, "live", "poll_interval_seconds", 5.0),
        buffer_minutes=_number(live, "live", "buffer_minutes", 15.0),
    )
    host = _text(srv, "server", "host", "127.0.0.1")
    if host not in _LOCAL_HOSTS:
        raise ConfigError(
            "[server] host musi być adresem lokalnym (127.0.0.1, ::1 lub localhost); "
            "backend nie powinien nasłuchiwać w sieci"
        )
    server_cfg = ServerConfig(
        host=host, port=_integer(srv, "server", "port", 8787, lo=1, hi=65535)
    )
    return Config(device=device, cloud=cloud_cfg, live=live_cfg, server=server_cfg)


# --------------------------------------------------------------------------
# Plik konfiguracji


def default_config_path(environ: Mapping[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    override = env.get(ENV_CONFIG_PATH)
    if override:
        return Path(override).expanduser()
    base = env.get("XDG_CONFIG_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".config"
    return root / APP_NAME / "config.toml"


def default_cache_path(environ: Mapping[str, str] | None = None) -> Path:
    """Plik cache historii: ~/.local/share/energy-monitor/history.sqlite3 (XDG_DATA_HOME)."""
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
        raise ConfigError(
            f"Plik {path} ma zbyt szerokie prawa ({mode:03o}), a zawiera sekrety. "
            f"Ustaw: chmod 600 {path}"
        )


def load_config(
    path: str | os.PathLike[str] | None = None,
    *,
    strict_permissions: bool = True,
    environ: Mapping[str, str] | None = None,
) -> Config:
    """Wczytuje plik TOML, sprawdza prawa dostępu i waliduje zawartość."""
    resolved = Path(path).expanduser() if path else default_config_path(environ)
    if not resolved.is_file():
        raise ConfigError(
            f"Brak pliku konfiguracji: {resolved}. "
            "Skopiuj backend/config.example.toml w to miejsce i uzupełnij."
        )
    if strict_permissions:
        _check_permissions(resolved)
    try:
        with resolved.open("rb") as fh:
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Błąd składni TOML w {resolved}: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"Nie można odczytać {resolved}: {exc}") from exc
    return parse_config(data)


# --------------------------------------------------------------------------
# Hasło

_AUTO = object()


def _import_keyring() -> Any:
    try:
        import keyring
    except ImportError:
        return None
    return keyring


def _lookup_password(
    username: str, keyring_module: Any, environ: Mapping[str, str]
) -> tuple[str, str] | None:
    kr = _import_keyring() if keyring_module is _AUTO else keyring_module
    if kr is not None:
        try:
            value = kr.get_password(KEYRING_SERVICE, username)
        except Exception:  # brak działającego backendu keyring nie jest błędem krytycznym
            value = None
        if value:
            return value, "keyring"
    value = environ.get(ENV_PASSWORD)
    if value:
        return value, "zmienna środowiskowa"
    return None


def get_password(
    username: str,
    *,
    keyring_module: Any = _AUTO,
    environ: Mapping[str, str] | None = None,
) -> str:
    """Hasło z keyring, a gdy go tam nie ma, ze zmiennej LEDVANCE_PASSWORD."""
    env = os.environ if environ is None else environ
    found = _lookup_password(username, keyring_module, env)
    if found is None:
        raise ConfigError(
            "Nie znaleziono hasła. Zapisz je w keyring "
            "(python -m energy_backend.config set-password) "
            f"albo ustaw zmienną {ENV_PASSWORD}."
        )
    return found[0]


def password_source(
    username: str,
    *,
    keyring_module: Any = _AUTO,
    environ: Mapping[str, str] | None = None,
) -> str | None:
    """Skąd pochodzi hasło ("keyring" / "zmienna środowiskowa") albo None."""
    env = os.environ if environ is None else environ
    found = _lookup_password(username, keyring_module, env)
    return found[1] if found else None


def store_password(username: str, password: str, *, keyring_module: Any = _AUTO) -> None:
    kr = _import_keyring() if keyring_module is _AUTO else keyring_module
    if kr is None:
        raise ConfigError("Brak biblioteki keyring (pip install keyring).")
    try:
        kr.set_password(KEYRING_SERVICE, username, password)
    except Exception as exc:
        raise ConfigError(f"Nie udało się zapisać hasła w keyring: {exc}") from exc


# --------------------------------------------------------------------------
# Diagnostyka z linii poleceń


def _cli(argv: list[str] | None = None) -> int:
    import argparse
    import getpass

    parser = argparse.ArgumentParser(
        prog="python -m energy_backend.config",
        description="Diagnostyka konfiguracji backendu.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("check", "sprawdź plik konfiguracji i pokaż bezpieczne podsumowanie"),
        ("set-password", "zapisz hasło LEDVANCE w keyring (KWallet)"),
    ):
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("--config", help="ścieżka do config.toml")
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
        if args.command == "check":
            source = password_source(config.cloud.username)
            print("Konfiguracja poprawna.")
            print(f"  serwer:    {config.server.host}:{config.server.port}")
            print(f"  gniazdko:  ip={config.device.ip or 'brak'}, "
                  f"local_key={'ustawiony' if config.device.local_key else 'brak'}")
            print(f"  chmura:    konto {config.cloud.username}, kraj {config.cloud.country_code}")
            print(f"  hasło:     {source or 'BRAK (keyring ani zmienna środowiskowa)'}")
            return 0
        password = getpass.getpass(f"Hasło LEDVANCE dla {config.cloud.username}: ")
        if not password:
            raise ConfigError("Puste hasło, nic nie zapisano.")
        store_password(config.cloud.username, password)
        print("Zapisano hasło w keyring.")
        return 0
    except ConfigError as exc:
        print(f"Błąd: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(_cli())
