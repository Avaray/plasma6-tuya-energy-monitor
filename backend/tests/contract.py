"""Validators for the API response format (docs/PROJECT.md, "HTTP API").

Shared by the mock tests (tools/mock_backend.py) and the (future) server
(server.py): both must pass the same checks so they do not drift apart.
Validators raise AssertionError describing what is wrong.
"""

from __future__ import annotations

from datetime import date
from typing import Any

STATUSES = {"ok", "loading", "error"}


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _number_or_none(value: Any, what: str) -> None:
    assert value is None or _is_number(value), f"{what}: expected a number or null, got {value!r}"


def _kwh(value: Any, what: str) -> None:
    assert _is_number(value) and value >= 0, f"{what}: kWh must be a number >= 0, got {value!r}"
    assert round(value, 2) == value, f"{what}: kWh is not rounded to 0.01: {value!r}"


def _keys(payload: Any, expected: set[str], what: str) -> None:
    assert isinstance(payload, dict), f"{what}: expected an object, got {type(payload).__name__}"
    assert set(payload) == set(expected), f"{what}: keys {sorted(payload)} instead of {sorted(expected)}"


def _status(payload: Any, keys: set[str], what: str) -> str:
    assert isinstance(payload, dict), f"{what}: expected an object, got {type(payload).__name__}"
    status = payload.get("status")
    assert status in STATUSES, f"{what}: unknown status {status!r}"
    if status == "error":
        _keys(payload, keys | {"error"}, what)
        assert isinstance(payload["error"], str) and payload["error"], f"{what}: missing error message"
    else:
        _keys(payload, keys, what)
    return status


def _total_matches(values: list[float], total: Any, what: str) -> None:
    if not values:
        assert total is None, f"{what}: no data, but total_kwh = {total!r} (should be null)"
    else:
        assert total == round(sum(values), 2), f"{what}: total_kwh {total!r} != sum of {round(sum(values), 2)}"


def check_health(payload: Any) -> None:
    keys = {"status", "device_online", "configured", "last_live_at", "last_cloud_sync_at", "last_error"}
    _keys(payload, keys, "/health")
    assert payload["status"] in {"ok", "error"}, f"/health: status {payload['status']!r}"
    assert isinstance(payload["device_online"], bool), "/health: device_online must be a bool"
    assert isinstance(payload["configured"], bool), "/health: configured must be a bool"
    _number_or_none(payload["last_live_at"], "/health last_live_at")
    _number_or_none(payload["last_cloud_sync_at"], "/health last_cloud_sync_at")
    assert payload["last_error"] is None or isinstance(payload["last_error"], str)


def check_live(payload: Any) -> None:
    _keys(payload, {"interval_seconds", "samples", "peak_w", "peak_at"}, "/live")
    _number_or_none(payload["peak_w"], "/live peak_w")
    _number_or_none(payload["peak_at"], "/live peak_at")
    assert _is_number(payload["interval_seconds"]) and payload["interval_seconds"] > 0
    assert isinstance(payload["samples"], list), "/live: samples must be a list"
    for sample in payload["samples"]:
        _keys(sample, {"time", "power_w", "voltage_v", "current_a"}, "/live sample")
        for key, value in sample.items():
            assert _is_number(value), f"/live sample {key}: expected a number, got {value!r}"
        assert sample["power_w"] >= 0 and sample["voltage_v"] >= 0 and sample["current_a"] >= 0
    times = [s["time"] for s in payload["samples"]]
    assert times == sorted(times), "/live: samples must be from oldest to newest"


def check_month(payload: Any) -> None:
    keys = {"year", "month", "status", "fetched_at", "days", "total_kwh"}
    status = _status(payload, keys, "/history/month")
    year, month = payload["year"], payload["month"]
    assert isinstance(year, int) and isinstance(month, int) and 1 <= month <= 12
    if status == "error":
        return
    if status == "loading":
        assert payload["fetched_at"] is None and payload["days"] == [] and payload["total_kwh"] is None, "/history/month: status loading requires fetched_at=null, days=[], total_kwh=null"
        return
    assert _is_number(payload["fetched_at"]), "/history/month: fetched_at must be a number"
    assert isinstance(payload["days"], list)
    previous = None
    for item in payload["days"]:
        _keys(item, {"date", "kwh"}, "/history/month day")
        assert isinstance(item["date"], str)
        day = date.fromisoformat(item["date"])
        assert item["date"] == day.isoformat(), f"bad date format: {item['date']!r}"
        assert (day.year, day.month) == (year, month), f"day {day} outside month {year}-{month:02d}"
        assert previous is None or day > previous, "days must increase and must not repeat"
        previous = day
        _kwh(item["kwh"], f"day {item['date']}")
    _total_matches([d["kwh"] for d in payload["days"]], payload["total_kwh"], "/history/month")


def check_year(payload: Any) -> None:
    keys = {"year", "status", "fetched_at", "months", "total_kwh"}
    status = _status(payload, keys, "/history/year")
    assert isinstance(payload["year"], int)
    if status == "error":
        return
    if status == "loading":
        assert payload["fetched_at"] is None and payload["months"] == [] and payload["total_kwh"] is None, "/history/year: status loading requires fetched_at=null, months=[], total_kwh=null"
        return
    assert _is_number(payload["fetched_at"])
    months = payload["months"]
    assert isinstance(months, list) and len(months) == 12, "/history/year: always 12 months"
    for expected, item in enumerate(months, start=1):
        _keys(item, {"month", "kwh"}, "/history/year month")
        assert item["month"] == expected, f"months must be in order, got {item['month']} instead of {expected}"
        if item["kwh"] is not None:
            _kwh(item["kwh"], f"month {expected}")
    _total_matches([m["kwh"] for m in months if m["kwh"] is not None], payload["total_kwh"], "/history/year")


def check_total(payload: Any) -> None:
    status = _status(payload, {"status", "fetched_at", "total_kwh"}, "/history/total")
    if status == "error":
        return
    if status == "loading":
        assert payload["fetched_at"] is None and payload["total_kwh"] is None
        return
    assert _is_number(payload["fetched_at"])
    _kwh(payload["total_kwh"], "/history/total")


def check_range(payload: Any) -> None:
    status = _status(payload, {"status", "fetched_at", "first_month"}, "/history/range")
    if status == "error":
        return
    if status == "loading":
        assert payload["fetched_at"] is None and payload["first_month"] is None, "/history/range: status loading requires fetched_at=null and first_month=null"
        return
    assert _is_number(payload["fetched_at"]), "/history/range: fetched_at must be a number"
    first = payload["first_month"]
    if first is not None:
        _keys(first, {"year", "month"}, "/history/range first_month")
        assert isinstance(first["year"], int) and not isinstance(first["year"], bool)
        assert isinstance(first["month"], int) and not isinstance(first["month"], bool)
        assert 2000 <= first["year"] <= 2100 and 1 <= first["month"] <= 12, f"bad month: {first}"


def check_day(payload: Any) -> None:
    keys = {"date", "status", "fetched_at", "hours", "total_kwh"}
    status = _status(payload, keys, "/history/day")
    assert isinstance(payload["date"], str)
    try:
        day = date.fromisoformat(payload["date"])
    except ValueError:
        raise AssertionError(f"bad date format: {payload['date']!r}") from None
    assert payload["date"] == day.isoformat(), f"bad date format: {payload['date']!r}"
    if status == "error":
        return
    if status == "loading":
        assert payload["fetched_at"] is None and payload["hours"] == [] and payload["total_kwh"] is None, "/history/day: status loading requires fetched_at=null, hours=[], total_kwh=null"
        return
    assert _is_number(payload["fetched_at"]), "/history/day: fetched_at must be a number"
    hours = payload["hours"]
    assert isinstance(hours, list) and len(hours) == 24, "/history/day: always 24 hours"
    present = []
    for expected, item in enumerate(hours):
        _keys(item, {"hour", "kwh"}, "/history/day hour")
        assert item["hour"] == expected, f"/history/day: hours must be in order 0-23, got {item['hour']!r} at position {expected}"
        if item["kwh"] is not None:
            _kwh(item["kwh"], f"hour {expected}")
            present.append(item["kwh"])
    _total_matches(present, payload["total_kwh"], "/history/day")


def check_discover(payload: Any) -> None:
    _keys(payload, {"devices"}, "/discover")
    assert isinstance(payload["devices"], list), "/discover: devices must be a list"
    for item in payload["devices"]:
        _keys(item, {"ip", "dev_id", "version", "name"}, "/discover device")
        assert isinstance(item["ip"], str) and item["ip"], "/discover: ip must be a non-empty string"
        assert isinstance(item["dev_id"], str) and item["dev_id"], "/discover: dev_id must be a non-empty string"
        assert item["version"] is None or isinstance(item["version"], str)
        assert isinstance(item["name"], str)


def check_power_stats(payload: Any) -> None:
    _keys(payload, {"date", "samples", "avg_w", "max_w", "max_at"}, "/power-stats")
    assert isinstance(payload["date"], str)
    day = date.fromisoformat(payload["date"])
    assert payload["date"] == day.isoformat(), f"bad date format: {payload['date']!r}"
    samples = payload["samples"]
    assert isinstance(samples, int) and not isinstance(samples, bool) and samples >= 0
    if samples == 0:
        assert payload["avg_w"] is None and payload["max_w"] is None and payload["max_at"] is None, "/power-stats: no samples requires null avg/max"
        return
    _number_or_none(payload["avg_w"], "/power-stats avg_w")
    _number_or_none(payload["max_w"], "/power-stats max_w")
    _number_or_none(payload["max_at"], "/power-stats max_at")
    assert payload["avg_w"] is not None and payload["max_w"] is not None and payload["max_at"] is not None
    assert 0 <= payload["avg_w"] <= payload["max_w"], "/power-stats: avg must be between 0 and max"


VALIDATORS = {
    "/health": check_health,
    "/live": check_live,
    "/power-stats": check_power_stats,
    "/history/month": check_month,
    "/history/day": check_day,
    "/history/year": check_year,
    "/history/total": check_total,
    "/history/range": check_range,
    "/discover": check_discover,
}


def validate(path: str, payload: Any) -> None:
    assert path in VALIDATORS, f"no validator for {path}"
    VALIDATORS[path](payload)
