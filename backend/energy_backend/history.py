"""Historia zużycia: cache + kolejka pobierania z chmury (PLAN.md, etap 1).

`HistoryService` implementuje `HistoryProvider` (server.py): odpowiada na
zapytania z widgetu natychmiast, z cache (store.py), a brakujące lub nieświeże
dane pobiera w tle przez wymienny `Fetcher` (docelowo cloud.py).

Zasady:
- dane świeże: odpowiedź z cache (status "ok"),
- dane nieświeże: odpowiedź z cache od razu i odświeżenie w tle,
- dane nigdy nie pobrane: status "loading" i pobranie w tle; gdy pobranie się nie
  udało, status "error" z komunikatem (kolejna próba najwcześniej po
  `error_retry_seconds`, żeby widget odpytujący co kilka sekund nie zasypywał chmury),
- jedno zapytanie naraz i pauza `request_pause` między zapytaniami; po błędzie
  limitu (docs/TUYA_API.md §9) cała kolejka czeka `rate_limit_backoff`, a zapytanie
  jest ponawiane samo.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from datetime import date, datetime
from typing import Any, Callable, Mapping, Protocol

from .store import Freshness, Store

log = logging.getLogger(__name__)

Key = tuple  # ("month", rok, miesiąc) | ("year", rok) | ("total",)


class FetchError(Exception):
    """Pobranie z chmury się nie udało; komunikat jest widoczny dla użytkownika."""


class RateLimitedError(FetchError):
    """Chmura odrzuciła zapytanie z powodu limitu (docs/TUYA_API.md §9)."""


class Fetcher(Protocol):
    """Źródło danych historycznych (chmura Tuya)."""

    def fetch_month_days(self, year: int, month: int) -> Mapping[date, float]: ...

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
        self.earliest_year = earliest_year  # dalej wstecz nie szukamy początku danych
        self.clock = clock or store.clock  # ten sam zegar co w cache, żeby świeżość była spójna

        self._queue: queue.Queue[Key] = queue.Queue()
        self._lock = threading.Lock()
        self._pending: set[Key] = set()
        self._errors: dict[Key, tuple[str, float]] = {}
        self._last_sync_at: float | None = None
        self._last_error: str | None = None
        # tylko wątek roboczy (albo test wywołujący process_one):
        self._last_request_at: float | None = None
        self._blocked_until = 0.0
        self._stop: threading.Event | None = None
        self._thread: threading.Thread | None = None

    # ---- odpowiedzi dla serwera -----------------------------------------------

    def month(self, year: int, month: int) -> dict[str, Any]:
        key: Key = ("month", year, month)
        base = {"year": year, "month": month}
        return self._resolve(
            key,
            self.store.month_state(year, month),
            ok=lambda: self._month_ok(year, month),
            loading=lambda: {**base, "status": "loading", "fetched_at": None,
                             "days": [], "total_kwh": None},
            error=lambda msg: {**base, "status": "error", "fetched_at": None,
                               "days": [], "total_kwh": None, "error": msg},
        )

    def year(self, year: int) -> dict[str, Any]:
        key: Key = ("year", year)
        return self._resolve(
            key,
            self.store.year_state(year),
            ok=lambda: self._year_ok(year),
            loading=lambda: {"year": year, "status": "loading", "fetched_at": None,
                             "months": [], "total_kwh": None},
            error=lambda msg: {"year": year, "status": "error", "fetched_at": None,
                               "months": [], "total_kwh": None, "error": msg},
        )

    def total(self) -> dict[str, Any]:
        return self._resolve(
            ("total",),
            self.store.total_state(),
            ok=self._total_ok,
            loading=lambda: {"status": "loading", "fetched_at": None, "total_kwh": None},
            error=lambda msg: {"status": "error", "fetched_at": None,
                               "total_kwh": None, "error": msg},
        )

    def data_range(self) -> dict[str, Any]:
        """Pierwszy miesiąc z danymi (do ograniczenia nawigacji w widgecie).

        Ustalany z widoków rocznych (cache), od bieżącego roku wstecz: rok, w którym dane
        zaczynają się później niż w styczniu, kończy poszukiwania; rok zaczynający się
        w styczniu każe sprawdzić poprzedni. Gdy bieżący rok jest pusty, sprawdzamy jeszcze
        poprzedni (początek stycznia). Typowo wystarczy jedno–dwa zapytania do chmury,
        a wynik jest potem w cache.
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
                return {"status": "error", "fetched_at": None, "first_month": None,
                        "error": payload["error"]}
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
        """Stan do /health: ostatnia udana synchronizacja, ostatni błąd i liczba zadań."""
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
            self._schedule(key)  # odświeżenie w tle, a stare dane oddajemy od razu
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
        """Komunikat ostatniego błędu tego zapytania, jeśli jest jeszcze świeży. Pod blokadą."""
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

    # ---- składanie odpowiedzi "ok" ------------------------------------------------

    def _stamp(self, fetched_at: float | None) -> float:
        # okres z przyszłości nie ma czego pobierać, więc nie ma też czasu pobrania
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

    # ---- kolejka pobierania -------------------------------------------------------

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
        """Wykonuje jedno zadanie z kolejki. Zwraca False, gdy nic nie zrobiono.

        `wait(opóźnienie)` realizuje pauzę (np. Event.wait); jeśli zwróci prawdę,
        trzeba przerwać (zatrzymanie usługi), a zadanie wraca do kolejki.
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
                self._last_error = f"Limit zapytań do chmury: ponowię za {self.rate_limit_backoff:g} s"
            log.warning("Limit zapytań do chmury (%s); ponawiam za %g s", exc, self.rate_limit_backoff)
        except Exception as exc:  # FetchError, błędy sieci i StoreError przy błędnych danych
            message = str(exc) or exc.__class__.__name__
            with self._lock:
                self._errors[key] = (message, self.clock())
                self._last_error = message
            log.warning("Nie udało się pobrać %s: %s", key, message)
        finally:
            if requeue:
                self._queue.put(key)
            else:
                with self._lock:
                    self._pending.discard(key)

    def run(self, stop: Any) -> None:
        """Pętla wątku roboczego; `stop` to threading.Event."""
        while not stop.is_set():
            self.process_one(timeout=0.5, wait=stop.wait)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self.run, args=(self._stop,), name="history-fetcher", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        if self._stop is not None:
            self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None
