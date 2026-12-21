"""Cache SQLite dla danych historycznych (PLAN.md, etap 1).

Przechowuje to, co backend pobrał z chmury Tuya, żeby nie pytać o to samo
drugi raz (limity: docs/TUYA_API.md §9). Nie wie nic o sieci: tylko zapisuje dane,
odczytuje je i mówi, czy są jeszcze świeże.

Brak dnia a zero (docs/TUYA_API.md §7): dzień bez wpisu w tabeli `days` to "brak
danych", a wpis z 0.0 to "zmierzono zero kWh". Nigdy ich nie mieszamy.

Reguły świeżości (okres = miesiąc, rok albo "całość"):
- okres, który jeszcze trwa, jest odświeżany co `current_ttl_seconds`,
- okres zakończony pozostaje "otwarty" jeszcze przez `final_margin_seconds`
  (zapas na spóźnione dane z chmury; domyślnie doba, do potwierdzenia
  doświadczalnie) i dopiero pobranie wykonane PO tym czasie uznajemy za
  ostateczne: taki okres nie jest już nigdy pobierany ponownie,
- okres z przyszłości jest "świeży", bo nie ma czego pobierać.

Granice miesięcy i lat liczone są w strefie `tz` (domyślnie lokalnej).
"""

from __future__ import annotations

import math
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, tzinfo
from enum import Enum
from pathlib import Path
from typing import Callable, Mapping

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS days (
    date TEXT PRIMARY KEY,            -- YYYY-MM-DD; tylko dni, dla których są dane
    kwh  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS month_sync (
    year INTEGER NOT NULL,
    month INTEGER NOT NULL,
    fetched_at REAL NOT NULL,         -- kiedy pobrano dni tego miesiąca
    PRIMARY KEY (year, month)
);
CREATE TABLE IF NOT EXISTS months (   -- sumy miesięczne do widoku rocznego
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
"""


class StoreError(Exception):
    """Nieprawidłowe dane wejściowe albo nieobsługiwany plik bazy."""


class Freshness(Enum):
    MISSING = "missing"  # nigdy nie pobrano
    STALE = "stale"      # dane są, ale trzeba je odświeżyć
    FRESH = "fresh"      # nic do zrobienia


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
    """Czysta funkcja decyzyjna dla okresu [start_ts, end_ts)."""
    if now < start_ts:
        return Freshness.FRESH
    if fetched_at is None:
        return Freshness.MISSING
    open_until = end_ts + policy.final_margin_seconds
    if now < open_until:
        age = now - fetched_at
        return Freshness.FRESH if age < policy.current_ttl_seconds else Freshness.STALE
    return Freshness.FRESH if fetched_at >= open_until else Freshness.STALE


# ---- pomocnicze -----------------------------------------------------------


def _check_year(year: int) -> None:
    if isinstance(year, bool) or not isinstance(year, int) or not 2000 <= year <= 2100:
        raise StoreError(f"Zły rok: {year!r}")


def _check_month(year: int, month: int) -> None:
    _check_year(year)
    if isinstance(month, bool) or not isinstance(month, int) or not 1 <= month <= 12:
        raise StoreError(f"Zły miesiąc: {month!r}")


def _kwh(value: object) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        raise StoreError(f"kWh musi być skończoną liczbą >= 0, jest {value!r}")
    return float(value)


def _month_range(year: int, month: int) -> tuple[str, str]:
    """Pierwszy dzień miesiąca i pierwszy dzień następnego (ISO), do zapytań po zakresie."""
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    return date(year, month, 1).isoformat(), nxt.isoformat()


def _month_bounds(year: int, month: int, tz: tzinfo | None) -> tuple[float, float]:
    start = datetime(year, month, 1, tzinfo=tz)
    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=tz)
    return start.timestamp(), end.timestamp()


def _year_bounds(year: int, tz: tzinfo | None) -> tuple[float, float]:
    return (
        datetime(year, 1, 1, tzinfo=tz).timestamp(),
        datetime(year + 1, 1, 1, tzinfo=tz).timestamp(),
    )


# ---- magazyn --------------------------------------------------------------


class Store:
    """Cache historii. Bezpieczny wątkowo (jedno połączenie, blokada)."""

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
        if target != ":memory:":
            file = Path(path).expanduser()
            file.parent.mkdir(parents=True, exist_ok=True)
            target = str(file)
        self._db = sqlite3.connect(target, check_same_thread=False)
        try:
            self._init_schema(in_memory=(target == ":memory:"))
        except Exception:
            self._db.close()
            raise

    def _init_schema(self, *, in_memory: bool) -> None:
        with self._lock:
            version = self._db.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise StoreError(
                    f"Baza ma nowszy schemat ({version}) niż obsługiwany ({SCHEMA_VERSION})."
                )
            if not in_memory:
                self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(_SCHEMA)
            self._db.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _now(self) -> float:
        return self.clock()

    def _stamp(self, fetched_at: float | None) -> float:
        return self._now() if fetched_at is None else float(fetched_at)

    # ---- dni miesiąca -----------------------------------------------------

    def save_month_days(
        self,
        year: int,
        month: int,
        days: Mapping[date, float],
        *,
        fetched_at: float | None = None,
    ) -> None:
        """Zastępuje wszystkie dni danego miesiąca podanymi i zapisuje czas pobrania."""
        _check_month(year, month)
        rows = []
        for day, kwh in days.items():
            if isinstance(day, datetime) or not isinstance(day, date):
                raise StoreError(f"Klucz musi być datą (date), jest {day!r}")
            if (day.year, day.month) != (year, month):
                raise StoreError(f"Dzień {day} nie należy do miesiąca {year}-{month:02d}")
            rows.append((day.isoformat(), _kwh(kwh)))
        first, nxt = _month_range(year, month)
        stamp = self._stamp(fetched_at)
        with self._lock, self._db:
            self._db.execute("DELETE FROM days WHERE date >= ? AND date < ?", (first, nxt))
            self._db.executemany("INSERT INTO days (date, kwh) VALUES (?, ?)", rows)
            self._db.execute(
                "INSERT INTO month_sync (year, month, fetched_at) VALUES (?, ?, ?) "
                "ON CONFLICT(year, month) DO UPDATE SET fetched_at = excluded.fetched_at",
                (year, month, stamp),
            )

    def month_days(self, year: int, month: int) -> list[tuple[date, float]]:
        """Dni z danymi, rosnąco. Dnia bez wpisu tu nie ma (to nie jest zero)."""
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
            row = self._db.execute(
                "SELECT fetched_at FROM month_sync WHERE year = ? AND month = ?", (year, month)
            ).fetchone()
        return row[0] if row else None

    def month_state(self, year: int, month: int) -> Freshness:
        start, end = _month_bounds(year, month, self.tz)
        return freshness(self.month_fetched_at(year, month), start, end, self._now(), self.policy)

    # ---- miesiące roku ----------------------------------------------------

    def save_year_months(
        self,
        year: int,
        months: Mapping[int, float],
        *,
        fetched_at: float | None = None,
    ) -> None:
        """Zastępuje sumy miesięczne roku. Podawaj tylko miesiące, które mają dane."""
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
                "INSERT INTO year_sync (year, fetched_at) VALUES (?, ?) "
                "ON CONFLICT(year) DO UPDATE SET fetched_at = excluded.fetched_at",
                (year, stamp),
            )

    def year_months(self, year: int) -> dict[int, float]:
        _check_year(year)
        with self._lock:
            rows = self._db.execute(
                "SELECT month, kwh FROM months WHERE year = ? ORDER BY month", (year,)
            ).fetchall()
        return dict(rows)

    def year_fetched_at(self, year: int) -> float | None:
        _check_year(year)
        with self._lock:
            row = self._db.execute(
                "SELECT fetched_at FROM year_sync WHERE year = ?", (year,)
            ).fetchone()
        return row[0] if row else None

    def year_state(self, year: int) -> Freshness:
        start, end = _year_bounds(year, self.tz)
        return freshness(self.year_fetched_at(year), start, end, self._now(), self.policy)

    # ---- suma całkowita ---------------------------------------------------

    def save_total(self, kwh: float, *, fetched_at: float | None = None) -> None:
        value, stamp = _kwh(kwh), self._stamp(fetched_at)
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO total (id, kwh, fetched_at) VALUES (1, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET kwh = excluded.kwh, fetched_at = excluded.fetched_at",
                (value, stamp),
            )

    def total(self) -> tuple[float, float] | None:
        """(kWh, fetched_at) albo None, gdy sumy jeszcze nie pobrano."""
        with self._lock:
            row = self._db.execute("SELECT kwh, fetched_at FROM total WHERE id = 1").fetchone()
        return (row[0], row[1]) if row else None

    def total_state(self) -> Freshness:
        saved = self.total()
        if saved is None:
            return Freshness.MISSING
        age = self._now() - saved[1]
        return Freshness.FRESH if age < self.policy.current_ttl_seconds else Freshness.STALE
