import json
import threading
import urllib.error
import urllib.request
from datetime import date, datetime

import pytest
from contract import validate
from mock_backend import ApiError, MockState, create_server

NOW = datetime(2026, 12, 20, 15, 30).timestamp()


class Clock:
    def __init__(self, t=NOW):
        self.t = t

    def __call__(self):
        return self.t


def make_state(**kwargs):
    kwargs.setdefault("clock", Clock())
    kwargs.setdefault("since", date(2026, 3, 15))
    return MockState(**kwargs)


def handle(state, path, **query):
    payload = state.handle(path, {k: [str(v)] for k, v in query.items()})
    validate(path, payload)  # every mock response must satisfy the contract in docs/PROJECT.md
    return payload


def test_health_online():
    h = handle(make_state(), "/health")
    assert set(h) == {"status", "device_online", "configured", "last_live_at", "last_cloud_sync_at", "last_error"}
    assert h["configured"] is True
    assert h["device_online"] is True and h["last_error"] is None
    assert h["last_live_at"] == pytest.approx(NOW, abs=1)


def test_live_shape_and_order():
    live = handle(make_state(), "/live", n=24)
    assert live["interval_seconds"] == 5.0
    samples = live["samples"]
    assert len(samples) == 24
    assert all(set(s) == {"time", "power_w", "voltage_v", "current_a"} for s in samples)
    times = [s["time"] for s in samples]
    assert times == sorted(times)
    assert all(s["power_w"] >= 0 for s in samples)


def test_live_default_n_and_capacity_limit():
    state = make_state(buffer_minutes=1)  # 12 samples
    assert len(handle(state, "/live")["samples"]) == 12
    assert len(handle(state, "/live", n=500)["samples"]) == 12


def test_tick_adds_a_sample():
    clock = Clock()
    state = make_state(clock=clock)
    before = handle(state, "/live", n=1)["samples"][0]["time"]
    clock.t += 5
    state.tick()
    assert handle(state, "/live", n=1)["samples"][0]["time"] > before


@pytest.mark.parametrize("n", [0, -3, "abc", 10**7])
def test_live_rejects_bad_n(n):
    with pytest.raises(ApiError) as exc:
        handle(make_state(), "/live", n=n)
    assert exc.value.status == 400


def test_offline_mode():
    state = make_state(offline=True)
    assert handle(state, "/live")["samples"] == []
    h = handle(state, "/health")
    assert h["device_online"] is False and h["last_live_at"] is None and h["last_error"]
    state.tick()  # offline: it appends nothing
    assert handle(state, "/live")["samples"] == []


def test_current_month():
    m = handle(make_state(), "/history/month", year=2026, month=12)
    assert m["status"] == "ok" and (m["year"], m["month"]) == (2026, 12)
    dates = [d["date"] for d in m["days"]]
    assert dates == sorted(dates) and dates
    assert all("2026-12-01" <= d <= "2026-12-20" for d in dates)
    assert all(isinstance(d["kwh"], float) and d["kwh"] >= 0 for d in m["days"])
    assert m["total_kwh"] == round(sum(d["kwh"] for d in m["days"]), 2)


def test_history_is_deterministic():
    a = handle(make_state(), "/history/month", year=2026, month=11)
    b = handle(make_state(), "/history/month", year=2026, month=11)
    assert a["days"] == b["days"]


def test_months_outside_device_lifetime_have_no_data():
    state = make_state()
    for year, month in ((2026, 1), (2027, 1)):  # before the device was added / the future
        m = handle(state, "/history/month", year=year, month=month)
        assert m["status"] == "ok" and m["days"] == [] and m["total_kwh"] is None


def test_some_days_are_missing_or_zero():
    # a full month includes days with no data (no entry) and days with 0 kWh
    days = handle(make_state(since=date(2025, 1, 1)), "/history/year", year=2025)
    assert len(days["months"]) == 12
    state = make_state(since=date(2025, 1, 1))
    all_days = [d for m in range(1, 13) for d in state.month_days(2025, m)]
    assert any(k == 0.0 for _, k in all_days)
    assert len(all_days) < 365


def test_year_shape_and_nulls():
    y = handle(make_state(), "/history/year", year=2026)
    assert y["status"] == "ok" and [m["month"] for m in y["months"]] == list(range(1, 13))
    by_month = {m["month"]: m["kwh"] for m in y["months"]}
    assert by_month[1] is None and by_month[2] is None  # before since
    assert by_month[3] is not None and by_month[12] is not None
    assert y["total_kwh"] == round(sum(v for v in by_month.values() if v is not None), 2)
    empty = handle(make_state(), "/history/year", year=2027)
    assert all(m["kwh"] is None for m in empty["months"]) and empty["total_kwh"] is None


def test_year_matches_months():
    state = make_state()
    y = {m["month"]: m["kwh"] for m in handle(state, "/history/year", year=2026)["months"]}
    for month in (3, 7, 11, 12):
        assert y[month] == handle(state, "/history/month", year=2026, month=month)["total_kwh"]


def test_total_matches_year_sum():
    state = make_state(since=date(2026, 1, 1))
    total = handle(state, "/history/total")
    year = handle(state, "/history/year", year=2026)
    assert total["status"] == "ok" and total["total_kwh"] == pytest.approx(year["total_kwh"], abs=0.02)


def test_loading_then_ok():
    clock = Clock()
    state = make_state(clock=clock, loading_delay=10)
    first = handle(state, "/history/month", year=2026, month=11)
    assert first["status"] == "loading"
    assert first["fetched_at"] is None and first["days"] == [] and first["total_kwh"] is None
    clock.t += 5
    assert handle(state, "/history/month", year=2026, month=11)["status"] == "loading"
    clock.t += 6
    assert handle(state, "/history/month", year=2026, month=11)["status"] == "ok"
    # another month has its own counter
    assert handle(state, "/history/month", year=2026, month=10)["status"] == "loading"


@pytest.mark.parametrize(
    "path, query, status",
    [
        ("/no-such", {}, 404),
        ("/history/month", {"year": 2026}, 400),
        ("/history/month", {"year": 2026, "month": 13}, 400),
        ("/history/month", {"year": "x", "month": 1}, 400),
        ("/history/year", {}, 400),
        ("/history/day", {}, 400),
        ("/history/day", {"date": "19.12.2026"}, 400),
        ("/history/day", {"date": "2026-02-30"}, 400),
    ],
)
def test_errors(path, query, status):
    with pytest.raises(ApiError) as exc:
        handle(make_state(), path, **query)
    assert exc.value.status == status


def test_http_roundtrip():
    server = create_server(make_state(), port=0, quiet=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        with urllib.request.urlopen(f"{base}/live?n=3") as resp:
            assert resp.status == 200
            assert resp.headers["Content-Type"].startswith("application/json")
            assert len(json.load(resp)["samples"]) == 3
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(f"{base}/history/month?year=2026")
        assert exc.value.code == 400
        assert "month" in json.load(exc.value)["error"]
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(f"{base}/no-such")
        assert exc.value.code == 404
    finally:
        server.shutdown()
        server.server_close()


def test_history_day_hours_sum_to_the_daily_total():
    state = make_state()
    month_days = {d["date"]: d["kwh"] for d in handle(state, "/history/month", year=2026, month=12)["days"]}
    day_iso = next(d for d, kwh in month_days.items() if kwh > 0)  # first day with a positive total
    payload = handle(state, "/history/day", date=day_iso)
    assert payload["status"] == "ok" and payload["date"] == day_iso
    assert len(payload["hours"]) == 24
    assert payload["total_kwh"] == month_days[day_iso]  # hours add up to the same day total
    present = [h["kwh"] for h in payload["hours"] if h["kwh"] is not None]
    assert payload["total_kwh"] == round(sum(present), 2)
    assert present and max(present) > min(present)  # a varied day, not a flat line


def test_history_day_before_the_device_existed_has_no_data():
    payload = handle(make_state(), "/history/day", date="2026-01-10")
    assert payload["status"] == "ok" and payload["total_kwh"] is None
    assert all(h["kwh"] is None for h in payload["hours"])


def test_range_is_the_month_the_device_was_added():
    state = make_state(since=date(2026, 3, 15))
    result = handle(state, "/history/range")
    assert result["status"] == "ok" and result["first_month"] == {"year": 2026, "month": 3}
    default = handle(make_state(), "/history/range")["first_month"]
    assert (default["year"], default["month"]) == (2026, 3)


def test_range_can_be_simulated_as_loading():
    clock = Clock()
    state = make_state(clock=clock, loading_delay=10)
    assert handle(state, "/history/range")["status"] == "loading"
    clock.t += 11
    assert handle(state, "/history/range")["status"] == "ok"
