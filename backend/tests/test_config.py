import os
from pathlib import Path

import pytest

from energy_backend import config as cfg
from energy_backend.config import ConfigError

EXAMPLE = Path(__file__).resolve().parent.parent / "config.example.toml"

MINIMAL = {
    "device": {"dev_id": "abc123"},
    "cloud": {"username": "ja@example.com"},
}


class FakeKeyring:
    def __init__(self, store=None, fail=False):
        self.store = dict(store or {})
        self.fail = fail

    def get_password(self, service, username):
        if self.fail:
            raise RuntimeError("brak backendu keyring")
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        if self.fail:
            raise RuntimeError("brak backendu keyring")
        self.store[(service, username)] = password


def write_config(tmp_path, text, mode=0o600):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    os.chmod(path, mode)
    return path


# ---- parsowanie --------------------------------------------------------


def test_minimal_config_gets_defaults():
    c = cfg.parse_config(MINIMAL)
    assert c.device.dev_id == "abc123"
    assert c.device.ip is None and c.device.local_key is None
    assert c.cloud.country_code == 48
    assert c.cloud.request_pause_seconds == 2.0
    assert c.cloud.rate_limit_backoff_seconds == 60.0
    assert c.live.poll_interval_seconds == 5.0
    assert (c.server.host, c.server.port) == ("127.0.0.1", 8787)


@pytest.mark.parametrize(
    "data, fragment",
    [
        ({"cloud": {"username": "x"}}, "dev_id"),
        ({"device": {"dev_id": "x"}}, "username"),
        ({**MINIMAL, "serwer": {}}, "Nieznane sekcje"),
        ({**MINIMAL, "server": {"prot": 1}}, "Nieznane klucze"),
        ({**MINIMAL, "server": {"port": 0}}, "port"),
        ({**MINIMAL, "server": {"port": 70000}}, "port"),
        ({**MINIMAL, "server": {"port": True}}, "port"),
        ({**MINIMAL, "server": {"port": "8787"}}, "port"),
        ({**MINIMAL, "server": {"host": "0.0.0.0"}}, "lokalnym"),
        ({**MINIMAL, "live": {"poll_interval_seconds": 0}}, "poll_interval_seconds"),
        ({**MINIMAL, "live": {"buffer_minutes": "15"}}, "buffer_minutes"),
        ({**MINIMAL, "cloud": {"username": "x", "country_code": "48"}}, "country_code"),
        ({"device": {"dev_id": ""}, "cloud": {"username": "x"}}, "dev_id"),
        ({"device": {"dev_id": "TU_WPISZ_DEV_ID_GNIAZDKA"}, "cloud": {"username": "x"}}, "przykładową"),
        ({"device": {"dev_id": "x"}, "cloud": {"username": "twoj@email"}}, "przykładową"),
    ],
)
def test_invalid_configs(data, fragment):
    with pytest.raises(ConfigError, match=fragment):
        cfg.parse_config(data)


def test_localhost_variants_are_accepted():
    for host in ("127.0.0.1", "::1", "localhost"):
        c = cfg.parse_config({**MINIMAL, "server": {"host": host}})
        assert c.server.host == host


def test_require_local():
    c = cfg.parse_config(MINIMAL)
    with pytest.raises(ConfigError, match="ip, local_key"):
        c.require_local()
    full = cfg.parse_config(
        {**MINIMAL, "device": {"dev_id": "x", "ip": "192.168.0.5", "local_key": "k3y"}}
    )
    assert full.require_local() == ("192.168.0.5", "k3y")


def test_repr_does_not_leak_local_key():
    c = cfg.parse_config({**MINIMAL, "device": {"dev_id": "x", "local_key": "SUPERSEKRET"}})
    assert "SUPERSEKRET" not in repr(c)


# ---- plik --------------------------------------------------------------


def test_example_config_is_valid_once_placeholders_are_filled(tmp_path):
    text = EXAMPLE.read_text(encoding="utf-8")
    with pytest.raises(ConfigError, match="przykładową"):
        cfg.load_config(write_config(tmp_path, text))
    filled = (
        text.replace("TU_WPISZ_DEV_ID_GNIAZDKA", "dev123")
        .replace("TU_WPISZ_LOCAL_KEY", "key456")
        .replace("twoj@email", "ja@example.com")
    )
    c = cfg.load_config(write_config(tmp_path, filled))
    assert c.device.dev_id == "dev123"
    assert c.device.ip == "192.168.0.50"
    assert c.cloud.username == "ja@example.com"
    assert c.server.port == 8787


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="Brak pliku"):
        cfg.load_config(tmp_path / "nie-ma.toml")


def test_broken_toml(tmp_path):
    with pytest.raises(ConfigError, match="składni"):
        cfg.load_config(write_config(tmp_path, "to nie jest = = toml"))


@pytest.mark.skipif(os.name != "posix", reason="prawa POSIX")
def test_permissions_are_enforced(tmp_path):
    text = '[device]\ndev_id = "a"\n[cloud]\nusername = "b"\n'
    path = write_config(tmp_path, text, mode=0o644)
    with pytest.raises(ConfigError, match="chmod 600"):
        cfg.load_config(path)
    assert cfg.load_config(path, strict_permissions=False).device.dev_id == "a"
    os.chmod(path, 0o600)
    assert cfg.load_config(path).device.dev_id == "a"


def test_default_config_path(tmp_path):
    assert cfg.default_config_path({"ENERGY_MONITOR_CONFIG": "/x/y.toml"}) == Path("/x/y.toml")
    assert cfg.default_config_path({"XDG_CONFIG_HOME": str(tmp_path)}) == (
        tmp_path / "energy-monitor" / "config.toml"
    )
    assert cfg.default_config_path({}).parts[-2:] == ("energy-monitor", "config.toml")


def test_default_cache_path(tmp_path):
    assert cfg.default_cache_path({"ENERGY_MONITOR_CACHE": "/x/cache.db"}) == Path("/x/cache.db")
    assert cfg.default_cache_path({"XDG_DATA_HOME": str(tmp_path)}) == (
        tmp_path / "energy-monitor" / "history.sqlite3"
    )
    assert cfg.default_cache_path({}).parts[-3:] == ("share", "energy-monitor", "history.sqlite3")


# ---- hasło -------------------------------------------------------------


def test_password_prefers_keyring_over_env():
    kr = FakeKeyring({(cfg.KEYRING_SERVICE, "ja"): "z-keyring"})
    env = {cfg.ENV_PASSWORD: "z-env"}
    assert cfg.get_password("ja", keyring_module=kr, environ=env) == "z-keyring"
    assert cfg.password_source("ja", keyring_module=kr, environ=env) == "keyring"


def test_password_falls_back_to_env():
    env = {cfg.ENV_PASSWORD: "z-env"}
    for kr in (FakeKeyring(), FakeKeyring(fail=True), None):
        assert cfg.get_password("ja", keyring_module=kr, environ=env) == "z-env"
    assert cfg.password_source("ja", keyring_module=None, environ=env) == "zmienna środowiskowa"


def test_password_missing():
    with pytest.raises(ConfigError, match="Nie znaleziono hasła"):
        cfg.get_password("ja", keyring_module=FakeKeyring(), environ={})
    assert cfg.password_source("ja", keyring_module=None, environ={}) is None


def test_store_password():
    kr = FakeKeyring()
    cfg.store_password("ja", "tajne", keyring_module=kr)
    assert kr.store[(cfg.KEYRING_SERVICE, "ja")] == "tajne"
    with pytest.raises(ConfigError, match="keyring"):
        cfg.store_password("ja", "x", keyring_module=None)
    with pytest.raises(ConfigError, match="Nie udało się"):
        cfg.store_password("ja", "x", keyring_module=FakeKeyring(fail=True))


# ---- CLI ---------------------------------------------------------------


def test_cli_check_prints_no_secrets(tmp_path, capsys, monkeypatch):
    text = (
        '[device]\ndev_id = "dev123"\nip = "192.168.0.7"\nlocal_key = "SUPERSEKRET"\n'
        '[cloud]\nusername = "ja@example.com"\n'
    )
    path = write_config(tmp_path, text)
    monkeypatch.setenv(cfg.ENV_PASSWORD, "HASLO123")
    assert cfg._cli(["check", "--config", str(path)]) == 0
    out = capsys.readouterr().out
    assert "Konfiguracja poprawna" in out
    assert "SUPERSEKRET" not in out and "HASLO123" not in out


def test_cli_check_reports_errors(tmp_path, capsys):
    assert cfg._cli(["check", "--config", str(tmp_path / "brak.toml")]) == 1
    assert "Brak pliku" in capsys.readouterr().err
