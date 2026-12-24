import os
from pathlib import Path

import pytest
from energy_backend import config as cfg
from energy_backend.config import ConfigError

EXAMPLE = Path(__file__).resolve().parent.parent / "config.example.toml"

MINIMAL = {
    "device": {"dev_id": "abc123"},
    "cloud": {"username": "me@example.com"},
}


class FakeKeyring:
    def __init__(self, store=None, fail=False):
        self.store = dict(store or {})
        self.fail = fail

    def get_password(self, service, username):
        if self.fail:
            raise RuntimeError("no keyring backend")
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        if self.fail:
            raise RuntimeError("no keyring backend")
        self.store[(service, username)] = password


def write_config(tmp_path, text, mode=0o600):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    os.chmod(path, mode)
    return path


# ---- parsing --------------------------------------------------------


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
        ({**MINIMAL, "serwer": {}}, "Unknown sections"),
        ({**MINIMAL, "server": {"prot": 1}}, "Unknown keys"),
        ({**MINIMAL, "server": {"port": 0}}, "port"),
        ({**MINIMAL, "server": {"port": 70000}}, "port"),
        ({**MINIMAL, "server": {"port": True}}, "port"),
        ({**MINIMAL, "server": {"port": "8787"}}, "port"),
        ({**MINIMAL, "server": {"host": "0.0.0.0"}}, "local address"),
        ({**MINIMAL, "live": {"poll_interval_seconds": 0}}, "poll_interval_seconds"),
        ({**MINIMAL, "live": {"buffer_minutes": "15"}}, "buffer_minutes"),
        ({**MINIMAL, "cloud": {"username": "x", "country_code": "48"}}, "country_code"),
        ({"device": {"dev_id": ""}, "cloud": {"username": "x"}}, "dev_id"),
        ({**MINIMAL, "device": {**MINIMAL["device"], "protocol_version": "abc"}}, "protocol_version"),
        ({**MINIMAL, "device": {**MINIMAL["device"], "protocol_version": "0"}}, "protocol_version"),
        ({**MINIMAL, "device": {**MINIMAL["device"], "protocol_version": "3.3.3"}}, "protocol_version"),
        ({"device": {"dev_id": "ENTER_YOUR_DEV_ID"}, "cloud": {"username": "x"}}, "placeholder"),
        ({"device": {"dev_id": "x"}, "cloud": {"username": "your@email"}}, "placeholder"),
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
    full = cfg.parse_config({**MINIMAL, "device": {"dev_id": "x", "ip": "192.168.0.5", "local_key": "k3y"}})
    assert full.require_local() == ("192.168.0.5", "k3y")


def test_repr_does_not_leak_local_key():
    c = cfg.parse_config({**MINIMAL, "device": {"dev_id": "x", "local_key": "SUPERSECRET"}})
    assert "SUPERSECRET" not in repr(c)


# ---- file --------------------------------------------------------------


def test_example_config_is_valid_once_placeholders_are_filled(tmp_path):
    text = EXAMPLE.read_text(encoding="utf-8")
    with pytest.raises(ConfigError, match="placeholder"):
        cfg.load_config(write_config(tmp_path, text))
    filled = text.replace("ENTER_YOUR_DEV_ID", "dev123").replace("ENTER_YOUR_LOCAL_KEY", "key456").replace("your@email", "me@example.com")
    c = cfg.load_config(write_config(tmp_path, filled))
    assert c.device.dev_id == "dev123"
    assert c.device.ip == "192.168.0.50"
    assert c.cloud.username == "me@example.com"
    assert c.server.port == 8787


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="Missing configuration file"):
        cfg.load_config(tmp_path / "missing.toml")


def test_broken_toml(tmp_path):
    with pytest.raises(ConfigError, match="syntax"):
        cfg.load_config(write_config(tmp_path, "this is not = = toml"))


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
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
    assert cfg.default_config_path({"XDG_CONFIG_HOME": str(tmp_path)}) == (tmp_path / "energy-monitor" / "config.toml")
    assert cfg.default_config_path({}).parts[-2:] == ("energy-monitor", "config.toml")


def test_default_cache_path(tmp_path):
    assert cfg.default_cache_path({"ENERGY_MONITOR_CACHE": "/x/cache.db"}) == Path("/x/cache.db")
    assert cfg.default_cache_path({"XDG_DATA_HOME": str(tmp_path)}) == (tmp_path / "energy-monitor" / "history.sqlite3")
    assert cfg.default_cache_path({}).parts[-3:] == ("share", "energy-monitor", "history.sqlite3")


# ---- password -------------------------------------------------------------


def test_password_prefers_keyring_over_env():
    kr = FakeKeyring({(cfg.KEYRING_SERVICE, "me"): "z-keyring"})
    env = {cfg.ENV_PASSWORD: "z-env"}
    assert cfg.get_password("me", keyring_module=kr, environ=env) == "z-keyring"
    assert cfg.password_source("me", keyring_module=kr, environ=env) == "keyring"


def test_password_falls_back_to_env():
    env = {cfg.ENV_PASSWORD: "z-env"}
    for kr in (FakeKeyring(), FakeKeyring(fail=True), None):
        assert cfg.get_password("me", keyring_module=kr, environ=env) == "z-env"
    assert cfg.password_source("me", keyring_module=None, environ=env) == "environment variable"


def test_password_missing():
    with pytest.raises(ConfigError, match="Password not found"):
        cfg.get_password("me", keyring_module=FakeKeyring(), environ={})
    assert cfg.password_source("me", keyring_module=None, environ={}) is None


def test_store_password():
    kr = FakeKeyring()
    cfg.store_password("me", "secret", keyring_module=kr)
    assert kr.store[(cfg.KEYRING_SERVICE, "me")] == "secret"
    with pytest.raises(ConfigError, match="keyring"):
        cfg.store_password("me", "x", keyring_module=None)
    with pytest.raises(ConfigError, match="Failed to store"):
        cfg.store_password("me", "x", keyring_module=FakeKeyring(fail=True))


# ---- CLI ---------------------------------------------------------------


def test_cli_check_prints_no_secrets(tmp_path, capsys, monkeypatch):
    text = '[device]\ndev_id = "dev123"\nip = "192.168.0.7"\nlocal_key = "SUPERSECRET"\n[cloud]\nusername = "me@example.com"\n'
    path = write_config(tmp_path, text)
    monkeypatch.setenv(cfg.ENV_PASSWORD, "PASSWORD123")
    assert cfg._cli(["check", "--config", str(path)]) == 0
    out = capsys.readouterr().out
    assert "Configuration OK" in out
    assert "SUPERSECRET" not in out and "PASSWORD123" not in out


def test_cli_check_reports_errors(tmp_path, capsys):
    assert cfg._cli(["check", "--config", str(tmp_path / "missing.toml")]) == 1
    assert "Missing configuration file" in capsys.readouterr().err


# ---- updating the config file (widget/installer) --------------------


def test_update_config_file_patches_values_preserving_rest(tmp_path):
    text = '# header comment\n[device]\ndev_id = "dev123"  # device\nip = "192.168.0.50"  # reservation in the router\nlocal_key = "SECRET"\n\n[cloud]\nusername = "old@example.com"\ncountry_code = 48\n'
    path = write_config(tmp_path, text)
    applied = cfg.update_config_file(path, ip="192.168.1.77", username="new@example.com")
    assert applied == {"ip": "192.168.1.77", "username": "new@example.com"}
    out = path.read_text(encoding="utf-8")
    assert "# header comment" in out
    assert 'ip = "192.168.1.77"' in out and "reservation in the router" in out
    assert 'username = "new@example.com"' in out
    assert "SECRET" in out and "country_code = 48" in out
    loaded = cfg.load_config(path)
    assert loaded.device.ip == "192.168.1.77" and loaded.cloud.username == "new@example.com"
    assert os.stat(path).st_mode & 0o777 == 0o600


def test_update_config_file_inserts_missing_key_and_country(tmp_path):
    path = write_config(tmp_path, '[device]\ndev_id = "x"\n\n[cloud]\nusername = "u"\n')
    cfg.update_config_file(path, ip="10.0.0.5", country_code=49)
    loaded = cfg.load_config(path)
    assert loaded.device.ip == "10.0.0.5" and loaded.cloud.country_code == 49


def test_update_config_file_rejects_bad_country(tmp_path):
    path = write_config(tmp_path, '[cloud]\nusername = "u"\n')
    with pytest.raises(ConfigError, match="country_code"):
        cfg.update_config_file(path, country_code=0)


def test_update_config_file_can_set_local_key_for_installer(tmp_path):
    path = write_config(
        tmp_path,
        '[device]\ndev_id = "ENTER_YOUR_DEV_ID"\nlocal_key = "ENTER_YOUR_LOCAL_KEY"\n[cloud]\nusername = "u"\n',
    )
    applied = cfg.update_config_file(path, local_key="key123", dev_id="dev456")
    assert applied == {"local_key": "key123", "dev_id": "dev456"}
    loaded = cfg.load_config(path)
    assert loaded.device.local_key == "key123" and loaded.device.dev_id == "dev456"


def test_update_config_file_can_set_protocol_version_for_installer(tmp_path):
    path = write_config(tmp_path, '[device]\ndev_id = "x"\nprotocol_version = "3.3"\n[cloud]\nusername = "u"\n')
    applied = cfg.update_config_file(path, protocol_version="3.4")
    assert applied == {"protocol_version": "3.4"}
    assert cfg.load_config(path).device.protocol_version == "3.4"


@pytest.mark.parametrize("version", ["", "abc", "-3.3", "0"])
def test_update_config_file_rejects_bad_protocol_version(tmp_path, version):
    path = write_config(tmp_path, '[device]\ndev_id = "x"\n[cloud]\nusername = "u"\n')
    with pytest.raises(ConfigError, match="protocol_version"):
        cfg.update_config_file(path, protocol_version=version)


def test_read_public_config_has_no_secrets(tmp_path):
    path = write_config(
        tmp_path,
        '[device]\nip = "192.168.0.9"\nlocal_key = "SECRET"\n[cloud]\nusername = "me@example.com"\n',
    )
    assert cfg.read_public_config(path) == {"ip": "192.168.0.9", "username": "me@example.com", "dev_id": None}
    assert cfg.read_public_config(tmp_path / "missing.toml") == {"ip": None, "username": None, "dev_id": None}


# ---- is_configured: template placeholders / missing key mean "not yet" ----


def _direct_cfg(dev_id="abc123", local_key="0123456789abcdef", username="me@example.com"):
    return cfg.Config(
        device=cfg.DeviceConfig(dev_id=dev_id, ip="192.168.0.30", local_key=local_key),
        cloud=cfg.CloudConfig(username=username),
    )


def test_is_configured_template_is_not_configured():
    template = _direct_cfg(dev_id="ENTER_YOUR_DEV_ID", local_key="ENTER_YOUR_LOCAL_KEY", username="your@email")
    assert cfg.is_configured(template) is False


def test_is_configured_complete_config():
    assert cfg.is_configured(_direct_cfg()) is True


def test_is_configured_missing_local_key():
    assert cfg.is_configured(_direct_cfg(local_key=None)) is False


def test_is_configured_placeholder_username_only():
    assert cfg.is_configured(_direct_cfg(username="your@email")) is False
