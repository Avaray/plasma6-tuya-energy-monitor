import json
import sys
import threading
import time
import urllib.request

import pytest
from contract import validate
from energy_backend.config import parse_config
from energy_backend.main import build_app, main
from fake_tuya import FakeTuyaApi, factory_for

DPS = {"1": True, "18": 543, "19": 1250, "20": 2308}
NOW = time.localtime()
THIS_MONTH = (NOW.tm_year, NOW.tm_mon)
TODAY_KEY = f"{NOW.tm_mon:02d}-{NOW.tm_mday:02d}"


class FakeDevice:
    def status(self):
        return {"dps": DPS}


@pytest.fixture
def config():
    return parse_config(
        {
            "device": {"dev_id": "x", "ip": "192.0.2.1", "local_key": "k"},
            "cloud": {"username": "u", "request_pause_seconds": 0.01},
            "live": {"poll_interval_seconds": 0.05, "buffer_minutes": 1},
        }
    )


@pytest.fixture
def running(config, tmp_path):
    """Runs the whole backend with fake device and cloud; returns (app, port)."""
    started = []

    def start(api=None):
        app = build_app(
            config,
            device_factory=FakeDevice,
            api_factory=factory_for(api) if api is not None else None,
            cache_path=tmp_path / "cache.sqlite3",
            port=0,
            quiet=True,
        )
        threading.Thread(target=app.server.serve_forever, daemon=True).start()
        app.poller.start()
        app.history.start()
        started.append(app)
        return app, app.server.server_address[1]

    yield start
    for app in started:
        app.poller.stop()
        app.history.stop()
        app.server.shutdown()
        app.server.server_close()


def get(port, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}") as resp:
        return json.load(resp)


def wait_for(fetch, predicate, timeout=5.0):
    deadline = time.time() + timeout
    value = fetch()
    while not predicate(value) and time.time() < deadline:
        time.sleep(0.02)
        value = fetch()
    return value


def tuya_with_days():
    return FakeTuyaApi(
        {
            "tuya.m.dp.stat.days.list": {"days": [TODAY_KEY], "total": "0.04", "values": ["0.04"]},
        }
    )


def test_live_data_flows_through_the_whole_stack(running):
    app, port = running(tuya_with_days())
    wait_for(lambda: len(app.buffer), lambda n: n >= 2)
    live = get(port, "/live?n=2")
    validate("/live", live)
    assert live["samples"][-1]["power_w"] == 125.0
    health = get(port, "/health")
    validate("/health", health)
    assert health["device_online"] is True and health["last_error"] is None


def test_history_is_fetched_from_the_cloud_in_the_background(running):
    api = tuya_with_days()
    app, port = running(api)
    path = f"/history/month?year={THIS_MONTH[0]}&month={THIS_MONTH[1]}"

    first = get(port, path)
    validate("/history/month", first)
    assert first["status"] == "loading"

    month = wait_for(lambda: get(port, path), lambda m: m["status"] != "loading")
    validate("/history/month", month)
    assert month["status"] == "ok" and month["total_kwh"] == 0.04
    assert [d["kwh"] for d in month["days"]] == [0.04]
    assert api.logins == 1  # one login

    again = get(port, path)  # the second request served from cache
    assert again["status"] == "ok"
    assert len(api.calls) == 1 and api.logins == 1


def test_health_reports_cloud_sync(running):
    app, port = running(tuya_with_days())
    path = f"/history/month?year={THIS_MONTH[0]}&month={THIS_MONTH[1]}"
    get(port, path)
    wait_for(lambda: get(port, path), lambda m: m["status"] == "ok")
    health = get(port, "/health")
    validate("/health", health)
    assert isinstance(health["last_cloud_sync_at"], float)


def test_cloud_failure_is_visible_in_history_and_health(running):
    api = FakeTuyaApi(login_error=RuntimeError("bad email address or password"))
    app, port = running(api)
    path = f"/history/month?year={THIS_MONTH[0]}&month={THIS_MONTH[1]}"
    get(port, path)
    month = wait_for(lambda: get(port, path), lambda m: m["status"] == "error")
    validate("/history/month", month)
    assert "Cloud login failed" in month["error"]
    health = get(port, "/health")
    assert health["device_online"] is True  # a cloud error does not break live readings
    assert health["last_error"] and "Cloud login" in health["last_error"]


def test_range_is_determined_from_the_cloud_year_view(running):
    y = THIS_MONTH[0]
    api = FakeTuyaApi(
        {
            "tuya.m.dp.rang.stat.month.list": lambda data: {"min": f"{y}06", "result": {f"{y}06": "1.5"}},
        }
    )
    app, port = running(api)
    first = get(port, "/history/range")
    validate("/history/range", first)
    assert first["status"] == "loading"
    result = wait_for(lambda: get(port, "/history/range"), lambda r: r["status"] != "loading")
    validate("/history/range", result)
    assert result["status"] == "ok" and result["first_month"] == {"year": y, "month": 6}


def test_missing_tuya_module_gives_a_helpful_error(running, monkeypatch):
    monkeypatch.setitem(sys.modules, "energy_backend.tuya.api", None)
    app, port = running(api=None)  # simulating a missing tuya module
    path = f"/history/month?year={THIS_MONTH[0]}&month={THIS_MONTH[1]}"
    get(port, path)
    month = wait_for(lambda: get(port, path), lambda m: m["status"] == "error")
    assert "Missing tuya module" in month["error"] and "tuya/README.md" in month["error"]


def test_main_reports_missing_config(tmp_path, capsys):
    assert main(["--config", str(tmp_path / "missing.toml")]) == 1
    assert "Missing configuration file" in capsys.readouterr().err


def test_settings_endpoints_are_wired_to_config_file(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[device]\ndev_id = "x"\nip = "192.0.2.1"\nlocal_key = "k"\n[cloud]\nusername = "old@example.com"\n',
        encoding="utf-8",
    )
    path.chmod(0o600)
    passwords, restarts = [], []
    app = build_app(
        parse_config(
            {
                "device": {"dev_id": "x", "ip": "192.0.2.1", "local_key": "k"},
                "cloud": {"username": "old@example.com"},
            }
        ),
        device_factory=FakeDevice,
        history=_StubHistory(),
        port=0,
        quiet=True,
        config_path=path,
        password_store=lambda u, p: passwords.append((u, p)),
        restart_hook=lambda: restarts.append(True),
    )
    try:
        post = lambda p, b=None: app.server.handle(p, {}, method="POST", body=b)  # noqa: E731
        info = app.server.handle("/config", {})
        assert info == {"ip": "192.0.2.1", "username": "old@example.com", "dev_id": "x"}
        out = post("/config", {"ip": "192.0.2.9", "username": "new@example.com"})
        assert out["restart_required"] is True
        post("/password", {"username": "new@example.com", "password": "secret"})
        assert passwords == [("new@example.com", "secret")]
        assert post("/restart") == {"status": "restarting"} and restarts == [True]
        saved = path.read_text(encoding="utf-8")
        assert 'ip = "192.0.2.9"' in saved and 'username = "new@example.com"' in saved
    finally:
        app.server.server_close()


class _StubHistory:
    def month(self, year, month):
        return {"year": year, "month": month, "status": "ok", "fetched_at": None, "days": [], "total_kwh": None}

    def year(self, year):
        return {"year": year, "status": "ok", "fetched_at": None, "months": [], "total_kwh": None}

    def total(self):
        return {"status": "ok", "fetched_at": None, "total_kwh": None}

    def data_range(self):
        return {"status": "ok", "fetched_at": None, "first_month": None}


def test_missing_local_keys_start_unconfigured_mode(tmp_path):
    # An existing but incomplete config used to exit with an error; now the
    # backend serves its degraded mode (configured=false, settings writable)
    # so the widget can show first-run guidance instead of a dead connection.
    from energy_backend.main import build_unconfigured_app

    path = tmp_path / "config.toml"
    path.write_text('[device]\ndev_id = "x"\n[cloud]\nusername = "u"\n', encoding="utf-8")
    path.chmod(0o600)
    app = build_unconfigured_app(path, port=0, cache_path=tmp_path / "no-cache.sqlite3", error="Live readings require the keys in [device]: ip, local_key")
    threading.Thread(target=app.server.serve_forever, daemon=True).start()
    try:
        health = get(app.server.server_address[1], "/health")
        validate("/health", health)
        assert health["configured"] is False
    finally:
        app.server.shutdown()
        app.server.server_close()


def test_health_reports_unconfigured_template(running):
    app, port = running(tuya_with_days())
    health = get(port, "/health")
    validate("/health", health)
    assert health["configured"] is True  # the `config` fixture is fully filled in



def test_unconfigured_app_serves_health_and_settings(tmp_path):
    from energy_backend.main import build_unconfigured_app

    config_path = tmp_path / "config.toml"
    config_path.write_text(
        '[device]\ndev_id = "ENTER_YOUR_DEV_ID"\nip = "192.168.0.50"\nlocal_key = "ENTER_YOUR_LOCAL_KEY"\n'
        '[cloud]\nusername = "your@email"\n',
        encoding="utf-8",
    )
    stored = {}
    app = build_unconfigured_app(
        config_path,
        port=0,
        cache_path=tmp_path / "no-cache.sqlite3",
        error="[device] dev_id still has the placeholder value; enter your own",
        password_store=lambda u, p: stored.update({u: p}),
        restart_hook=lambda: None,
    )
    threading.Thread(target=app.server.serve_forever, daemon=True).start()
    port = app.server.server_address[1]
    try:
        health = get(port, "/health")
        validate("/health", health)
        assert health["configured"] is False and health["device_online"] is False

        month = get(port, "/history/month?year=2026&month=12")
        validate("/history/month", month)
        assert month["status"] == "error" and "placeholder" in month["error"]

        public = get(port, "/config")
        assert public["ip"] == "192.168.0.50" and public["dev_id"] == "ENTER_YOUR_DEV_ID"
        assert "local_key" not in public

        import urllib.request as _urlrequest

        def post(path, payload):
            req = _urlrequest.Request(
                f"http://127.0.0.1:{port}{path}",
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with _urlrequest.urlopen(req) as resp:
                return json.load(resp)

        saved = post("/config", {"ip": "192.168.0.30", "dev_id": "realdev123", "local_key": "realkey456", "username": "me@example.com"})
        assert saved["status"] == "ok" and saved["dev_id"] == "realdev123"
        assert "realkey456" not in json.dumps(saved)
        assert post("/password", {"username": "me@example.com", "password": "secret"}) == {"status": "ok"}
        assert stored == {"me@example.com": "secret"}
        text = config_path.read_text(encoding="utf-8")
        assert 'dev_id = "realdev123"' in text and 'local_key = "realkey456"' in text
    finally:
        app.server.shutdown()
        app.server.server_close()
