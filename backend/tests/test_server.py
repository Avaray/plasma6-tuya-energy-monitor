import http.client
import json
import threading
import urllib.error
import urllib.request

import pytest
from contract import validate
from energy_backend.livebuffer import LiveBuffer, Sample
from energy_backend.server import (
    Api,
    ApiError,
    host_allowed,
    int_param,
    make_server,
)


class UnavailableHistory:
    """History source always returning status "error" (error-contract test)."""

    def __init__(self, message="History is unavailable"):
        self.message = message

    def month(self, year, month):
        return {"year": year, "month": month, "status": "error", "fetched_at": None, "days": [], "total_kwh": None, "error": self.message}

    def year(self, year):
        return {"year": year, "status": "error", "fetched_at": None, "months": [], "total_kwh": None, "error": self.message}

    def total(self):
        return {"status": "error", "fetched_at": None, "total_kwh": None, "error": self.message}

    def day(self, day):
        return {"date": day.isoformat(), "status": "error", "fetched_at": None, "hours": [], "total_kwh": None, "error": self.message}

    def data_range(self):
        return {"status": "error", "fetched_at": None, "first_month": None, "error": self.message}


class StubHistory:
    """Returns valid responses (contract in docs/PROJECT.md) and remembers calls."""

    def __init__(self):
        self.calls = []

    def month(self, year, month):
        self.calls.append(("month", year, month))
        return {"year": year, "month": month, "status": "ok", "fetched_at": 1.0, "days": [{"date": f"{year}-{month:02d}-01", "kwh": 1.5}], "total_kwh": 1.5}

    def year(self, year):
        self.calls.append(("year", year))
        return {"year": year, "status": "ok", "fetched_at": 1.0, "months": [{"month": m, "kwh": None} for m in range(1, 13)], "total_kwh": None}

    def total(self):
        self.calls.append(("total",))
        return {"status": "ok", "fetched_at": 1.0, "total_kwh": 10.0}

    def day(self, day):
        self.calls.append(("day", day.isoformat()))
        return {
            "date": day.isoformat(),
            "status": "ok",
            "fetched_at": 1.0,
            "hours": [{"hour": h, "kwh": 0.02 if h == 14 else None} for h in range(24)],
            "total_kwh": 0.02,
        }

    def data_range(self):
        self.calls.append(("range",))
        return {"status": "ok", "fetched_at": 1.0, "first_month": {"year": 2025, "month": 11}}


def health():
    return {"status": "ok", "device_online": True, "configured": True, "last_live_at": 1.0, "last_cloud_sync_at": None, "last_error": None}


def make_api(history=None, samples=30):
    buf = LiveBuffer(50)
    for i in range(samples):
        buf.append(Sample(time=float(i), power_w=100.0 + i, voltage_v=230.0, current_a=0.5))
    return Api(buf, 5.0, history or StubHistory(), health)


def call(api, path, **query):
    payload = api.handle(path, {k: [str(v)] for k, v in query.items()})
    validate(path, payload)
    return payload


# ---- routing -------------------------------------------------------------


def test_live_reads_buffer():
    api = make_api(samples=30)
    live = call(api, "/live", n=5)
    assert [s["time"] for s in live["samples"]] == [25.0, 26.0, 27.0, 28.0, 29.0]
    assert live["interval_seconds"] == 5.0
    assert len(call(api, "/live")["samples"]) == 24  # 24 by default


def test_live_empty_buffer_is_valid():
    assert call(make_api(samples=0), "/live")["samples"] == []


def test_health_is_delegated():
    assert call(make_api(), "/health")["device_online"] is True


def test_history_is_delegated_with_parsed_params():
    history = StubHistory()
    api = make_api(history)
    call(api, "/history/month", year=2026, month=12)
    call(api, "/history/year", year=2026)
    call(api, "/history/total")
    assert call(api, "/history/day", date="2026-12-19")["hours"][14] == {"hour": 14, "kwh": 0.02}
    assert call(api, "/history/range")["first_month"] == {"year": 2025, "month": 11}
    assert history.calls == [("month", 2026, 12), ("year", 2026), ("total",), ("day", "2026-12-19"), ("range",)]


@pytest.mark.parametrize(
    "path, query, status",
    [
        ("/no-such", {}, 404),
        ("/live", {"n": 0}, 400),
        ("/live", {"n": "abc"}, 400),
        ("/history/month", {"year": 2026}, 400),
        ("/history/month", {"year": 2026, "month": 13}, 400),
        ("/history/day", {}, 400),
        ("/history/day", {"date": "2026/12/19"}, 400),
        ("/history/day", {"date": "20261219"}, 400),
        ("/history/day", {"date": "2026-02-30"}, 400),
        ("/history/day", {"date": "1999-12-19"}, 400),
        ("/history/year", {"year": 1999}, 400),
    ],
)
def test_api_errors(path, query, status):
    with pytest.raises(ApiError) as exc:
        make_api().handle(path, {k: [str(v)] for k, v in query.items()})
    assert exc.value.status == status


def test_unavailable_history_matches_contract():
    api = make_api(UnavailableHistory("no cloud"))
    assert call(api, "/history/month", year=2026, month=1)["error"] == "no cloud"
    assert call(api, "/history/year", year=2026)["status"] == "error"
    assert call(api, "/history/total")["status"] == "error"
    assert call(api, "/history/day", date="2026-01-15")["status"] == "error"
    assert call(api, "/history/range")["status"] == "error"


def test_int_param_default_and_bounds():
    assert int_param({}, "n", default=7, lo=1, hi=9) == 7
    assert int_param({"n": ["3"]}, "n", lo=1, hi=9) == 3
    with pytest.raises(ApiError):
        int_param({}, "n", lo=1, hi=9)


# ---- Host header ----------------------------------------------------------


@pytest.mark.parametrize(
    "header, allowed",
    [
        ("127.0.0.1:8787", True),
        ("127.0.0.1", True),
        ("localhost:8787", True),
        ("LOCALHOST", True),
        ("[::1]:8787", True),
        ("evil.example", False),
        ("evil.example:8787", False),
        ("127.0.0.1.evil.example", False),
        ("localhost.evil.example:80", False),
        ("0.0.0.0:8787", False),
        ("", False),
    ],
)
def test_host_allowed(header, allowed):
    assert host_allowed(header) is allowed


# ---- HTTP -------------------------------------------------------------------


@pytest.fixture
def server():
    api = make_api()
    srv = make_server(api.handle, port=0, quiet=True)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def raw_get(server, path, host):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.putrequest("GET", path, skip_host=True)
    conn.putheader("Host", host)
    conn.endheaders()
    resp = conn.getresponse()
    body = json.loads(resp.read())
    conn.close()
    return resp.status, body


def test_http_roundtrip(server):
    base = f"http://127.0.0.1:{server.server_address[1]}"
    with urllib.request.urlopen(f"{base}/live?n=3") as resp:
        assert resp.status == 200
        assert resp.headers["Content-Type"].startswith("application/json")
        assert resp.headers["Cache-Control"] == "no-store"
        assert len(json.load(resp)["samples"]) == 3
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(f"{base}/history/month?year=2026")
    assert exc.value.code == 400
    assert "month" in json.load(exc.value)["error"]
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(f"{base}/no-such")
    assert exc.value.code == 404


def test_foreign_host_header_is_rejected(server):
    port = server.server_address[1]
    status, body = raw_get(server, "/live", f"evil.example:{port}")
    assert status == 403 and "Host" in body["error"]
    assert raw_get(server, "/health", f"localhost:{port}")[0] == 200


def test_unexpected_exception_gives_500_and_server_survives():
    class Broken(StubHistory):
        def total(self):
            raise RuntimeError("failure")

    api = make_api(Broken())
    srv = make_server(api.handle, port=0, quiet=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        status, body = raw_get(srv, "/history/total", f"127.0.0.1:{port}")
        assert status == 500 and body == {"error": "Internal backend error"}
        assert raw_get(srv, "/health", f"127.0.0.1:{port}")[0] == 200
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.0.5", "example.com", ""])
def test_non_local_host_is_refused(host):
    with pytest.raises(ValueError):
        make_server(make_api().handle, host=host, port=0)


# ---- POST: config, password, restart ------------------------------------


class StubSettings:
    def __init__(self):
        self.config_updates = []
        self.passwords = []
        self.restarts = 0
        self.info = {"ip": "192.168.0.50", "username": "me@example.com"}

    def update_config(self, values):
        self.config_updates.append(values)
        self.info.update(values)
        return dict(values)

    def set_password(self, username, password):
        self.passwords.append((username, password))

    def restart(self):
        self.restarts += 1


def make_api_with_settings():
    stub = StubSettings()
    buf = LiveBuffer(5)
    api = Api(buf, 5.0, StubHistory(), health, config_info=lambda: dict(stub.info), config_update=stub.update_config, password_set=stub.set_password, restart=stub.restart)
    return api, stub


def test_post_config_updates_and_reports_restart_required():
    api, stub = make_api_with_settings()
    payload = api.handle("/config", {}, method="POST", body={"ip": "192.168.1.77", "username": "nowy@example.com"})
    assert payload["status"] == "ok" and payload["restart_required"] is True
    assert payload["ip"] == "192.168.1.77" and payload["username"] == "nowy@example.com"
    assert stub.config_updates == [{"ip": "192.168.1.77", "username": "nowy@example.com"}]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"ip": ""},
        {"ip": "not-an-ip"},
        {"ip": 123},
        {"username": ""},
        {"username": "no-at"},
        {"username": "a b@example.com"},
        {"foo": "bar"},
    ],
)
def test_post_config_rejects_invalid_bodies(body):
    api, stub = make_api_with_settings()
    with pytest.raises(ApiError) as exc:
        api.handle("/config", {}, method="POST", body=body)
    assert exc.value.status == 400
    assert stub.config_updates == []


def test_get_config_returns_public_info_without_secrets():
    api, _stub = make_api_with_settings()
    payload = api.handle("/config", {})
    assert payload == {"ip": "192.168.0.50", "username": "me@example.com", "dev_id": None}
    assert "local_key" not in payload


def test_post_password_stores_without_echoing_secret():
    api, stub = make_api_with_settings()
    payload = api.handle("/password", {}, method="POST", body={"username": "me@example.com", "password": "secret"})
    assert payload == {"status": "ok"}
    assert stub.passwords == [("me@example.com", "secret")]
    assert "secret" not in json.dumps(payload)


@pytest.mark.parametrize("body", [{}, {"password": ""}, {"password": 123}])
def test_post_password_rejects_invalid_bodies(body):
    api, stub = make_api_with_settings()
    with pytest.raises(ApiError) as exc:
        api.handle("/password", {}, method="POST", body=body)
    assert exc.value.status == 400
    assert stub.passwords == []


def test_post_restart_calls_hook():
    api, stub = make_api_with_settings()
    assert api.handle("/restart", {}, method="POST") == {"status": "restarting"}
    assert stub.restarts == 1


def test_settings_endpoints_unavailable_without_callbacks():
    api = make_api()
    for path, body in (("/config", {"ip": "192.168.0.1"}), ("/password", {"password": "x"}), ("/restart", None)):
        with pytest.raises(ApiError) as exc:
            api.handle(path, {}, method="POST", body=body)
        assert exc.value.status == 503
    with pytest.raises(ApiError) as exc:
        api.handle("/config", {})
    assert exc.value.status == 503


def test_post_unknown_path_and_get_on_post_path():
    api, _stub = make_api_with_settings()
    with pytest.raises(ApiError) as exc:
        api.handle("/no-such", {}, method="POST", body={})
    assert exc.value.status == 404
    with pytest.raises(ApiError) as exc:
        api.handle("/password", {})
    assert exc.value.status == 404


# ---- POST: /discover (plug auto-discovery) -------------------------------------


def make_api_with_discover(discover):
    return Api(LiveBuffer(5), 5.0, StubHistory(), health, discover=discover)


def test_post_discover_returns_public_fields_only():
    seen = []

    def fake_discover(timeout):
        seen.append(timeout)
        return [
            {"ip": "192.168.0.50", "dev_id": "abc123", "version": "3.3", "name": "Plug", "local_key": "SECRET"},
            {"ip": "192.168.0.51", "dev_id": "def456", "version": None, "name": "", "local_key": None},
        ]

    api = make_api_with_discover(fake_discover)
    payload = api.handle("/discover", {}, method="POST", body={"timeout_seconds": 5})
    validate("/discover", payload)
    assert seen == [5.0]
    assert payload["devices"][0] == {"ip": "192.168.0.50", "dev_id": "abc123", "version": "3.3", "name": "Plug"}
    assert "SECRET" not in json.dumps(payload)  # the local key never leaves the backend


def test_post_discover_defaults_and_no_body():
    seen = []
    api = make_api_with_discover(lambda timeout: seen.append(timeout) or [])
    assert api.handle("/discover", {}, method="POST") == {"devices": []}
    assert api.handle("/discover", {}, method="POST", body={}) == {"devices": []}
    assert seen == [8.0, 8.0]


@pytest.mark.parametrize("body", [{"timeout_seconds": 0}, {"timeout_seconds": 31}, {"timeout_seconds": "x"}, {"timeout_seconds": True}, {"bogus": 1}, ["not-an-object"]])
def test_post_discover_rejects_invalid_bodies(body):
    api = make_api_with_discover(lambda timeout: [])
    with pytest.raises(ApiError) as exc:
        api.handle("/discover", {}, method="POST", body=body)
    assert exc.value.status == 400


def test_post_discover_unavailable_is_503():
    api = make_api_with_discover(None)
    with pytest.raises(ApiError) as exc:
        api.handle("/discover", {}, method="POST", body={})
    assert exc.value.status == 503


def test_http_post_roundtrip_and_foreign_host_rejected():
    api, stub = make_api_with_settings()
    srv = make_server(api.handle, port=0, quiet=True)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        port = srv.server_address[1]
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("POST", "/config", body=json.dumps({"ip": "10.0.0.9"}), headers={"Content-Type": "application/json", "Host": "127.0.0.1"})
        resp = conn.getresponse()
        assert resp.status == 200 and json.loads(resp.read())["ip"] == "10.0.0.9"
        conn.close()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("POST", "/config", body=json.dumps({"ip": "10.0.0.10"}), headers={"Content-Type": "application/json", "Host": "evil.example"})
        resp = conn.getresponse()
        assert resp.status == 403
        resp.read()
        conn.close()
        assert stub.config_updates == [{"ip": "10.0.0.9"}]  # a foreign Host never reached the handler
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("POST", "/config", body="{not json", headers={"Content-Type": "application/json", "Host": "127.0.0.1"})
        resp = conn.getresponse()
        assert resp.status == 400
        resp.read()
        conn.close()
    finally:
        srv.shutdown()
        srv.server_close()


def test_post_config_accepts_dev_id_and_local_key_without_echoing_key():
    api, stub = make_api_with_settings()
    payload = api.handle(
        "/config",
        {},
        method="POST",
        body={"dev_id": "abc123def", "local_key": "0123456789abcdef"},
    )
    assert payload["status"] == "ok" and payload["restart_required"] is True
    assert payload["dev_id"] == "abc123def"
    assert "local_key" not in payload and "0123456789abcdef" not in json.dumps(payload)
    assert stub.config_updates == [{"dev_id": "abc123def", "local_key": "0123456789abcdef"}]


@pytest.mark.parametrize(
    "body",
    [
        {"dev_id": ""},
        {"dev_id": "has space"},
        {"dev_id": 123},
        {"local_key": ""},
        {"local_key": "a b"},
        {"local_key": None},
    ],
)
def test_post_config_rejects_invalid_device_tokens(body):
    api, stub = make_api_with_settings()
    with pytest.raises(ApiError) as exc:
        api.handle("/config", {}, method="POST", body=body)
    assert exc.value.status == 400
    assert stub.config_updates == []


def test_power_stats_endpoint():
    stats = {"date": "2026-12-24", "samples": 3, "avg_w": 200.0, "max_w": 300.0, "max_at": 123.0}
    api = Api(LiveBuffer(5), 5.0, StubHistory(), health, power_stats=lambda day: stats)
    payload = call(api, "/power-stats", date="2026-12-24")
    assert payload == stats


def test_power_stats_defaults_to_zeroes_without_provider():
    payload = call(make_api(), "/power-stats")
    assert payload["samples"] == 0 and payload["avg_w"] is None and payload["max_w"] is None


def test_live_includes_power_peak_and_reset():
    state = {"peak": {"max_w": 900.0, "max_at": 123.0}}
    api = Api(LiveBuffer(5), 5.0, StubHistory(), health, power_peak=lambda: state["peak"], reset_power_peak=lambda: state.update(peak=None))
    payload = call(api, "/live")
    assert payload["peak_w"] == 900.0 and payload["peak_at"] == 123.0
    assert api.handle("/power-peak/reset", {}, method="POST") == {"peak_w": None, "peak_at": None}
    assert call(api, "/live")["peak_w"] is None


def test_live_peak_defaults_without_provider():
    payload = call(make_api(), "/live")
    assert payload["peak_w"] is None and payload["peak_at"] is None
