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
    UnavailableHistory,
    host_allowed,
    int_param,
    make_server,
)


class StubHistory:
    """Zwraca poprawne odpowiedzi (kontrakt z PLAN.md §3) i zapamiętuje wywołania."""

    def __init__(self):
        self.calls = []

    def month(self, year, month):
        self.calls.append(("month", year, month))
        return {"year": year, "month": month, "status": "ok", "fetched_at": 1.0,
                "days": [{"date": f"{year}-{month:02d}-01", "kwh": 1.5}], "total_kwh": 1.5}

    def year(self, year):
        self.calls.append(("year", year))
        return {"year": year, "status": "ok", "fetched_at": 1.0,
                "months": [{"month": m, "kwh": None} for m in range(1, 13)], "total_kwh": None}

    def total(self):
        self.calls.append(("total",))
        return {"status": "ok", "fetched_at": 1.0, "total_kwh": 10.0}

    def data_range(self):
        self.calls.append(("range",))
        return {"status": "ok", "fetched_at": 1.0, "first_month": {"year": 2025, "month": 11}}


def health():
    return {"status": "ok", "device_online": True, "last_live_at": 1.0,
            "last_cloud_sync_at": None, "last_error": None}


def make_api(history=None, samples=30):
    buf = LiveBuffer(50)
    for i in range(samples):
        buf.append(Sample(time=float(i), power_w=100.0 + i, voltage_v=230.0, current_a=0.5))
    return Api(buf, 5.0, history or StubHistory(), health)


def call(api, path, **query):
    payload = api.handle(path, {k: [str(v)] for k, v in query.items()})
    validate(path, payload)
    return payload


# ---- trasowanie -------------------------------------------------------------


def test_live_reads_buffer():
    api = make_api(samples=30)
    live = call(api, "/live", n=5)
    assert [s["time"] for s in live["samples"]] == [25.0, 26.0, 27.0, 28.0, 29.0]
    assert live["interval_seconds"] == 5.0
    assert len(call(api, "/live")["samples"]) == 24  # domyślnie 24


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
    assert call(api, "/history/range")["first_month"] == {"year": 2025, "month": 11}
    assert history.calls == [("month", 2026, 12), ("year", 2026), ("total",), ("range",)]


@pytest.mark.parametrize(
    "path, query, status",
    [
        ("/nie-ma", {}, 404),
        ("/live", {"n": 0}, 400),
        ("/live", {"n": "abc"}, 400),
        ("/history/month", {"year": 2026}, 400),
        ("/history/month", {"year": 2026, "month": 13}, 400),
        ("/history/year", {"year": 1999}, 400),
    ],
)
def test_api_errors(path, query, status):
    with pytest.raises(ApiError) as exc:
        make_api().handle(path, {k: [str(v)] for k, v in query.items()})
    assert exc.value.status == status


def test_unavailable_history_matches_contract():
    api = make_api(UnavailableHistory("brak chmury"))
    assert call(api, "/history/month", year=2026, month=1)["error"] == "brak chmury"
    assert call(api, "/history/year", year=2026)["status"] == "error"
    assert call(api, "/history/total")["status"] == "error"
    assert call(api, "/history/range")["status"] == "error"


def test_int_param_default_and_bounds():
    assert int_param({}, "n", default=7, lo=1, hi=9) == 7
    assert int_param({"n": ["3"]}, "n", lo=1, hi=9) == 3
    with pytest.raises(ApiError):
        int_param({}, "n", lo=1, hi=9)


# ---- nagłówek Host ----------------------------------------------------------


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
        urllib.request.urlopen(f"{base}/nie-ma")
    assert exc.value.code == 404


def test_foreign_host_header_is_rejected(server):
    port = server.server_address[1]
    status, body = raw_get(server, "/live", f"evil.example:{port}")
    assert status == 403 and "Host" in body["error"]
    assert raw_get(server, "/health", f"localhost:{port}")[0] == 200


def test_unexpected_exception_gives_500_and_server_survives():
    class Broken(StubHistory):
        def total(self):
            raise RuntimeError("awaria")

    api = make_api(Broken())
    srv = make_server(api.handle, port=0, quiet=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        status, body = raw_get(srv, "/history/total", f"127.0.0.1:{port}")
        assert status == 500 and body == {"error": "Błąd wewnętrzny backendu"}
        assert raw_get(srv, "/health", f"127.0.0.1:{port}")[0] == 200
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.0.5", "example.com", ""])
def test_non_local_host_is_refused(host):
    with pytest.raises(ValueError):
        make_server(make_api().handle, host=host, port=0)
