"""Checks that the contract validators really catch errors (are not empty)."""

import copy

import pytest
from contract import validate

GOOD = {
    "/health": {"status": "ok", "device_online": True, "configured": True, "last_live_at": 1.0, "last_cloud_sync_at": None, "last_error": None},
    "/live": {"interval_seconds": 5, "samples": [{"time": 1.0, "power_w": 10.0, "voltage_v": 230.0, "current_a": 0.04}, {"time": 6.0, "power_w": 12.0, "voltage_v": 230.0, "current_a": 0.05}], "peak_w": 12.0, "peak_at": 6.0},
    "/history/month": {"year": 2026, "month": 12, "status": "ok", "fetched_at": 1.0, "days": [{"date": "2026-12-19", "kwh": 3.12}, {"date": "2026-12-20", "kwh": 1.07}], "total_kwh": 4.19},
    "/history/year": {"year": 2026, "status": "ok", "fetched_at": 1.0, "months": [{"month": m, "kwh": None if m < 11 else 2.5} for m in range(1, 13)], "total_kwh": 5.0},
    "/history/day": {"date": "2026-12-19", "status": "ok", "fetched_at": 1.0, "total_kwh": 0.05, "hours": [{"hour": h, "kwh": (0.02 if h == 14 else 0.03 if h == 15 else None)} for h in range(24)]},
    "/discover": {"devices": [{"ip": "192.168.0.50", "dev_id": "abc123", "version": "3.3", "name": ""}]},
    "/history/total": {"status": "ok", "fetched_at": 1.0, "total_kwh": 12.5},
    "/history/range": {"status": "ok", "fetched_at": 1.0, "first_month": {"year": 2025, "month": 11}},
}


def broken(path, mutate):
    payload = copy.deepcopy(GOOD[path])
    mutate(payload)
    return path, payload


@pytest.mark.parametrize("path", GOOD)
def test_good_payloads_pass(path):
    validate(path, GOOD[path])


def test_loading_and_error_variants_pass():
    validate("/history/month", {"year": 2026, "month": 1, "status": "loading", "fetched_at": None, "days": [], "total_kwh": None})
    validate("/history/month", {"year": 2026, "month": 1, "status": "error", "fetched_at": None, "days": [], "total_kwh": None, "error": "boom"})
    validate("/history/year", {"year": 2026, "status": "loading", "fetched_at": None, "months": [], "total_kwh": None})
    validate("/history/total", {"status": "loading", "fetched_at": None, "total_kwh": None})
    validate("/history/range", {"status": "loading", "fetched_at": None, "first_month": None})
    validate("/history/day", {"date": "2026-12-19", "status": "loading", "fetched_at": None, "hours": [], "total_kwh": None})
    validate("/history/day", {"date": "2026-12-19", "status": "ok", "fetched_at": 1.0, "hours": [{"hour": h, "kwh": None} for h in range(24)], "total_kwh": None})  # no data
    validate("/history/range", {"status": "ok", "fetched_at": 1.0, "first_month": None})  # no data
    validate("/history/range", {"status": "error", "fetched_at": None, "first_month": None, "error": "x"})


BAD = [
    broken("/health", lambda p: p.pop("last_error")),
    broken("/health", lambda p: p.update(device_online="yes")),
    broken("/health", lambda p: p.pop("configured")),
    broken("/health", lambda p: p.update(configured="no")),
    broken("/live", lambda p: p["samples"].reverse()),
    broken("/live", lambda p: p["samples"][0].update(power_w=-1)),
    broken("/live", lambda p: p["samples"][0].pop("current_a")),
    broken("/history/month", lambda p: p.update(extra=1)),
    broken("/history/month", lambda p: p.update(status="kaput")),
    broken("/history/month", lambda p: p.update(total_kwh=4.2)),
    broken("/history/month", lambda p: p["days"].reverse()),
    broken("/history/month", lambda p: p["days"][0].update(date="2026-11-30")),
    broken("/history/month", lambda p: p["days"][0].update(date="20261219")),
    broken("/history/month", lambda p: p["days"][0].update(kwh=3.123)),
    broken("/history/month", lambda p: p.update(days=[], total_kwh=0.0)),
    broken("/history/month", lambda p: p.update(status="loading")),
    broken("/history/month", lambda p: p.update(status="error")),
    broken("/history/year", lambda p: p["months"].pop()),
    broken("/history/year", lambda p: p["months"].reverse()),
    broken("/history/year", lambda p: p.update(total_kwh=9.9)),
    broken("/history/total", lambda p: p.update(total_kwh=-1.0)),
    broken("/history/total", lambda p: p.pop("fetched_at")),
    broken("/history/range", lambda p: p.update(first_month={"year": 2025, "month": 13})),
    broken("/history/range", lambda p: p.update(first_month={"year": 2025})),
    broken("/history/range", lambda p: p.update(first_month="2025-11")),
    broken("/history/range", lambda p: p.update(first_month={"year": "2025", "month": 11})),
    broken("/history/day", lambda p: p["hours"].pop()),
    broken("/history/day", lambda p: p["hours"][0].update(hour=1)),
    broken("/history/day", lambda p: p.update(total_kwh=0.06)),
    broken("/history/day", lambda p: p.update(date="19.12.2026")),
    broken("/history/day", lambda p: p["hours"][14].update(kwh=0.021)),
    broken("/discover", lambda p: p["devices"][0].update(local_key="secret")),
    broken("/discover", lambda p: p["devices"][0].pop("dev_id")),
    broken("/history/range", lambda p: p.update(status="loading")),
    broken("/history/range", lambda p: p.update(fetched_at=None)),
]


@pytest.mark.parametrize("path, payload", BAD)
def test_bad_payloads_are_rejected(path, payload):
    with pytest.raises(AssertionError):
        validate(path, payload)


def test_unknown_path_is_rejected():
    with pytest.raises(AssertionError):
        validate("/no-such", {})
