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


# ---- dane ------------------------------------------------------------------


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
    assert days[date(2026, 12, 18)] == 0.0          # zmierzone zero
    assert date(2026, 12, 19) not in days           # brak danych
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


# ---- świeżość: bieżący okres ----------------------------------------------


def test_current_month_fresh_then_stale(store, clock):
    store.save_month_days(2026, 12, {}, fetched_at=clock.t - 30 * 60)
    assert store.month_state(2026, 12) is Freshness.FRESH
    clock.t += 20 * 60  # dane mają teraz 50 min, a TTL to 45 min
    assert store.month_state(2026, 12) is Freshness.STALE


def test_future_month_needs_no_fetch(store):
    assert store.month_state(2027, 1) is Freshness.FRESH
    assert store.year_state(2027) is Freshness.FRESH


# ---- świeżość: zakończony miesiąc -------------------------------------------


@pytest.mark.parametrize(
    "fetched_at, expected",
    [
        (ts(2026, 11, 15), Freshness.STALE),       # pobrano w trakcie miesiąca
        (ts(2026, 12, 1, 12), Freshness.STALE),    # po końcu, ale przed końcem zapasu (doba)
        (ts(2026, 12, 2, 0, 0), Freshness.FRESH),  # dokładnie na końcu zapasu: ostateczne
        (ts(2026, 12, 5), Freshness.FRESH),
    ],
)
def test_past_month_final_only_after_margin(store, clock, fetched_at, expected):
    clock.t = ts(2026, 12, 20)
    store.save_month_days(2026, 11, {}, fetched_at=fetched_at)
    assert store.month_state(2026, 11) is expected


def test_margin_window_behaves_like_current_period(store, clock):
    clock.t = ts(2026, 12, 1, 12, 0)  # listopad już się skończył, zapas trwa
    store.save_month_days(2026, 11, {}, fetched_at=ts(2026, 12, 1, 11, 50))
    assert store.month_state(2026, 11) is Freshness.FRESH
    store.save_month_days(2026, 11, {}, fetched_at=ts(2026, 11, 30, 23, 0))
    assert store.month_state(2026, 11) is Freshness.STALE


def test_one_final_fetch_after_margin_then_never_again(store, clock):
    clock.t = ts(2026, 12, 1, 23, 50)
    store.save_month_days(2026, 11, {}, fetched_at=ts(2026, 12, 1, 23, 30))
    assert store.month_state(2026, 11) is Freshness.FRESH
    clock.t = ts(2026, 12, 2, 0, 10)  # zapas minął, a ostatnie pobranie było przed nim
    assert store.month_state(2026, 11) is Freshness.STALE
    store.save_month_days(2026, 11, {})  # pobranie po zapasie = ostateczne
    clock.t = ts(2027, 12, 20)
    assert store.month_state(2026, 11) is Freshness.FRESH


# ---- świeżość: rok i suma ----------------------------------------------------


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


# ---- plik bazy ---------------------------------------------------------------


def test_data_survives_reopen(tmp_path, clock):
    path = tmp_path / "podkatalog" / "cache.sqlite3"
    with Store(path, tz=TZ, clock=clock) as s:
        s.save_month_days(2026, 12, {date(2026, 12, 20): 0.04})
        s.save_year_months(2026, {12: 0.04})
        s.save_total(0.04)
    with Store(path, tz=TZ, clock=clock) as s:
        assert s.month_days(2026, 12) == [(date(2026, 12, 20), 0.04)]
        assert s.year_months(2026) == {12: 0.04}
        assert s.total() == (0.04, clock.t)


def test_newer_schema_is_refused(tmp_path):
    path = tmp_path / "nowa.sqlite3"
    raw = sqlite3.connect(path)
    raw.execute("PRAGMA user_version = 99")
    raw.commit()
    raw.close()
    with pytest.raises(StoreError, match="nowszy schemat"):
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
