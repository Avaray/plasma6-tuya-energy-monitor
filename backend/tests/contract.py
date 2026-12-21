"""Walidatory formatu odpowiedzi API (PLAN.md §3, "Format odpowiedzi").

Wspólne dla testów atrapy (tools/mock_backend.py) i przyszłego serwera
(server.py): oba muszą przechodzić te same sprawdzenia, więc nie rozjadą się.
Walidatory zgłaszają AssertionError z opisem, co jest nie tak.
"""

from __future__ import annotations

from datetime import date
from typing import Any

STATUSES = {"ok", "loading", "error"}


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _number_or_none(value: Any, what: str) -> None:
    assert value is None or _is_number(value), f"{what}: oczekiwano liczby lub null, jest {value!r}"


def _kwh(value: Any, what: str) -> None:
    assert _is_number(value) and value >= 0, f"{what}: kWh musi być liczbą >= 0, jest {value!r}"
    assert round(value, 2) == value, f"{what}: kWh nie jest zaokrąglone do 0,01: {value!r}"


def _keys(payload: Any, expected: set[str], what: str) -> None:
    assert isinstance(payload, dict), f"{what}: oczekiwano obiektu, jest {type(payload).__name__}"
    assert set(payload) == set(expected), f"{what}: klucze {sorted(payload)} zamiast {sorted(expected)}"


def _status(payload: Any, keys: set[str], what: str) -> str:
    assert isinstance(payload, dict), f"{what}: oczekiwano obiektu, jest {type(payload).__name__}"
    status = payload.get("status")
    assert status in STATUSES, f"{what}: nieznany status {status!r}"
    if status == "error":
        _keys(payload, keys | {"error"}, what)
        assert isinstance(payload["error"], str) and payload["error"], f"{what}: brak komunikatu error"
    else:
        _keys(payload, keys, what)
    return status


def _total_matches(values: list[float], total: Any, what: str) -> None:
    if not values:
        assert total is None, f"{what}: brak danych, a total_kwh = {total!r} (powinno być null)"
    else:
        assert total == round(sum(values), 2), f"{what}: total_kwh {total!r} != suma {round(sum(values), 2)}"


def check_health(payload: Any) -> None:
    keys = {"status", "device_online", "last_live_at", "last_cloud_sync_at", "last_error"}
    _keys(payload, keys, "/health")
    assert payload["status"] in {"ok", "error"}, f"/health: status {payload['status']!r}"
    assert isinstance(payload["device_online"], bool), "/health: device_online musi być bool"
    _number_or_none(payload["last_live_at"], "/health last_live_at")
    _number_or_none(payload["last_cloud_sync_at"], "/health last_cloud_sync_at")
    assert payload["last_error"] is None or isinstance(payload["last_error"], str)


def check_live(payload: Any) -> None:
    _keys(payload, {"interval_seconds", "samples"}, "/live")
    assert _is_number(payload["interval_seconds"]) and payload["interval_seconds"] > 0
    assert isinstance(payload["samples"], list), "/live: samples musi być listą"
    for sample in payload["samples"]:
        _keys(sample, {"time", "power_w", "voltage_v", "current_a"}, "/live sample")
        for key, value in sample.items():
            assert _is_number(value), f"/live sample {key}: oczekiwano liczby, jest {value!r}"
        assert sample["power_w"] >= 0 and sample["voltage_v"] >= 0 and sample["current_a"] >= 0
    times = [s["time"] for s in payload["samples"]]
    assert times == sorted(times), "/live: próbki muszą być od najstarszej do najnowszej"


def check_month(payload: Any) -> None:
    keys = {"year", "month", "status", "fetched_at", "days", "total_kwh"}
    status = _status(payload, keys, "/history/month")
    year, month = payload["year"], payload["month"]
    assert isinstance(year, int) and isinstance(month, int) and 1 <= month <= 12
    if status == "error":
        return
    if status == "loading":
        assert payload["fetched_at"] is None and payload["days"] == [] and payload["total_kwh"] is None, (
            "/history/month: status loading wymaga fetched_at=null, days=[], total_kwh=null"
        )
        return
    assert _is_number(payload["fetched_at"]), "/history/month: fetched_at musi być liczbą"
    assert isinstance(payload["days"], list)
    previous = None
    for item in payload["days"]:
        _keys(item, {"date", "kwh"}, "/history/month day")
        assert isinstance(item["date"], str)
        day = date.fromisoformat(item["date"])
        assert item["date"] == day.isoformat(), f"zły format daty: {item['date']!r}"
        assert (day.year, day.month) == (year, month), f"dzień {day} spoza miesiąca {year}-{month:02d}"
        assert previous is None or day > previous, "dni muszą rosnąć i nie mogą się powtarzać"
        previous = day
        _kwh(item["kwh"], f"dzień {item['date']}")
    _total_matches([d["kwh"] for d in payload["days"]], payload["total_kwh"], "/history/month")


def check_year(payload: Any) -> None:
    keys = {"year", "status", "fetched_at", "months", "total_kwh"}
    status = _status(payload, keys, "/history/year")
    assert isinstance(payload["year"], int)
    if status == "error":
        return
    if status == "loading":
        assert payload["fetched_at"] is None and payload["months"] == [] and payload["total_kwh"] is None, (
            "/history/year: status loading wymaga fetched_at=null, months=[], total_kwh=null"
        )
        return
    assert _is_number(payload["fetched_at"])
    months = payload["months"]
    assert isinstance(months, list) and len(months) == 12, "/history/year: zawsze 12 miesięcy"
    for expected, item in enumerate(months, start=1):
        _keys(item, {"month", "kwh"}, "/history/year month")
        assert item["month"] == expected, f"miesiące muszą być po kolei, jest {item['month']} zamiast {expected}"
        if item["kwh"] is not None:
            _kwh(item["kwh"], f"miesiąc {expected}")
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
        assert payload["fetched_at"] is None and payload["first_month"] is None, (
            "/history/range: status loading wymaga fetched_at=null i first_month=null"
        )
        return
    assert _is_number(payload["fetched_at"]), "/history/range: fetched_at musi być liczbą"
    first = payload["first_month"]
    if first is not None:
        _keys(first, {"year", "month"}, "/history/range first_month")
        assert isinstance(first["year"], int) and not isinstance(first["year"], bool)
        assert isinstance(first["month"], int) and not isinstance(first["month"], bool)
        assert 2000 <= first["year"] <= 2100 and 1 <= first["month"] <= 12, f"zły miesiąc: {first}"


VALIDATORS = {
    "/health": check_health,
    "/live": check_live,
    "/history/month": check_month,
    "/history/year": check_year,
    "/history/total": check_total,
    "/history/range": check_range,
}


def validate(path: str, payload: Any) -> None:
    assert path in VALIDATORS, f"brak walidatora dla {path}"
    VALIDATORS[path](payload)
