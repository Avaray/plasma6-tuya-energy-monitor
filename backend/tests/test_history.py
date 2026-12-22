import threading
import time
from datetime import date, datetime, timedelta, timezone

import pytest
from contract import validate
from energy_backend.history import FetchError, HistoryService, RateLimitedError
from energy_backend.livebuffer import LiveBuffer
from energy_backend.server import Api
from energy_backend.store import FreshnessPolicy, Store

TZ = timezone(timedelta(hours=1))


def ts(y, m, d, h=0, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=TZ).timestamp()


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


class FakeFetcher:
    """Returns successive results from the list; an exception in the list is raised instead of returned."""

    def __init__(self, month=None, year=None, total=None, day=None):
        self.script = {"month": list(month or []), "year": list(year or []), "total": list(total or []), "day": list(day or [])}
        self.calls = []

    def _next(self, kind, *args):
        self.calls.append((kind, *args))
        item = self.script[kind].pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def fetch_month_days(self, year, month):
        return self._next("month", year, month)

    def fetch_year_months(self, year):
        return self._next("year", year)

    def fetch_total(self):
        return self._next("total")

    def fetch_day_hours(self, day):
        return self._next("day", day)


DEC = {date(2026, 12, 18): 3.12, date(2026, 12, 19): 0.0, date(2026, 12, 20): 1.07}


@pytest.fixture
def clock():
    return Clock(ts(2026, 12, 20, 12, 0))


@pytest.fixture
def store(clock):
    with Store(tz=TZ, clock=clock) as s:
        yield s


def make(store, clock, fetcher, **kwargs):
    kwargs.setdefault("request_pause", 2.0)
    kwargs.setdefault("rate_limit_backoff", 60.0)
    kwargs.setdefault("error_retry_seconds", 60.0)
    return HistoryService(store, fetcher, clock=clock, **kwargs)


def check(path, payload):
    validate(path, payload)
    return payload


# ---- month: missing, fresh, stale ------------------------------------------------


def test_missing_month_is_loading_then_ok(store, clock):
    fetcher = FakeFetcher(month=[DEC])
    svc = make(store, clock, fetcher)

    first = check("/history/month", svc.month(2026, 12))
    assert first["status"] == "loading" and first["days"] == []
    assert svc.process_one() is True

    done = check("/history/month", svc.month(2026, 12))
    assert done["status"] == "ok" and done["fetched_at"] == clock.t
    assert [d["kwh"] for d in done["days"]] == [3.12, 0.0, 1.07]  # zero stays zero
    assert done["total_kwh"] == 4.19
    assert fetcher.calls == [("month", 2026, 12)]
    assert svc.status()["last_cloud_sync_at"] == clock.t and svc.status()["last_error"] is None


def test_repeated_requests_queue_one_job(store, clock):
    fetcher = FakeFetcher(month=[DEC])
    svc = make(store, clock, fetcher)
    for _ in range(5):
        assert svc.month(2026, 12)["status"] == "loading"
    assert svc.status()["pending"] == 1
    assert svc.process_one() is True and svc.process_one() is False
    assert len(fetcher.calls) == 1


def test_fresh_month_is_served_from_cache_without_fetching(store, clock):
    store.save_month_days(2026, 12, DEC)
    fetcher = FakeFetcher()
    svc = make(store, clock, fetcher)
    assert check("/history/month", svc.month(2026, 12))["status"] == "ok"
    assert svc.process_one() is False and fetcher.calls == []


def test_stale_month_returns_cache_and_refreshes_in_background(store, clock):
    store.save_month_days(2026, 12, {date(2026, 12, 18): 3.12})
    clock.advance(60 * 60)  # the data is an hour old and the TTL is 45 min
    fetcher = FakeFetcher(month=[DEC])
    svc = make(store, clock, fetcher)

    stale = check("/history/month", svc.month(2026, 12))
    assert stale["status"] == "ok" and len(stale["days"]) == 1  # stale data right away
    assert svc.process_one() is True
    fresh = check("/history/month", svc.month(2026, 12))
    assert len(fresh["days"]) == 3 and fresh["fetched_at"] == clock.t


def test_finished_month_is_never_refetched(store, clock):
    clock.t = ts(2026, 12, 20)
    store.save_month_days(2026, 11, {date(2026, 11, 30): 2.0}, fetched_at=ts(2026, 12, 5))
    clock.advance(365 * 24 * 3600)
    fetcher = FakeFetcher()
    svc = make(store, clock, fetcher)
    assert check("/history/month", svc.month(2026, 11))["status"] == "ok"
    assert svc.process_one() is False and fetcher.calls == []


def test_future_month_is_ok_and_empty_without_fetching(store, clock):
    fetcher = FakeFetcher()
    svc = make(store, clock, fetcher)
    future = check("/history/month", svc.month(2027, 3))
    assert future["status"] == "ok" and future["days"] == [] and future["total_kwh"] is None
    assert future["fetched_at"] == clock.t
    assert svc.process_one() is False and fetcher.calls == []


def test_month_without_any_data_is_ok_with_null_total(store, clock):
    svc = make(store, clock, FakeFetcher(month=[{}]))
    svc.month(2026, 12)
    svc.process_one()
    empty = check("/history/month", svc.month(2026, 12))
    assert empty["status"] == "ok" and empty["days"] == [] and empty["total_kwh"] is None


# ---- year and total ---------------------------------------------------------------------


def test_year_flow(store, clock):
    svc = make(store, clock, FakeFetcher(year=[{3: 40.123, 12: 20.0}]))
    assert check("/history/year", svc.year(2026))["status"] == "loading"
    svc.process_one()
    year = check("/history/year", svc.year(2026))
    months = {m["month"]: m["kwh"] for m in year["months"]}
    assert months[3] == 40.12 and months[12] == 20.0 and months[1] is None
    assert year["total_kwh"] == 60.12


def test_total_flow(store, clock):
    svc = make(store, clock, FakeFetcher(total=[912.7]))
    assert check("/history/total", svc.total())["status"] == "loading"
    svc.process_one()
    total = check("/history/total", svc.total())
    assert total["status"] == "ok" and total["total_kwh"] == 912.7


# ---- day hours: missing, fresh, future ----------------------------------------------


def test_missing_day_is_loading_then_ok(store, clock):
    fetcher = FakeFetcher(day=[{0: 0.0, 14: 0.02, 15: 0.03}])
    svc = make(store, clock, fetcher)
    day = date(2026, 12, 19)

    first = check("/history/day", svc.day(day))
    assert first["status"] == "loading" and first["hours"] == [] and first["total_kwh"] is None
    assert svc.process_one() is True

    done = check("/history/day", svc.day(day))
    assert done["status"] == "ok" and done["date"] == "2026-12-19" and done["fetched_at"] == clock.t
    assert len(done["hours"]) == 24  # always all 24 hours, null = no data
    by_hour = {h["hour"]: h["kwh"] for h in done["hours"]}
    assert by_hour[0] == 0.0 and by_hour[14] == 0.02 and by_hour[15] == 0.03
    assert by_hour[1] is None and by_hour[23] is None
    assert done["total_kwh"] == 0.05
    assert fetcher.calls == [("day", day)]


def test_day_with_no_hours_has_null_total(store, clock):
    fetcher = FakeFetcher(day=[{}])
    svc = make(store, clock, fetcher)
    svc.day(date(2026, 12, 19))
    assert svc.process_one() is True
    done = check("/history/day", svc.day(date(2026, 12, 19)))
    assert done["status"] == "ok" and done["total_kwh"] is None
    assert all(h["kwh"] is None for h in done["hours"])


def test_future_day_is_ok_with_null_hours_and_no_fetch(store, clock):
    fetcher = FakeFetcher()
    svc = make(store, clock, fetcher)
    done = check("/history/day", svc.day(date(2026, 12, 21)))
    assert done["status"] == "ok" and done["total_kwh"] is None
    assert len(done["hours"]) == 24 and all(h["kwh"] is None for h in done["hours"])
    assert svc.process_one() is False and fetcher.calls == []


# ---- errors ----------------------------------------------------------------------------


def test_failed_fetch_gives_error_and_retries_only_after_the_delay(store, clock):
    fetcher = FakeFetcher(month=[FetchError("no internet"), DEC])
    svc = make(store, clock, fetcher, error_retry_seconds=60)

    assert svc.month(2026, 12)["status"] == "loading"
    svc.process_one()
    failed = check("/history/month", svc.month(2026, 12))
    assert failed["status"] == "error" and failed["error"] == "no internet"
    assert svc.status()["last_error"] == "no internet"

    clock.advance(30)  # too early to retry
    assert svc.month(2026, 12)["status"] == "error"
    assert svc.process_one() is False and len(fetcher.calls) == 1

    clock.advance(31)  # more than 60 s have passed
    assert svc.month(2026, 12)["status"] == "loading"
    svc.process_one()
    assert check("/history/month", svc.month(2026, 12))["status"] == "ok"
    assert svc.status()["last_error"] is None


def test_stale_data_with_recent_error_is_served_without_hammering(store, clock):
    store.save_month_days(2026, 12, {date(2026, 12, 18): 3.12})
    clock.advance(60 * 60)
    fetcher = FakeFetcher(month=[FetchError("boom")])
    svc = make(store, clock, fetcher)
    svc.month(2026, 12)
    svc.process_one()  # the refresh failed
    for _ in range(3):  # the widget keeps asking every few seconds
        again = check("/history/month", svc.month(2026, 12))
        assert again["status"] == "ok" and len(again["days"]) == 1  # stale data still available
    assert svc.process_one() is False and len(fetcher.calls) == 1


def test_invalid_data_from_fetcher_is_reported_as_error(store, clock):
    svc = make(store, clock, FakeFetcher(month=[{date(2026, 12, 1): -5.0}]))
    svc.month(2026, 12)
    svc.process_one()
    result = check("/history/month", svc.month(2026, 12))
    assert result["status"] == "error" and "kWh" in result["error"]
    assert store.month_days(2026, 12) == []  # nothing was saved


def test_unexpected_exception_does_not_kill_the_service(store, clock):
    svc = make(store, clock, FakeFetcher(month=[RuntimeError("surprise"), DEC]))
    svc.month(2026, 12)
    assert svc.process_one() is True
    assert svc.month(2026, 12)["error"] == "surprise"
    clock.advance(61)
    svc.month(2026, 12)
    svc.process_one()
    assert svc.month(2026, 12)["status"] == "ok"


# ---- rate limits -------------------------------------------------------------------


def test_rate_limit_blocks_and_retries_automatically(store, clock):
    fetcher = FakeFetcher(month=[RateLimitedError("REQUEST_TOO_FREQUENTLY"), DEC])
    svc = make(store, clock, fetcher, rate_limit_backoff=60)
    waits = []

    def wait(delay):
        waits.append(delay)
        clock.advance(delay)

    assert svc.month(2026, 12)["status"] == "loading"
    svc.process_one(wait=wait)  # rate limit: the job goes back to the queue
    assert svc.status()["pending"] == 1 and "limit" in svc.status()["last_error"]
    assert svc.month(2026, 12)["status"] == "loading"  # still in progress, no error message

    svc.process_one(wait=wait)  # waits the full 60 s and retries
    assert waits == [60.0]
    assert check("/history/month", svc.month(2026, 12))["status"] == "ok"
    assert len(fetcher.calls) == 2 and svc.status()["pending"] == 0


def test_requests_are_spaced_by_the_pause(store, clock):
    fetcher = FakeFetcher(month=[DEC, {date(2026, 11, 1): 1.0}])
    svc = make(store, clock, fetcher, request_pause=2.0)
    waits = []
    svc.month(2026, 12)
    svc.month(2026, 11)
    svc.process_one(wait=lambda d: waits.append(d))  # the first request without waiting
    svc.process_one(wait=lambda d: (waits.append(d), clock.advance(d)))
    assert waits == [2.0]


def test_wait_can_abort_and_job_returns_to_queue(store, clock):
    fetcher = FakeFetcher(month=[DEC, DEC])
    svc = make(store, clock, fetcher, request_pause=5.0)
    svc.month(2026, 12)
    svc.process_one()
    svc.month(2026, 11)
    assert svc.process_one(wait=lambda d: True) is False  # stop during the pause
    assert len(fetcher.calls) == 1 and svc.status()["pending"] == 1
    clock.advance(10)
    assert svc.process_one() is True and len(fetcher.calls) == 2


# ---- together with the server and the thread --------------------------------------------------


def test_service_works_behind_the_api(store, clock):
    svc = make(store, clock, FakeFetcher(month=[DEC]))
    api = Api(LiveBuffer(5), 5.0, svc, lambda: {})
    query = {"year": ["2026"], "month": ["12"]}
    assert check("/history/month", api.handle("/history/month", query))["status"] == "loading"
    svc.process_one()
    assert check("/history/month", api.handle("/history/month", query))["total_kwh"] == 4.19


def test_background_thread_fetches_and_stops_cleanly():
    now = datetime.now()
    store = Store(policy=FreshnessPolicy())
    fetcher = FakeFetcher(month=[{date(now.year, now.month, 1): 2.5}])
    svc = HistoryService(store, fetcher, request_pause=0.0)
    svc.start()
    try:
        assert svc.month(now.year, now.month)["status"] == "loading"
        deadline = time.time() + 5
        result = svc.month(now.year, now.month)
        while result["status"] != "ok" and time.time() < deadline:
            time.sleep(0.02)
            result = svc.month(now.year, now.month)
        assert result["status"] == "ok" and result["total_kwh"] == 2.5
    finally:
        svc.stop()
    assert not any(t.name == "history-fetcher" and t.is_alive() for t in threading.enumerate())
    svc.stop()  # stopping again does no harm
    store.close()


# ---- data range (first month) ---------------------------------------------------


def drive_range(svc, limit=10):
    """Repeats the range query, running queued jobs, until the response is no longer 'loading'."""
    for _ in range(limit):
        result = svc.data_range()
        validate("/history/range", result)
        if result["status"] != "loading":
            return result
        assert svc.process_one() is True
    raise AssertionError("range did not settle within the step limit")


def test_range_stops_when_data_starts_after_january(store, clock):
    fetcher = FakeFetcher(year=[{5: 10.0, 6: 2.0, 12: 1.0}])
    svc = make(store, clock, fetcher)
    assert svc.data_range()["status"] == "loading"
    result = drive_range(svc)
    assert result["first_month"] == {"year": 2026, "month": 5}
    assert fetcher.calls == [("year", 2026)]  # one cloud request


def test_range_continues_to_previous_year_when_data_starts_in_january(store, clock):
    fetcher = FakeFetcher(year=[{1: 0.0, 2: 3.0}, {11: 4.0, 12: 6.0}])
    svc = make(store, clock, fetcher)
    result = drive_range(svc)
    assert result["first_month"] == {"year": 2025, "month": 11}
    assert fetcher.calls == [("year", 2026), ("year", 2025)]


def test_range_follows_several_years_back(store, clock):
    fetcher = FakeFetcher(year=[{1: 1.0}, {1: 1.0}, {1: 1.0}, {6: 1.0}])
    result = drive_range(make(store, clock, fetcher))
    assert result["first_month"] == {"year": 2023, "month": 6}
    assert [c[1] for c in fetcher.calls] == [2026, 2025, 2024, 2023]


def test_range_without_any_data_is_ok_and_null(store, clock):
    fetcher = FakeFetcher(year=[{}, {}])
    result = drive_range(make(store, clock, fetcher))
    assert result["status"] == "ok" and result["first_month"] is None
    assert len(fetcher.calls) == 2  # the current year and one back, no further searching


def test_range_checks_previous_year_when_current_year_is_still_empty(store, clock):
    result = drive_range(make(store, clock, FakeFetcher(year=[{}, {12: 1.0}])))
    assert result["first_month"] == {"year": 2025, "month": 12}


def test_range_respects_the_earliest_year(store, clock):
    fetcher = FakeFetcher(year=[{1: 1.0}, {1: 1.0}, {1: 1.0}])
    result = drive_range(make(store, clock, fetcher, earliest_year=2024))
    assert result["first_month"] == {"year": 2024, "month": 1}
    assert [c[1] for c in fetcher.calls] == [2026, 2025, 2024]


def test_range_reports_cloud_errors(store, clock):
    svc = make(store, clock, FakeFetcher(year=[FetchError("no internet")]))
    result = drive_range(svc)
    assert result["status"] == "error" and result["error"] == "no internet"


def test_range_is_served_from_cache_the_second_time(store, clock):
    fetcher = FakeFetcher(year=[{1: 1.0}, {11: 4.0}])
    svc = make(store, clock, fetcher)
    first = drive_range(svc)
    again = svc.data_range()
    validate("/history/range", again)
    assert again["first_month"] == first["first_month"] == {"year": 2025, "month": 11}
    assert svc.process_one() is False and len(fetcher.calls) == 2


def test_range_fetched_at_is_the_oldest_involved_fetch(store, clock):
    fetcher = FakeFetcher(year=[{1: 1.0}, {11: 4.0}])
    svc = make(store, clock, fetcher)
    start = clock.t
    svc.data_range()
    svc.process_one()
    clock.advance(10)
    result = drive_range(svc)
    assert result["fetched_at"] == start  # the older of the two year views


def test_range_works_behind_the_api(store, clock):
    svc = make(store, clock, FakeFetcher(year=[{3: 1.0}]))
    api = Api(LiveBuffer(5), 5.0, svc, lambda: {})
    assert api.handle("/history/range", {})["status"] == "loading"
    svc.process_one()
    result = api.handle("/history/range", {})
    validate("/history/range", result)
    assert result["first_month"] == {"year": 2026, "month": 3}
