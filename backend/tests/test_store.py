import math
import sqlite3
import threading
from datetime import date, datetime, timedelta, timezone

import pytest
from energy_backend.store import Freshness, FreshnessPolicy, Store, StoreError, freshness

TZ = timezone(timedelta(hours=1))


def ts(y, m, d, h=0, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=TZ).timestamp()


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return Clock(ts(2026, 12, 20, 12, 0))


@pytest.fixture
def store(clock):
    with Store(tz=TZ, clock=clock) as s:
        yield s


# ---- data ------------------------------------------------------------------


def test_file_store_has_owner_only_permissions(tmp_path):
    import os
    import stat

    path = tmp_path / "history.sqlite3"
    with Store(path):
        pass
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_empty_store(store):
    assert store.month_days(2026, 12) == []
    assert store.month_fetched_at(2026, 12) is None
    assert store.month_state(2026, 12) is Freshness.MISSING
    assert store.year_months(2026) == {} and store.year_fetched_at(2026) is None
    assert store.year_state(2026) is Freshness.MISSING
    assert store.total() is None and store.total_state() is Freshness.MISSING


def test_zero_is_not_missing(store):
    store.save_month_days(2026, 12, {date(2026, 12, 18): 0.0, date(2026, 12, 20): 1.07})
    days = dict(store.month_days(2026, 12))
    assert days[date(2026, 12, 18)] == 0.0  # a measured zero
    assert date(2026, 12, 19) not in days  # no data
    assert [d for d, _ in store.month_days(2026, 12)] == sorted(days)


def test_save_replaces_only_that_month(store):
    store.save_month_days(2026, 11, {date(2026, 11, 30): 2.0})
    store.save_month_days(2026, 12, {date(2026, 12, 1): 1.0, date(2026, 12, 2): 1.5})
    store.save_month_days(2026, 12, {date(2026, 12, 2): 9.0})
    assert store.month_days(2026, 12) == [(date(2026, 12, 2), 9.0)]
    assert store.month_days(2026, 11) == [(date(2026, 11, 30), 2.0)]


def test_empty_month_still_counts_as_fetched(store, clock):
    store.save_month_days(2026, 12, {})
    assert store.month_days(2026, 12) == []
    assert store.month_fetched_at(2026, 12) == clock.t
    assert store.month_state(2026, 12) is Freshness.FRESH


def test_year_boundary_months(store):
    store.save_month_days(2026, 12, {date(2026, 12, 31): 1.0})
    store.save_month_days(2027, 1, {date(2027, 1, 1): 2.0})
    assert store.month_days(2026, 12) == [(date(2026, 12, 31), 1.0)]
    assert store.month_days(2027, 1) == [(date(2027, 1, 1), 2.0)]


def test_year_months_roundtrip_and_replace(store):
    store.save_year_months(2026, {1: 10.5, 12: 3.25})
    assert store.year_months(2026) == {1: 10.5, 12: 3.25}
    store.save_year_months(2026, {2: 7.0})
    assert store.year_months(2026) == {2: 7.0}
    assert store.year_months(2025) == {}


def test_total_roundtrip(store, clock):
    store.save_total(912.7)
    assert store.total() == (912.7, clock.t)
    store.save_total(913.1, fetched_at=5.0)
    assert store.total() == (913.1, 5.0)


@pytest.mark.parametrize(
    "call",
    [
        lambda s: s.save_month_days(2026, 12, {date(2026, 11, 30): 1.0}),
        lambda s: s.save_month_days(2026, 12, {datetime(2026, 12, 1): 1.0}),
        lambda s: s.save_month_days(2026, 12, {"2026-12-01": 1.0}),
        lambda s: s.save_month_days(2026, 12, {date(2026, 12, 1): -0.1}),
        lambda s: s.save_month_days(2026, 12, {date(2026, 12, 1): math.nan}),
        lambda s: s.save_month_days(2026, 12, {date(2026, 12, 1): math.inf}),
        lambda s: s.save_month_days(2026, 12, {date(2026, 12, 1): True}),
        lambda s: s.save_month_days(2026, 13, {}),
        lambda s: s.save_month_days(1999, 1, {}),
        lambda s: s.month_days(2026, 0),
        lambda s: s.save_year_months(2026, {13: 1.0}),
        lambda s: s.save_year_months(2026, {1: -5}),
        lambda s: s.save_total(-1),
    ],
)
def test_invalid_input_is_rejected(store, call):
    with pytest.raises(StoreError):
        call(store)


def test_failed_save_does_not_change_data(store):
    store.save_month_days(2026, 12, {date(2026, 12, 1): 1.0})
    with pytest.raises(StoreError):
        store.save_month_days(2026, 12, {date(2026, 12, 2): 2.0, date(2026, 11, 1): 1.0})
    assert store.month_days(2026, 12) == [(date(2026, 12, 1), 1.0)]


# ---- freshness: current period ----------------------------------------------


def test_current_month_fresh_then_stale(store, clock):
    store.save_month_days(2026, 12, {}, fetched_at=clock.t - 30 * 60)
    assert store.month_state(2026, 12) is Freshness.FRESH
    clock.t += 20 * 60  # the data is now 50 min old and the TTL is 45 min
    assert store.month_state(2026, 12) is Freshness.STALE


def test_future_month_needs_no_fetch(store):
    assert store.month_state(2027, 1) is Freshness.FRESH
    assert store.year_state(2027) is Freshness.FRESH


# ---- freshness: finished month -------------------------------------------


@pytest.mark.parametrize(
    "fetched_at, expected",
    [
        (ts(2026, 11, 15), Freshness.STALE),  # fetched during the month
        (ts(2026, 12, 1, 12), Freshness.STALE),  # after the end, but before the end of the margin (a day)
        (ts(2026, 12, 2, 0, 0), Freshness.FRESH),  # exactly at the end of the margin: final
        (ts(2026, 12, 5), Freshness.FRESH),
    ],
)
def test_past_month_final_only_after_margin(store, clock, fetched_at, expected):
    clock.t = ts(2026, 12, 20)
    store.save_month_days(2026, 11, {}, fetched_at=fetched_at)
    assert store.month_state(2026, 11) is expected


def test_margin_window_behaves_like_current_period(store, clock):
    clock.t = ts(2026, 12, 1, 12, 0)  # November is already over, the margin is still running
    store.save_month_days(2026, 11, {}, fetched_at=ts(2026, 12, 1, 11, 50))
    assert store.month_state(2026, 11) is Freshness.FRESH
    store.save_month_days(2026, 11, {}, fetched_at=ts(2026, 11, 30, 23, 0))
    assert store.month_state(2026, 11) is Freshness.STALE


def test_one_final_fetch_after_margin_then_never_again(store, clock):
    clock.t = ts(2026, 12, 1, 23, 50)
    store.save_month_days(2026, 11, {}, fetched_at=ts(2026, 12, 1, 23, 30))
    assert store.month_state(2026, 11) is Freshness.FRESH
    clock.t = ts(2026, 12, 2, 0, 10)  # the margin has passed and the last fetch was before it
    assert store.month_state(2026, 11) is Freshness.STALE
    store.save_month_days(2026, 11, {})  # a fetch after the margin = final
    clock.t = ts(2027, 12, 20)
    assert store.month_state(2026, 11) is Freshness.FRESH


# ---- freshness: year and total ----------------------------------------------------


def test_year_states(store, clock):
    store.save_year_months(2026, {}, fetched_at=clock.t - 10 * 60)
    assert store.year_state(2026) is Freshness.FRESH
    clock.t += 60 * 60
    assert store.year_state(2026) is Freshness.STALE
    store.save_year_months(2025, {}, fetched_at=ts(2026, 1, 1, 12))
    assert store.year_state(2025) is Freshness.STALE
    store.save_year_months(2025, {}, fetched_at=ts(2026, 1, 3))
    assert store.year_state(2025) is Freshness.FRESH


def test_total_state(store, clock):
    store.save_total(1.0)
    assert store.total_state() is Freshness.FRESH
    clock.t += 46 * 60
    assert store.total_state() is Freshness.STALE


def test_freshness_policy_is_configurable(clock):
    policy = FreshnessPolicy(current_ttl_seconds=60, final_margin_seconds=0)
    s = Store(tz=TZ, clock=clock, policy=policy)
    s.save_month_days(2026, 12, {}, fetched_at=clock.t - 61)
    assert s.month_state(2026, 12) is Freshness.STALE
    clock.t = ts(2027, 1, 1)
    s.save_month_days(2026, 12, {}, fetched_at=ts(2027, 1, 1))
    assert s.month_state(2026, 12) is Freshness.FRESH


def test_freshness_function_directly():
    p = FreshnessPolicy()
    start, end = ts(2026, 12, 1), ts(2027, 1, 1)
    assert freshness(None, start, end, ts(2026, 12, 5), p) is Freshness.MISSING
    assert freshness(None, start, end, ts(2026, 11, 5), p) is Freshness.FRESH


# ---- day hours -------------------------------------------------------------------


def test_day_hours_roundtrip_and_replace(store, clock):
    day = date(2026, 12, 19)
    assert store.day_hours(day) == {}
    assert store.day_hours_fetched_at(day) is None
    assert store.day_state(day) is Freshness.MISSING
    store.save_day_hours(day, {14: 0.02, 0: 0.0})
    assert store.day_hours(day) == {0: 0.0, 14: 0.02}
    assert store.day_hours_fetched_at(day) == clock.t
    store.save_day_hours(day, {9: 0.05})  # replaces, does not merge
    assert store.day_hours(day) == {9: 0.05}


@pytest.mark.parametrize(
    "hours",
    [{24: 0.02}, {-1: 0.02}, {True: 0.02}, {14: -1.0}, {14: float("nan")}, {"14": 0.02}],
)
def test_day_hours_reject_bad_values(store, hours):
    with pytest.raises(StoreError):
        store.save_day_hours(date(2026, 12, 19), hours)


def test_current_day_is_fresh_then_stale(store, clock):
    store.save_day_hours(date(2026, 12, 20), {8: 0.02}, fetched_at=clock.t - 30 * 60)
    assert store.day_state(date(2026, 12, 20)) is Freshness.FRESH
    clock.t += 20 * 60  # 50 min old
    assert store.day_state(date(2026, 12, 20)) is Freshness.STALE


def test_future_day_needs_no_fetch(store):
    assert store.day_state(date(2026, 12, 21)) is Freshness.FRESH


def test_finished_day_final_only_after_late_fetch(store, clock):
    day = date(2026, 12, 18)  # ended 2026-12-19 00:00 local; margin is 24 h
    assert store.day_state(day) is Freshness.MISSING
    store.save_day_hours(day, {8: 0.02}, fetched_at=ts(2026, 12, 19, 12, 0))
    clock.t = ts(2026, 12, 21, 12, 0)  # past the margin, fetched before it ended
    assert store.day_state(day) is Freshness.STALE
    store.save_day_hours(day, {8: 0.02}, fetched_at=clock.t)
    assert store.day_state(day) is Freshness.FRESH


def test_old_schema_database_gains_hours_tables(tmp_path, clock):
    path = tmp_path / "old.sqlite3"
    raw = sqlite3.connect(path)
    raw.executescript(
        """
        CREATE TABLE days (date TEXT PRIMARY KEY, kwh REAL NOT NULL);
        CREATE TABLE month_sync (year INTEGER, month INTEGER, fetched_at REAL, PRIMARY KEY (year, month));
        CREATE TABLE months (year INTEGER, month INTEGER, kwh REAL, PRIMARY KEY (year, month));
        CREATE TABLE year_sync (year INTEGER PRIMARY KEY, fetched_at REAL);
        CREATE TABLE total (id INTEGER PRIMARY KEY, kwh REAL, fetched_at REAL);
        INSERT INTO days VALUES ('2026-12-19', 1.25);
        PRAGMA user_version = 1;
        """
    )
    raw.commit()
    raw.close()
    with Store(path, tz=TZ, clock=clock) as s:
        assert s.month_days(2026, 12) == [(date(2026, 12, 19), 1.25)]  # old data intact
        s.save_day_hours(date(2026, 12, 19), {8: 0.02})
        assert s.day_hours(date(2026, 12, 19)) == {8: 0.02}


# ---- database file ---------------------------------------------------------------


def test_data_survives_reopen(tmp_path, clock):
    path = tmp_path / "subdir" / "cache.sqlite3"
    with Store(path, tz=TZ, clock=clock) as s:
        s.save_month_days(2026, 12, {date(2026, 12, 20): 0.04})
        s.save_year_months(2026, {12: 0.04})
        s.save_total(0.04)
    with Store(path, tz=TZ, clock=clock) as s:
        assert s.month_days(2026, 12) == [(date(2026, 12, 20), 0.04)]
        assert s.year_months(2026) == {12: 0.04}
        assert s.total() == (0.04, clock.t)


def test_newer_schema_is_refused(tmp_path):
    path = tmp_path / "new.sqlite3"
    raw = sqlite3.connect(path)
    raw.execute("PRAGMA user_version = 99")
    raw.commit()
    raw.close()
    with pytest.raises(StoreError, match="newer schema"):
        Store(path)


def test_concurrent_writers(clock):
    s = Store(tz=TZ, clock=clock)

    def worker(month):
        for round_ in range(20):
            s.save_month_days(2026, month, {date(2026, month, 1 + round_ % 5): float(round_)})

    threads = [threading.Thread(target=worker, args=(m,)) for m in range(1, 9)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for month in range(1, 9):
        assert len(s.month_days(2026, month)) == 1
        assert s.month_fetched_at(2026, month) is not None
    s.close()


def test_power_stats_daily_aggregation(store):
    day = date(2026, 12, 20)
    assert store.power_stats(day) is None
    store.record_power_sample(day, 100.0, ts(2026, 12, 20, 10, 0))
    store.record_power_sample(day, 300.0, ts(2026, 12, 20, 10, 5))
    store.record_power_sample(day, 200.0, ts(2026, 12, 20, 10, 10))
    stats = store.power_stats(day)
    assert stats["samples"] == 3
    assert stats["avg_w"] == 200.0
    assert stats["max_w"] == 300.0
    assert stats["max_at"] == ts(2026, 12, 20, 10, 5)
    # A new day starts from zero.
    assert store.power_stats(date(2026, 12, 21)) is None
    store.record_power_sample(date(2026, 12, 21), 50.0, ts(2026, 12, 21, 1, 0))
    assert store.power_stats(date(2026, 12, 21))["avg_w"] == 50.0
    with pytest.raises(StoreError):
        store.record_power_sample(day, -1.0, ts(2026, 12, 20, 11, 0))


def test_power_peak_survives_days_and_resets(store):
    assert store.power_peak() is None
    store.record_power_sample(date(2026, 12, 20), 100.0, ts(2026, 12, 20, 10, 0))
    store.record_power_sample(date(2026, 12, 20), 300.0, ts(2026, 12, 20, 10, 5))
    # A quieter next day must not lower the historical peak.
    store.record_power_sample(date(2026, 12, 21), 50.0, ts(2026, 12, 21, 1, 0))
    peak = store.power_peak()
    assert peak["max_w"] == 300.0 and peak["max_at"] == ts(2026, 12, 20, 10, 5)
    store.reset_power_peak()
    assert store.power_peak() is None
    # Gathering starts again from the next samples.
    store.record_power_sample(date(2026, 12, 21), 80.0, ts(2026, 12, 21, 2, 0))
    assert store.power_peak()["max_w"] == 80.0
