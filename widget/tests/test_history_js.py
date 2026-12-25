"""Tests of the history logic (contents/code/history.js) in the Qt JS engine, without Plasma.

Requires PySide6 (widget/requirements-dev.txt); without it the tests are skipped.
"""

import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6.QtQml")

from PySide6.QtQml import QJSEngine

JS = Path(__file__).resolve().parents[1] / "io.github.avaray.plasma6tuyaenergymonitor" / "contents" / "code" / "history.js"
NBSP = "\u00a0"
TODAY = {"year": 2026, "month": 12, "day": 20}  # Sunday


@pytest.fixture(scope="module")
def call():
    engine = QJSEngine()
    # ".pragma library" is QML syntax, not plain JS, so we strip it for the test
    result = engine.evaluate(JS.read_text(encoding="utf-8").replace(".pragma library", "", 1))
    assert not result.isError(), result.toString()

    def run(name, *args):
        value = engine.evaluate(f"JSON.stringify({name}.apply(null, {json.dumps(list(args))}))")
        assert not value.isError(), value.toString()
        text = value.toString()
        return None if text == "undefined" else json.loads(text)

    return run


# ---- dates and navigation -----------------------------------------------------------


def test_currency_list_matches_settings_dropdown():
    engine = QJSEngine()
    result = engine.evaluate(JS.read_text(encoding="utf-8").replace(".pragma library", "", 1) + "\nJSON.stringify(CURRENCIES)")
    assert not result.isError(), result.toString()
    assert json.loads(result.toString()) == [
        "€",
        "$",
        "£",
        "CHF",
        "kr.",
        "Kč",
        "Ft.",
        "zł",
        "₺",
        "₴",
        "₸",
        "Rbl",
        "лв.",
    ]


def test_tr_translates_pl_and_substitutes_placeholders(call):
    assert call("tr", "pl", "Socket online") == "Gniazdko online"
    assert call("tr", "pl", "Today: %1%2", "X", "Y") == "Dziś: XY"
    assert call("tr", "pl", "live: %1 · cloud: %2", "a", "b") == "live: a · chmura: b"
    assert call("tr", "en", "Socket online") == "Socket online"
    assert call("tr", "pl", "No such source string") == "No such source string"
    assert call("tr", "pl", "Max: %1 (%2)", "0,62 kWh", "14:00") == "Maks.: 0,62 kWh (14:00)"
    assert call("tr", "pl", "(avg %1 W · max %2 W)", 84, 412) == "(śr. 84 W · maks. 412 W)"
    assert call("tr", "pl", "Today avg power: %1 W · max: %2 W (%3)", 84, 412, "14:02") == "Śr. moc dziś: 84 W · maks.: 412 W (14:02)"


def test_month_and_weekday_names_follow_lang_arg(call):
    assert call("monthTitle", 2026, 12) == "December 2026"
    assert call("monthTitle", 2026, 12, "pl") == "grudzień 2026"
    assert call("monthName", 1, "pl") == "styczeń"
    assert call("weekdayName", 2026, 12, 20, "pl") == "nd"  # Sunday
    assert call("weekdayName", 2026, 12, 20, "en") == "Su"


def test_format_kwh_uses_lang_decimal_and_no_data_text(call):
    assert call("formatKwh", 1.5) == "1.50\u00a0kWh"
    assert call("formatKwh", 1.5, "pl") == "1,50\u00a0kWh"
    assert call("formatKwh", None) == "no data"
    assert call("formatKwh", None, "pl") == "brak danych"
    assert call("formatMoney", 2.5, "zł", "pl") == "2,50\u00a0zł"


def test_month_title_and_name(call):
    assert call("monthTitle", 2026, 12) == "December 2026"
    assert call("monthTitle", 2027, 1) == "January 2027"
    assert call("monthName", 4) == "April"


@pytest.mark.parametrize("year, month, expected", [(2026, 12, 31), (2026, 2, 28), (2024, 2, 29), (2026, 4, 30)])
def test_days_in_month(call, year, month, expected):
    assert call("daysInMonth", year, month) == expected


@pytest.mark.parametrize(
    "year, month, delta, expected",
    [
        (2026, 12, 1, (2027, 1)),
        (2026, 1, -1, (2025, 12)),
        (2026, 5, -17, (2024, 12)),
        (2026, 5, 12, (2027, 5)),
        (2026, 5, 0, (2026, 5)),
    ],
)
def test_shift_month(call, year, month, delta, expected):
    moved = call("shiftMonth", year, month, delta)
    assert (moved["year"], moved["month"]) == expected


def test_can_shift_month_respects_limits(call):
    low, high = {"year": 2025, "month": 11}, {"year": 2026, "month": 12}
    assert call("canShiftMonth", 2026, 12, -1, low, high) is True
    assert call("canShiftMonth", 2026, 12, 1, low, high) is False  # past max
    assert call("canShiftMonth", 2025, 11, -1, low, high) is False  # past min
    assert call("canShiftMonth", 2026, 12, -12, low, high) is True  # a year back
    assert call("canShiftMonth", 2026, 12, 1, None, None) is True  # no limits


def test_weekday_name(call):
    assert call("weekdayName", 2026, 12, 20) == "Su"
    assert call("weekdayName", 2026, 12, 21) == "Mo"
    assert call("weekdayName", 2026, 12, 24) == "Th"


# ---- formatting ---------------------------------------------------------------


@pytest.mark.parametrize(
    "kwh, expected",
    [
        (3.12, f"3.12{NBSP}kWh"),
        (0, f"0.00{NBSP}kWh"),
        (0.04, f"0.04{NBSP}kWh (40{NBSP}Wh)"),
        (0.1, f"0.10{NBSP}kWh"),
        (1234.5, f"1{NBSP}234.50{NBSP}kWh"),
        (1.005, f"1.01{NBSP}kWh"),
        (None, "no data"),
    ],
)
def test_format_kwh(call, kwh, expected):
    assert call("formatKwh", kwh) == expected


@pytest.mark.parametrize(
    "value, symbol, expected",
    [
        (4.056, "zł", f"4.06{NBSP}zł"),
        (0, "zł", f"0.00{NBSP}zł"),
        (1234567.891, "zł", f"1{NBSP}234{NBSP}567.89{NBSP}zł"),
        (12.5, "", "12.50"),
        (None, "zł", "—"),
    ],
)
def test_format_money(call, value, symbol, expected):
    assert call("formatMoney", value, symbol) == expected


@pytest.mark.parametrize(
    "kwh, price, expected",
    [(3.12, 1.3, 4.06), (0, 1.3, 0), (10, 0.7421, 7.42), (None, 1.3, None), (3.12, None, None), (3.12, -1, None), (3.12, 0, 0)],
)
def test_day_cost(call, kwh, price, expected):
    assert call("dayCost", kwh, price) == expected


# ---- day rows ----------------------------------------------------------------


def day(date, kwh):
    return {"date": date, "kwh": kwh}


def test_current_month_rows_stop_at_today(call):
    days = [day("2026-12-17", 3.0), day("2026-12-19", 0), day("2026-12-20", 1.5)]
    rows = call("buildRows", 2026, 12, days, 1.3, TODAY)
    assert [r["day"] for r in rows] == list(range(1, 21))
    by_day = {r["day"]: r for r in rows}
    assert by_day[17] == {"date": "2026-12-17", "day": 17, "weekday": "Th", "kwh": 3.0, "cost": 3.9, "hasData": True, "isToday": False}
    assert by_day[20]["isToday"] is True and by_day[20]["weekday"] == "Su"
    assert sum(1 for r in rows if r["isToday"]) == 1


def test_missing_day_is_not_zero(call):
    days = [day("2026-12-17", 3.0), day("2026-12-19", 0)]
    by_day = {r["day"]: r for r in call("buildRows", 2026, 12, days, 1.3, TODAY)}
    assert by_day[18]["hasData"] is False and by_day[18]["kwh"] is None and by_day[18]["cost"] is None
    assert by_day[19]["hasData"] is True and by_day[19]["kwh"] == 0 and by_day[19]["cost"] == 0


def test_past_month_has_all_days_and_future_month_none(call):
    assert len(call("buildRows", 2026, 2, [], 1.3, TODAY)) == 28
    assert len(call("buildRows", 2026, 11, [], 1.3, TODAY)) == 30
    assert call("buildRows", 2027, 1, [], 1.3, TODAY) == []
    assert call("buildRows", 2026, 12, [], 1.3, {"year": 2026, "month": 12, "day": 1})[0]["isToday"] is True


def test_rows_ignore_days_from_other_months_and_bad_entries(call):
    days = [day("2026-11-30", 9.0), day("2027-01-01", 9.0), day("2026-12-05", None), day("2026-12-06", 2.0)]
    rows = {r["day"]: r for r in call("buildRows", 2026, 12, days, 1.0, TODAY)}
    assert rows[5]["hasData"] is False
    assert rows[6]["kwh"] == 2.0
    assert all(r["date"].startswith("2026-12-") for r in rows.values())


def test_rows_without_valid_price_have_no_cost(call):
    rows = call("buildRows", 2026, 12, [day("2026-12-01", 2.0)], None, TODAY)
    assert rows[0]["kwh"] == 2.0 and rows[0]["cost"] is None


# ---- summaries ---------------------------------------------------------------


def test_summarize_month(call):
    days = [day("2026-12-01", 0.1), day("2026-12-02", 0.2), day("2026-12-03", 5.0), day("2026-12-05", 0)]
    rows = call("buildRows", 2026, 12, days, 1.3, {"year": 2026, "month": 12, "day": 5})
    summary = call("summarize", rows, 1.3)
    assert summary["totalKwh"] == 5.3  # 0.1 + 0.2 + 5 without floating-point errors
    assert summary["totalCost"] == 6.89  # 5.3 * 1.3, not the sum of rounded days
    assert summary["count"] == 4 and summary["missing"] == 1  # only 4 December has no data
    assert summary["averageKwh"] == 1.33
    assert summary["peak"]["date"] == "2026-12-03"


def test_summarize_without_data_gives_nulls(call):
    rows = call("buildRows", 2026, 12, [], 1.3, TODAY)
    summary = call("summarize", rows, 1.3)
    assert summary["totalKwh"] is None and summary["totalCost"] is None
    assert summary["averageKwh"] is None and summary["peak"] is None
    assert summary["count"] == 0 and summary["missing"] == 20


def test_summarize_zero_only_month_is_zero_not_null(call):
    rows = call("buildRows", 2026, 11, [day("2026-11-01", 0)], 1.3, TODAY)
    summary = call("summarize", rows, 1.3)
    assert summary["totalKwh"] == 0 and summary["totalCost"] == 0 and summary["count"] == 1


def test_summarize_without_price_keeps_energy(call):
    rows = call("buildRows", 2026, 12, [day("2026-12-01", 2.0)], None, TODAY)
    summary = call("summarize", rows, None)
    assert summary["totalKwh"] == 2.0 and summary["totalCost"] is None


# ---- year view ---------------------------------------------------------------


def months(values):
    return [{"month": m, "kwh": values.get(m)} for m in range(1, 13)]


def test_year_rows_mark_current_and_future_months(call):
    rows = call("buildYearRows", 2026, months({3: 40.0, 11: 62.5, 12: 20.0}), 1.0, TODAY)
    assert len(rows) == 12 and rows[0]["name"] == "January" and rows[11]["name"] == "December"
    assert [r["isCurrent"] for r in rows].count(True) == 1 and rows[11]["isCurrent"] is True
    assert not any(r["isFuture"] for r in rows)  # December is the last month of the year
    assert rows[0]["hasData"] is False and rows[0]["cost"] is None
    assert rows[2]["cost"] == 40.0


def test_year_rows_for_other_years(call):
    previous = call("buildYearRows", 2025, months({}), 1.3, TODAY)
    assert not any(r["isFuture"] or r["isCurrent"] for r in previous)
    following = call("buildYearRows", 2027, months({}), 1.3, TODAY)
    assert all(r["isFuture"] for r in following)
    mid_year = call("buildYearRows", 2026, months({}), 1.3, {"year": 2026, "month": 6, "day": 1})
    assert [r["isFuture"] for r in mid_year] == [False] * 6 + [True] * 6


# ---- day view: hours and day shifting ---------------------------------------------------


def test_shift_day_iso_across_months_and_years(call):
    assert call("shiftDayIso", "2026-12-20", 1) == "2026-12-21"
    assert call("shiftDayIso", "2026-12-31", 1) == "2027-01-01"
    assert call("shiftDayIso", "2026-03-01", -1) == "2026-02-28"
    assert call("shiftDayIso", "2024-03-01", -1) == "2024-02-29"  # leap year
    assert call("shiftDayIso", "2026-12-19", 0) == "2026-12-19"


@pytest.mark.parametrize("iso", ["2026-02-30", "2026-13-01", "2026-12-1", "19.12.2026", "", None])
def test_shift_day_iso_rejects_bad_dates(call, iso):
    assert call("shiftDayIso", iso, 1) is None


def test_can_shift_day_respects_bounds(call):
    assert call("canShiftDay", "2026-12-20", 1, "2026-11-01", "2026-12-20") is False  # today is the max
    assert call("canShiftDay", "2026-12-20", -1, "2026-11-01", "2026-12-20") is True
    assert call("canShiftDay", "2026-11-01", -1, "2026-11-01", "2026-12-20") is False  # first month starts here
    assert call("canShiftDay", "2026-11-01", -1, None, None) is True
    assert call("canShiftDay", "garbage", 1, None, None) is False


def test_build_hour_rows_always_24_with_nulls_for_missing_hours(call):
    hours = [{"hour": 0, "kwh": 0.0}, {"hour": 14, "kwh": 0.02}, {"hour": 15, "kwh": None}, {"hour": 24, "kwh": 9.9}, {"hour": "x", "kwh": 1.0}]
    rows = call("buildHourRows", hours, 1.3)
    assert len(rows) == 24
    assert [r["hour"] for r in rows] == list(range(24))
    assert rows[0] == {"hour": 0, "label": "00:00", "kwh": 0.0, "cost": 0.0, "hasData": True, "isFuture": False}
    assert rows[14]["kwh"] == 0.02 and rows[14]["cost"] == 0.03 and rows[14]["label"] == "14:00"
    assert rows[15]["hasData"] is False and rows[15]["kwh"] is None and rows[15]["cost"] is None
    assert not any(r["kwh"] == 9.9 for r in rows)  # out-of-range hours are dropped


def test_build_hour_rows_without_input_gives_all_missing(call):
    rows = call("buildHourRows", None, 1.3)
    assert len(rows) == 24 and not any(r["hasData"] for r in rows)


def test_summarize_hour_rows(call):
    rows = call("buildHourRows", [{"hour": 8, "kwh": 0.1}, {"hour": 9, "kwh": 0.2}], 1.3)
    summary = call("summarize", rows, 1.3)
    assert summary["totalKwh"] == 0.3 and summary["totalCost"] == 0.39
    assert summary["count"] == 2 and summary["missing"] == 22
    assert summary["peak"]["hour"] == 9
    # Ties resolve to the most recent hour (today's coarse cloud steps tie often).
    rows = call("buildHourRows", [{"hour": 0, "kwh": 0.01}, {"hour": 10, "kwh": 0.01}], 1.3)
    assert call("summarize", rows, 1.3)["peak"]["hour"] == 10


def test_normalize_live_bar_count(call):
    for count in (4, 8, 12, 24, 48, 64, 128):
        assert call("normalizeLiveBarCount", count) == count
    for bad in (0, 5, 6, 16, 200, -4, None, "x"):
        assert call("normalizeLiveBarCount", bad) == 64


def test_summarize_year_ignores_future_months_in_missing_count(call):
    today = {"year": 2026, "month": 6, "day": 1}
    rows = call("buildYearRows", 2026, months({1: 10.0, 2: 20.0, 6: 5.0}), 1.0, today)
    summary = call("summarize", rows, 1.0)
    assert summary["totalKwh"] == 35.0 and summary["count"] == 3
    assert summary["missing"] == 3  # March, April, May; future months do not count
    assert summary["peak"]["month"] == 2


def test_format_hh_mm(call):
    assert call("formatHhMm", None) == "--:--"
    value = call("formatHhMm", 3661)
    assert ":" in value and len(value) == 5


def test_effective_max_power_prefers_historical_peak(call):
    assert call("effectiveMaxPower", 0, False, 0) == 0
    assert call("effectiveMaxPower", 500, False, 900) == 500
    assert call("effectiveMaxPower", 500, True, 900) == 900
    assert call("effectiveMaxPower", 0, True, 900) == 900
    # No peak recorded yet: fall back to the fixed scale / automatic.
    assert call("effectiveMaxPower", 500, True, 0) == 500
    assert call("effectiveMaxPower", 0, True, None) == 0
