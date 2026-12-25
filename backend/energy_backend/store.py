"""SQLite cache for historical data (docs/PROJECT.md).

Stores what the backend fetched from the Tuya cloud, so as not to ask for the same
thing twice (limits: docs/TUYA_API.md §9). It knows nothing about the network: it only stores data,
reads it back and says whether it is still fresh.

A missing day vs zero (docs/TUYA_API.md §7): a day with no entry in the `days` table is "no
data", and an entry of 0.0 is "measured zero kWh". We never mix them up.

Freshness rules (a period = a month, a year or "the total"):
- a period that is still ongoing is refreshed every `current_ttl_seconds`,
- a finished period stays "open" for a further `final_margin_seconds`
  (a margin for late data from the cloud; a day by default, to be confirmed
  experimentally), and only a fetch made AFTER that time counts as
  final: such a period is never fetched again,
- a period in the future is "fresh", because there is nothing to fetch.

Month and year boundaries are computed in the `tz` zone (local by default).
"""

from __future__ import annotations

import contextlib
import math
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from enum import Enum
from pathlib import Path

SCHEMA_VERSION = 2

_SCHEMA = """
CREATE TABLE IF NOT EXISTS days (
    date TEXT PRIMARY KEY,            -- YYYY-MM-DD; only days for which there is data
    kwh  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS month_sync (
    year INTEGER NOT NULL,
    month INTEGER NOT NULL,
    fetched_at REAL NOT NULL,         -- when this month's days were fetched
    PRIMARY KEY (year, month)
);
CREATE TABLE IF NOT EXISTS months (   -- monthly totals for the yearly view
    year INTEGER NOT NULL,
    month INTEGER NOT NULL,
    kwh REAL NOT NULL,
    PRIMARY KEY (year, month)
);
CREATE TABLE IF NOT EXISTS year_sync (
    year INTEGER PRIMARY KEY,
    fetched_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS total (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    kwh REAL NOT NULL,
    fetched_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS hours (          -- per-hour sums for the day view
    date TEXT NOT NULL,                     -- YYYY-MM-DD
    hour INTEGER NOT NULL CHECK (hour BETWEEN 0 AND 23),
    kwh  REAL NOT NULL,
    PRIMARY KEY (date, hour)
);
CREATE TABLE IF NOT EXISTS day_sync (
    date TEXT PRIMARY KEY,                  -- YYYY-MM-DD
    fetched_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS power_stats (    -- live-reading aggregates per day (not cloud data)
    date TEXT PRIMARY KEY,                  -- YYYY-MM-DD (local day of the reading)
    samples INTEGER NOT NULL,
    sum_w REAL NOT NULL,
    max_w REAL NOT NULL,
    max_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS power_peak (         -- highest live reading ever (chart scale)
    id INTEGER PRIMARY KEY CHECK (id = 1),
    max_w REAL NOT NULL,
    max_at REAL NOT NULL
);
"""


class StoreError(Exception):
    """Invalid input data or an unsupported database file."""


class Freshness(Enum):
    MISSING = "missing"  # never fetched
    STALE = "stale"  # data exists, but needs refreshing
    FRESH = "fresh"  # nothing to do


@dataclass(frozen=True)
class FreshnessPolicy:
    current_ttl_seconds: float = 45 * 60
    final_margin_seconds: float = 24 * 3600


def freshness(
    fetched_at: float | None,
    start_ts: float,
    end_ts: float,
    now: float,
    policy: FreshnessPolicy,
) -> Freshness:
    """Pure decision function for the period [start_ts, end_ts)."""
    if now < start_ts:
        return Freshness.FRESH
    if fetched_at is None:
        return Freshness.MISSING
    open_until = end_ts + policy.final_margin_seconds
    if now < open_until:
        age = now - fetched_at
        return Freshness.FRESH if age < policy.current_ttl_seconds else Freshness.STALE
    return Freshness.FRESH if fetched_at >= open_until else Freshness.STALE


# ---- helpers -----------------------------------------------------------


def _check_year(year: int) -> None:
    if isinstance(year, bool) or not isinstance(year, int) or not 2000 <= year <= 2100:
        raise StoreError(f"Bad year: {year!r}")


def _check_month(year: int, month: int) -> None:
    _check_year(year)
    if isinstance(month, bool) or not isinstance(month, int) or not 1 <= month <= 12:
        raise StoreError(f"Bad month: {month!r}")


def _kwh(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise StoreError(f"kWh must be a finite number >= 0, got {value!r}")
    return float(value)


def _month_range(year: int, month: int) -> tuple[str, str]:
    """First day of the month and first day of the next (ISO), for range queries."""
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    return date(year, month, 1).isoformat(), nxt.isoformat()


def _month_bounds(year: int, month: int, tz: tzinfo | None) -> tuple[float, float]:
    start = datetime(year, month, 1, tzinfo=tz)
    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=tz)
    return start.timestamp(), end.timestamp()


def _check_day(day: object) -> date:
    if isinstance(day, datetime) or not isinstance(day, date):
        raise StoreError(f"Key must be a date (date), got {day!r}")
    _check_year(day.year)
    return day


def _day_bounds(day: date, tz: tzinfo | None) -> tuple[float, float]:
    start = datetime(day.year, day.month, day.day, tzinfo=tz)
    nxt = day + timedelta(days=1)
    end = datetime(nxt.year, nxt.month, nxt.day, tzinfo=tz)
    return start.timestamp(), end.timestamp()


def _year_bounds(year: int, tz: tzinfo | None) -> tuple[float, float]:
    return (
        datetime(year, 1, 1, tzinfo=tz).timestamp(),
        datetime(year + 1, 1, 1, tzinfo=tz).timestamp(),
    )


# ---- store --------------------------------------------------------------


class Store:
    """History cache. Thread-safe (one connection, a lock)."""

    def __init__(
        self,
        path: str | Path = ":memory:",
        *,
        policy: FreshnessPolicy | None = None,
        tz: tzinfo | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.policy = policy or FreshnessPolicy()
        self.tz = tz
        self.clock = clock
        self._lock = threading.RLock()

        target = str(path)
        db_file: Path | None = None
        if target != ":memory:":
            db_file = Path(path).expanduser()
            db_file.parent.mkdir(parents=True, exist_ok=True)
            target = str(db_file)
        self._db = sqlite3.connect(target, check_same_thread=False)
        if db_file is not None and os.name == "posix":
            # Consumption history is private like the configuration: owner only.
            with contextlib.suppress(OSError):
                os.chmod(db_file, 0o600)
        try:
            self._init_schema(in_memory=(target == ":memory:"))
        except Exception:
            self._db.close()
            raise

    def _init_schema(self, *, in_memory: bool) -> None:
        with self._lock:
            version = self._db.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise StoreError(f"Database has a newer schema ({version}) than the supported one ({SCHEMA_VERSION}).")
            if not in_memory:
                self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(_SCHEMA)
            self._db.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _now(self) -> float:
        return self.clock()

    def _stamp(self, fetched_at: float | None) -> float:
        return self._now() if fetched_at is None else float(fetched_at)

    # ---- days of the month -----------------------------------------------------

    def save_month_days(
        self,
        year: int,
        month: int,
        days: Mapping[date, float],
        *,
        fetched_at: float | None = None,
    ) -> None:
        """Replaces all days of the given month with the ones provided and stores the fetch time."""
        _check_month(year, month)
        rows = []
        for day, kwh in days.items():
            if isinstance(day, datetime) or not isinstance(day, date):
                raise StoreError(f"Key must be a date (date), got {day!r}")
            if (day.year, day.month) != (year, month):
                raise StoreError(f"Day {day} does not belong to the month {year}-{month:02d}")
            rows.append((day.isoformat(), _kwh(kwh)))
        first, nxt = _month_range(year, month)
        stamp = self._stamp(fetched_at)
        with self._lock, self._db:
            self._db.execute("DELETE FROM days WHERE date >= ? AND date < ?", (first, nxt))
            self._db.executemany("INSERT INTO days (date, kwh) VALUES (?, ?)", rows)
            self._db.execute(
                "INSERT INTO month_sync (year, month, fetched_at) VALUES (?, ?, ?) ON CONFLICT(year, month) DO UPDATE SET fetched_at = excluded.fetched_at",
                (year, month, stamp),
            )

    def month_days(self, year: int, month: int) -> list[tuple[date, float]]:
        """Days with data, ascending. A day with no entry is absent here (it is not zero)."""
        _check_month(year, month)
        first, nxt = _month_range(year, month)
        with self._lock:
            rows = self._db.execute(
                "SELECT date, kwh FROM days WHERE date >= ? AND date < ? ORDER BY date",
                (first, nxt),
            ).fetchall()
        return [(date.fromisoformat(d), k) for d, k in rows]

    def month_fetched_at(self, year: int, month: int) -> float | None:
        _check_month(year, month)
        with self._lock:
            row = self._db.execute("SELECT fetched_at FROM month_sync WHERE year = ? AND month = ?", (year, month)).fetchone()
        return row[0] if row else None

    def month_state(self, year: int, month: int) -> Freshness:
        start, end = _month_bounds(year, month, self.tz)
        return freshness(self.month_fetched_at(year, month), start, end, self._now(), self.policy)

    # ---- months of the year ----------------------------------------------------

    def save_year_months(
        self,
        year: int,
        months: Mapping[int, float],
        *,
        fetched_at: float | None = None,
    ) -> None:
        """Replaces the year's monthly totals. Pass only months that have data."""
        _check_year(year)
        rows = []
        for month, kwh in months.items():
            _check_month(year, month)
            rows.append((year, month, _kwh(kwh)))
        stamp = self._stamp(fetched_at)
        with self._lock, self._db:
            self._db.execute("DELETE FROM months WHERE year = ?", (year,))
            self._db.executemany("INSERT INTO months (year, month, kwh) VALUES (?, ?, ?)", rows)
            self._db.execute(
                "INSERT INTO year_sync (year, fetched_at) VALUES (?, ?) ON CONFLICT(year) DO UPDATE SET fetched_at = excluded.fetched_at",
                (year, stamp),
            )

    def year_months(self, year: int) -> dict[int, float]:
        _check_year(year)
        with self._lock:
            rows = self._db.execute("SELECT month, kwh FROM months WHERE year = ? ORDER BY month", (year,)).fetchall()
        return dict(rows)

    def year_fetched_at(self, year: int) -> float | None:
        _check_year(year)
        with self._lock:
            row = self._db.execute("SELECT fetched_at FROM year_sync WHERE year = ?", (year,)).fetchone()
        return row[0] if row else None

    def year_state(self, year: int) -> Freshness:
        start, end = _year_bounds(year, self.tz)
        return freshness(self.year_fetched_at(year), start, end, self._now(), self.policy)

    # ---- grand total ---------------------------------------------------

    def save_total(self, kwh: float, *, fetched_at: float | None = None) -> None:
        value, stamp = _kwh(kwh), self._stamp(fetched_at)
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO total (id, kwh, fetched_at) VALUES (1, ?, ?) ON CONFLICT(id) DO UPDATE SET kwh = excluded.kwh, fetched_at = excluded.fetched_at",
                (value, stamp),
            )

    def total(self) -> tuple[float, float] | None:
        """(kWh, fetched_at) or None when the total has not been fetched yet."""
        with self._lock:
            row = self._db.execute("SELECT kwh, fetched_at FROM total WHERE id = 1").fetchone()
        return (row[0], row[1]) if row else None

    def total_state(self) -> Freshness:
        saved = self.total()
        if saved is None:
            return Freshness.MISSING
        age = self._now() - saved[1]
        return Freshness.FRESH if age < self.policy.current_ttl_seconds else Freshness.STALE

    # ---- hours of the day ---------------------------------------------------

    def save_day_hours(
        self,
        day: date,
        hours: Mapping[int, float],
        *,
        fetched_at: float | None = None,
    ) -> None:
        """Replaces all hours of the given day with the ones provided and stores the fetch time.

        Pass only hours that have data: a missing hour is "no data", an entry of
        0.0 is a measured zero (the same rule as for days).
        """
        _check_day(day)
        rows = []
        for hour, kwh in hours.items():
            if isinstance(hour, bool) or not isinstance(hour, int) or not 0 <= hour <= 23:
                raise StoreError(f"Hour must be an integer in 0-23, got {hour!r}")
            rows.append((day.isoformat(), hour, _kwh(kwh)))
        stamp = self._stamp(fetched_at)
        with self._lock, self._db:
            self._db.execute("DELETE FROM hours WHERE date = ?", (day.isoformat(),))
            self._db.executemany("INSERT INTO hours (date, hour, kwh) VALUES (?, ?, ?)", rows)
            self._db.execute(
                "INSERT INTO day_sync (date, fetched_at) VALUES (?, ?) ON CONFLICT(date) DO UPDATE SET fetched_at = excluded.fetched_at",
                (day.isoformat(), stamp),
            )

    def day_hours(self, day: date) -> dict[int, float]:
        """Hours with data for the day, ascending. A missing hour is absent here (not zero)."""
        _check_day(day)
        with self._lock:
            rows = self._db.execute(
                "SELECT hour, kwh FROM hours WHERE date = ? ORDER BY hour",
                (day.isoformat(),),
            ).fetchall()
        return dict(rows)

    def day_hours_fetched_at(self, day: date) -> float | None:
        _check_day(day)
        with self._lock:
            row = self._db.execute("SELECT fetched_at FROM day_sync WHERE date = ?", (day.isoformat(),)).fetchone()
        return row[0] if row else None

    # ---- live power statistics (today's average/maximum) ------------------

    def record_power_sample(self, day: date, power_w: float, ts: float) -> None:
        """Fold one live reading into the day's aggregate (count/sum/max)."""
        _check_day(day)
        if isinstance(power_w, bool) or not isinstance(power_w, (int, float)) or not math.isfinite(power_w) or power_w < 0:
            raise StoreError(f"Invalid power reading: {power_w!r}")
        stamp = self._stamp(ts)
        with self._lock, self._db:
            self._db.execute(
                """
                INSERT INTO power_stats (date, samples, sum_w, max_w, max_at)
                VALUES (?, 1, ?, ?, ?)
                ON CONFLICT(date) DO UPDATE SET
                    samples = samples + 1,
                    sum_w = sum_w + excluded.sum_w,
                    max_w = CASE WHEN excluded.max_w > max_w THEN excluded.max_w ELSE max_w END,
                    max_at = CASE WHEN excluded.max_w > max_w THEN excluded.max_at ELSE max_at END
                """,
                (day.isoformat(), float(power_w), float(power_w), stamp),
            )
            self._db.execute(
                """
                INSERT INTO power_peak (id, max_w, max_at) VALUES (1, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    max_w = CASE WHEN excluded.max_w > max_w THEN excluded.max_w ELSE max_w END,
                    max_at = CASE WHEN excluded.max_w > max_w THEN excluded.max_at ELSE max_at END
                """,
                (float(power_w), stamp),
            )

    def power_stats(self, day: date) -> dict | None:
        """Aggregate live-power stats for `day`, or None when nothing was recorded."""
        _check_day(day)
        with self._lock:
            row = self._db.execute(
                "SELECT samples, sum_w, max_w, max_at FROM power_stats WHERE date = ?",
                (day.isoformat(),),
            ).fetchone()
        if row is None:
            return None
        samples, sum_w, max_w, max_at = row
        return {
            "date": day.isoformat(),
            "samples": samples,
            "avg_w": sum_w / samples if samples else None,
            "max_w": max_w,
            "max_at": max_at,
        }

    def power_peak(self) -> dict | None:
        """Highest live power reading ever recorded, or None when reset/empty."""
        with self._lock:
            row = self._db.execute("SELECT max_w, max_at FROM power_peak WHERE id = 1").fetchone()
        if row is None:
            return None
        return {"max_w": row[0], "max_at": row[1]}

    def reset_power_peak(self) -> None:
        """Forget the historical peak; the next sample starts a new one."""
        with self._lock, self._db:
            self._db.execute("DELETE FROM power_peak WHERE id = 1")

    def day_state(self, day: date) -> Freshness:
        _check_day(day)
        start, end = _day_bounds(day, self.tz)
        return freshness(self.day_hours_fetched_at(day), start, end, self._now(), self.policy)
