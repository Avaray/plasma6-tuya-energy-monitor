"""Consumption history: cache + cloud fetch queue (docs/PROJECT.md).

`HistoryService` implements `HistoryProvider` (server.py): it answers
widget queries immediately, from the cache (store.py), and fetches missing or
stale data in the background through a replaceable `Fetcher` (cloud.py).

Rules:
- fresh data: reply from the cache (status "ok"),
- stale data: reply from the cache right away and refresh in the background,
- data never fetched: status "loading" and fetch in the background; when the fetch
  failed, status "error" with a message (the next attempt at the earliest after
  `error_retry_seconds`, so the widget polling every few seconds does not flood the cloud),
- one query at a time and a `request_pause` pause between queries; after a
  limit error (docs/TUYA_API.md §9) the whole queue waits `rate_limit_backoff`, and the query
  is retried automatically.
"""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable, Mapping
from datetime import date, datetime
from typing import Any, Protocol

from .store import Freshness, Store

log = logging.getLogger(__name__)

Key = tuple  # ("month", year, month) | ("day", "YYYY-MM-DD") | ("year", year) | ("total",)


class FetchError(Exception):
    """Fetching from the cloud failed; the message is visible to the user."""


class RateLimitedError(FetchError):
    """The cloud rejected the query because of the limit (docs/TUYA_API.md §9)."""


class Fetcher(Protocol):
    """Source of historical data (Tuya cloud)."""

    def fetch_month_days(self, year: int, month: int) -> Mapping[date, float]: ...

    def fetch_day_hours(self, day: date) -> Mapping[int, float]: ...

    def fetch_year_months(self, year: int) -> Mapping[int, float]: ...

    def fetch_total(self) -> float: ...


class HistoryService:
    def __init__(
        self,
        store: Store,
        fetcher: Fetcher,
        *,
        request_pause: float = 2.0,
        rate_limit_backoff: float = 60.0,
        error_retry_seconds: float = 60.0,
        earliest_year: int = 2015,
        clock: Callable[[], float] | None = None,
    ):
        self.store = store
        self.fetcher = fetcher
        self.request_pause = request_pause
        self.rate_limit_backoff = rate_limit_backoff
        self.error_retry_seconds = error_retry_seconds
        self.earliest_year = earliest_year  # we do not look further back for the start of the data
        self.clock = clock or store.clock  # the same clock as in the cache, so freshness is consistent

        self._queue: queue.Queue[Key] = queue.Queue()
        self._lock = threading.Lock()
        self._pending: set[Key] = set()
        self._errors: dict[Key, tuple[str, float]] = {}
        self._last_sync_at: float | None = None
        self._last_error: str | None = None
        # worker thread only (or a test calling process_one):
        self._last_request_at: float | None = None
        self._blocked_until = 0.0
        self._stop: threading.Event | None = None
        self._thread: threading.Thread | None = None

    # ---- replies for the server -----------------------------------------------

    def month(self, year: int, month: int) -> dict[str, Any]:
        key: Key = ("month", year, month)
        base = {"year": year, "month": month}
        return self._resolve(
            key,
            self.store.month_state(year, month),
            ok=lambda: self._month_ok(year, month),
            loading=lambda: {**base, "status": "loading", "fetched_at": None, "days": [], "total_kwh": None},
            error=lambda msg: {**base, "status": "error", "fetched_at": None, "days": [], "total_kwh": None, "error": msg},
        )

    def day(self, day: date) -> dict[str, Any]:
        """One day broken down by hours (24 entries, kWh or null = no data)."""
        iso = day.isoformat()
        base = {"date": iso}
        return self._resolve(
            ("day", iso),
            self.store.day_state(day),
            ok=lambda: self._day_ok(day),
            loading=lambda: {**base, "status": "loading", "fetched_at": None, "hours": [], "total_kwh": None},
            error=lambda msg: {**base, "status": "error", "fetched_at": None, "hours": [], "total_kwh": None, "error": msg},
        )

    def year(self, year: int) -> dict[str, Any]:
        key: Key = ("year", year)
        return self._resolve(
            key,
            self.store.year_state(year),
            ok=lambda: self._year_ok(year),
            loading=lambda: {"year": year, "status": "loading", "fetched_at": None, "months": [], "total_kwh": None},
            error=lambda msg: {"year": year, "status": "error", "fetched_at": None, "months": [], "total_kwh": None, "error": msg},
        )

    def total(self) -> dict[str, Any]:
        return self._resolve(
            ("total",),
            self.store.total_state(),
            ok=self._total_ok,
            loading=lambda: {"status": "loading", "fetched_at": None, "total_kwh": None},
            error=lambda msg: {"status": "error", "fetched_at": None, "total_kwh": None, "error": msg},
        )

    def data_range(self) -> dict[str, Any]:
        """First month with data (to limit navigation in the widget).

        Determined from the yearly views (cache), backwards from the current year: a year in which data
        starts later than in January ends the search; a year starting
        in January means checking the previous one. When the current year is empty, we also check
        the previous one (start of January). Typically one or two cloud queries suffice,
        and the result is then in the cache.
        """
        current = datetime.fromtimestamp(self.clock(), self.store.tz).year
        earliest: tuple[int, int] | None = None
        fetched: list[float] = []
        year = current
        while year >= self.earliest_year:
            payload = self.year(year)
            if payload["status"] == "loading":
                return {"status": "loading", "fetched_at": None, "first_month": None}
            if payload["status"] == "error":
                return {"status": "error", "fetched_at": None, "first_month": None, "error": payload["error"]}
            fetched.append(payload["fetched_at"])
            months = [m["month"] for m in payload["months"] if m["kwh"] is not None]
            if months:
                earliest = (year, min(months))
                if min(months) > 1:
                    break
            elif earliest is not None or year < current:
                break
            year -= 1
        return {
            "status": "ok",
            "fetched_at": round(min(fetched), 3) if fetched else self._stamp(None),
            "first_month": {"year": earliest[0], "month": earliest[1]} if earliest else None,
        }

    def status(self) -> dict[str, Any]:
        """Status for /health: last successful sync, last error and number of jobs."""
        with self._lock:
            return {
                "last_cloud_sync_at": self._last_sync_at,
                "last_error": self._last_error,
                "pending": len(self._pending),
            }

    def _resolve(
        self,
        key: Key,
        state: Freshness,
        *,
        ok: Callable[[], dict[str, Any]],
        loading: Callable[[], dict[str, Any]],
        error: Callable[[str], dict[str, Any]],
    ) -> dict[str, Any]:
        if state is Freshness.FRESH:
            return ok()
        if state is Freshness.STALE:
            self._schedule(key)  # refresh in the background, and return the old data right away
            return ok()
        with self._lock:
            pending = key in self._pending
            failure = self._recent_error(key)
        if pending:
            return loading()
        if failure is not None:
            return error(failure)
        self._schedule(key)
        return loading()

    def _recent_error(self, key: Key) -> str | None:
        """Message of this query's last error, if still fresh. Under the lock."""
        entry = self._errors.get(key)
        if entry is not None and self.clock() - entry[1] < self.error_retry_seconds:
            return entry[0]
        return None

    def _schedule(self, key: Key) -> None:
        with self._lock:
            if key in self._pending or self._recent_error(key) is not None:
                return
            self._pending.add(key)
        self._queue.put(key)

    # ---- assembling "ok" replies ------------------------------------------------

    def _stamp(self, fetched_at: float | None) -> float:
        # a period in the future has nothing to fetch, so there is no fetch time either
        return round(self.clock() if fetched_at is None else fetched_at, 3)

    def _month_ok(self, year: int, month: int) -> dict[str, Any]:
        days = [(d, round(k, 2)) for d, k in self.store.month_days(year, month)]
        return {
            "year": year,
            "month": month,
            "status": "ok",
            "fetched_at": self._stamp(self.store.month_fetched_at(year, month)),
            "days": [{"date": d.isoformat(), "kwh": k} for d, k in days],
            "total_kwh": round(sum(k for _, k in days), 2) if days else None,
        }

    def _day_ok(self, day: date) -> dict[str, Any]:
        saved = self.store.day_hours(day)
        hours = [{"hour": h, "kwh": round(saved[h], 2) if h in saved else None} for h in range(24)]
        return {
            "date": day.isoformat(),
            "status": "ok",
            "fetched_at": self._stamp(self.store.day_hours_fetched_at(day)),
            "hours": hours,
            # The day total is the sum of the rounded hours, so the chart and the
            # total always agree (the cloud's own daily total may differ by
            # rounding, docs/TUYA_API.md §6).
            "total_kwh": round(sum(round(k, 2) for k in saved.values()), 2) if saved else None,
        }

    def _year_ok(self, year: int) -> dict[str, Any]:
        saved = {m: round(k, 2) for m, k in self.store.year_months(year).items()}
        return {
            "year": year,
            "status": "ok",
            "fetched_at": self._stamp(self.store.year_fetched_at(year)),
            "months": [{"month": m, "kwh": saved.get(m)} for m in range(1, 13)],
            "total_kwh": round(sum(saved.values()), 2) if saved else None,
        }

    def _total_ok(self) -> dict[str, Any]:
        saved = self.store.total()
        return {
            "status": "ok",
            "fetched_at": self._stamp(saved[1] if saved else None),
            "total_kwh": round(saved[0], 2) if saved else 0.0,
        }

    # ---- fetch queue -------------------------------------------------------

    def _throttle_delay(self) -> float:
        now = self.clock()
        delay = max(0.0, self._blocked_until - now)
        if self._last_request_at is not None:
            delay = max(delay, self._last_request_at + self.request_pause - now)
        return delay

    def process_one(
        self,
        *,
        timeout: float = 0.0,
        wait: Callable[[float], Any] | None = None,
    ) -> bool:
        """Executes one job from the queue. Returns False when nothing was done.

        `wait(delay)` implements the pause (e.g. Event.wait); if it returns truthy,
        abort (service shutting down) and the job goes back to the queue.
        """
        try:
            key = self._queue.get(timeout=timeout) if timeout > 0 else self._queue.get_nowait()
        except queue.Empty:
            return False
        delay = self._throttle_delay()
        if delay > 0 and wait is not None and wait(delay):
            self._queue.put(key)
            return False
        self._execute(key)
        return True

    def _execute(self, key: Key) -> None:
        self._last_request_at = self.clock()
        requeue = False
        try:
            kind = key[0]
            if kind == "month":
                self.store.save_month_days(key[1], key[2], self.fetcher.fetch_month_days(key[1], key[2]))
            elif kind == "day":
                day = date.fromisoformat(key[1])
                self.store.save_day_hours(day, self.fetcher.fetch_day_hours(day))
            elif kind == "year":
                self.store.save_year_months(key[1], self.fetcher.fetch_year_months(key[1]))
            else:
                self.store.save_total(self.fetcher.fetch_total())
            with self._lock:
                self._errors.pop(key, None)
                self._last_sync_at = self.clock()
                self._last_error = None
        except RateLimitedError as exc:
            requeue = True
            self._blocked_until = self.clock() + self.rate_limit_backoff
            with self._lock:
                self._last_error = f"Cloud query limit: retrying in {self.rate_limit_backoff:g} s"
            log.warning("Cloud query limit (%s); retrying in %g s", exc, self.rate_limit_backoff)
        except Exception as exc:  # FetchError, network errors and StoreError on bad data
            message = str(exc) or exc.__class__.__name__
            with self._lock:
                self._errors[key] = (message, self.clock())
                self._last_error = message
            log.warning("Failed to fetch %s: %s", key, message)
        finally:
            if requeue:
                self._queue.put(key)
            else:
                with self._lock:
                    self._pending.discard(key)

    def run(self, stop: Any) -> None:
        """Worker thread loop; `stop` is a threading.Event."""
        while not stop.is_set():
            self.process_one(timeout=0.5, wait=stop.wait)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self.run, args=(self._stop,), name="history-fetcher", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        if self._stop is not None:
            self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None
