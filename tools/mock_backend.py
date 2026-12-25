#!/usr/bin/env python3
"""Mock backend for working on the widget (docs/PROJECT.md).

Serves sample data on 127.0.0.1 in the format from docs/PROJECT.md
("HTTP API"), without Tuya, without a socket and without login limits.

Data:
- /live: a power signal generated on the fly (waves + periodic bursts), with the buffer prefilled right away so the chart has the full history from the start,
- /history/*: deterministic daily values (the same day always gives the same result), with deliberately missing days and days with 0 kWh.

Usage:
    python tools/mock_backend.py
    python tools/mock_backend.py --interval 2 --loading-delay 3
    python tools/mock_backend.py --offline
"""

from __future__ import annotations

import argparse
import math
import random
import sys
import threading
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from energy_backend.livebuffer import LiveBuffer, Sample
from energy_backend.server import ApiError, date_param, int_param, make_server


class MockState:
    """Mock state; `handle()` returns ready responses without involving HTTP."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.time,
        interval: float = 5.0,
        buffer_minutes: float = 15.0,
        since: date | None = None,
        loading_delay: float = 0.0,
        offline: bool = False,
    ):
        self.clock = clock
        self.interval = float(interval)
        self.loading_delay = float(loading_delay)
        self.offline = offline
        self.started_at = clock()
        self.since = since or (self._today() - timedelta(days=400))
        self.buffer = LiveBuffer.for_window(buffer_minutes, self.interval)
        self._first_seen: dict[tuple, float] = {}
        self._lock = threading.Lock()
        if not offline:
            self.prefill()

    # ---- live data -------------------------------------------------

    @staticmethod
    def power_at(t: float) -> float:
        base = 280 + 220 * math.sin(2 * math.pi * t / 240) + 90 * math.sin(2 * math.pi * t / 37)
        burst = 1300 if (t % 110) < 25 else 0  # e.g. a kettle every ~2 minutes
        noise = random.Random(int(t)).uniform(-25, 25)
        return max(0.0, base + burst + noise)

    def make_sample(self, t: float) -> Sample:
        power = round(self.power_at(t), 1)
        voltage = round(230 + 3 * math.sin(2 * math.pi * t / 600), 1)
        return Sample(
            time=round(t, 3),
            power_w=power,
            voltage_v=voltage,
            current_a=round(power / voltage, 3),
        )

    def prefill(self) -> None:
        cap, now = self.buffer.capacity, self.clock()
        for i in range(cap):
            self.buffer.append(self.make_sample(now - (cap - 1 - i) * self.interval))

    def tick(self) -> None:
        if not self.offline:
            self.buffer.append(self.make_sample(self.clock()))

    # ---- historical data ---------------------------------------------

    def _today(self) -> date:
        return datetime.fromtimestamp(self.clock()).date()

    def daily_kwh(self, day: date) -> float | None:
        """kWh for the given day, or None when there is no data."""
        today = self._today()
        if day < self.since or day > today:
            return None
        rng = random.Random(day.toordinal() * 7919 + 17)
        roll = rng.random()
        if roll < 0.04:
            return None  # a day with no data (not the same as zero)
        if roll < 0.07:
            return 0.0
        value = rng.uniform(0.8, 6.5) * (1.15 if day.weekday() >= 5 else 1.0)
        if day == today:  # day in progress: only part of the daily usage
            now = datetime.fromtimestamp(self.clock())
            value *= (now.hour * 60 + now.minute) / 1440
        return round(value, 2)

    def month_days(self, year: int, month: int) -> list[tuple[date, float]]:
        out = []
        day = date(year, month, 1)
        while day.month == month:
            kwh = self.daily_kwh(day)
            if kwh is not None:
                out.append((day, kwh))
            day += timedelta(days=1)
        return out

    def _is_loading(self, key: tuple) -> bool:
        if self.loading_delay <= 0:
            return False
        now = self.clock()
        with self._lock:
            first = self._first_seen.setdefault(key, now)
        return now - first < self.loading_delay

    # ---- endpoint responses ----------------------------------------

    def health(self) -> dict[str, Any]:
        latest = self.buffer.latest()
        return {
            "status": "ok",
            "device_online": not self.offline,
            "configured": True,
            "last_live_at": latest.time if latest else None,
            "last_cloud_sync_at": round(self.started_at, 3),
            "last_error": "No connection to the socket (simulated)" if self.offline else None,
        }

    def live(self, query: dict[str, list[str]]) -> dict[str, Any]:
        n = int_param(query, "n", default=24, lo=1, hi=100000)
        all_samples = self.buffer.last(100000)
        peak = max(all_samples, key=lambda s: s.power_w) if all_samples else None
        return {
            "interval_seconds": self.interval,
            "samples": [s.to_dict() for s in self.buffer.last(n)],
            "peak_w": peak.power_w if peak else None,
            "peak_at": peak.time if peak else None,
        }

    def power_stats(self, query: dict[str, list[str]]) -> dict[str, Any]:
        values = query.get("date")
        day = date.fromisoformat(values[0]) if values else self._today()
        same_day = [s for s in self.buffer.last() if datetime.fromtimestamp(s.time).date() == day]
        if not same_day:
            return {"date": day.isoformat(), "samples": 0, "avg_w": None, "max_w": None, "max_at": None}
        peak = max(same_day, key=lambda s: s.power_w)
        return {
            "date": day.isoformat(),
            "samples": len(same_day),
            "avg_w": sum(s.power_w for s in same_day) / len(same_day),
            "max_w": peak.power_w,
            "max_at": peak.time,
        }

    def history_month(self, query: dict[str, list[str]]) -> dict[str, Any]:
        year = int_param(query, "year", lo=2000, hi=2100)
        month = int_param(query, "month", lo=1, hi=12)
        base = {"year": year, "month": month}
        if self._is_loading(("month", year, month)):
            return {**base, "status": "loading", "fetched_at": None, "days": [], "total_kwh": None}
        days = self.month_days(year, month)
        return {
            **base,
            "status": "ok",
            "fetched_at": round(self.clock(), 3),
            "days": [{"date": d.isoformat(), "kwh": k} for d, k in days],
            "total_kwh": round(sum(k for _, k in days), 2) if days else None,
        }

    def hourly_kwh(self, day: date) -> list[float | None]:
        """24 hourly values adding up to the daily total (None = no data)."""
        daily = self.daily_kwh(day)
        if daily is None:
            return [None] * 24
        today = self._today()
        weights = [0.55 + 0.30 * math.sin((h - 6) / 24 * 2 * math.pi) + (0.55 if h in (7, 8, 18, 19, 20) else 0.0) for h in range(24)]
        if day == today:
            now = datetime.fromtimestamp(self.clock())
            weights = [w if h <= now.hour else 0.0 for h, w in enumerate(weights)]
        total_weight = sum(weights) or 1.0
        hours: list[float | None] = [round(daily * w / total_weight, 2) if w > 0 else None for w in weights]
        present = [h for h in hours if h is not None]
        if present:  # absorb the rounding drift into the largest hour
            drift = round(daily - round(sum(present), 2), 2)
            if drift:
                peak = max(range(24), key=lambda h: hours[h] if hours[h] is not None else -1.0)
                hours[peak] = round((hours[peak] or 0.0) + drift, 2)
        return hours

    def history_day(self, query: dict[str, list[str]]) -> dict[str, Any]:
        day = date_param(query, "date")
        base = {"date": day.isoformat()}
        if self._is_loading(("day", day.isoformat())):
            return {**base, "status": "loading", "fetched_at": None, "hours": [], "total_kwh": None}
        hours = self.hourly_kwh(day)
        present = [kwh for kwh in hours if kwh is not None]
        return {
            **base,
            "status": "ok",
            "fetched_at": round(self.clock(), 3),
            "hours": [{"hour": h, "kwh": kwh} for h, kwh in enumerate(hours)],
            "total_kwh": round(sum(present), 2) if present else None,
        }

    def history_year(self, query: dict[str, list[str]]) -> dict[str, Any]:
        year = int_param(query, "year", lo=2000, hi=2100)
        if self._is_loading(("year", year)):
            return {"year": year, "status": "loading", "fetched_at": None, "months": [], "total_kwh": None}
        months = []
        for month in range(1, 13):
            days = self.month_days(year, month)
            months.append({"month": month, "kwh": round(sum(k for _, k in days), 2) if days else None})
        known = [m["kwh"] for m in months if m["kwh"] is not None]
        return {
            "year": year,
            "status": "ok",
            "fetched_at": round(self.clock(), 3),
            "months": months,
            "total_kwh": round(sum(known), 2) if known else None,
        }

    def history_total(self) -> dict[str, Any]:
        if self._is_loading(("total",)):
            return {"status": "loading", "fetched_at": None, "total_kwh": None}
        total, day, today = 0.0, self.since, self._today()
        while day <= today:
            total += self.daily_kwh(day) or 0.0
            day += timedelta(days=1)
        return {"status": "ok", "fetched_at": round(self.clock(), 3), "total_kwh": round(total, 2)}

    def history_range(self) -> dict[str, Any]:
        if self._is_loading(("range",)):
            return {"status": "loading", "fetched_at": None, "first_month": None}
        return {
            "status": "ok",
            "fetched_at": round(self.clock(), 3),
            "first_month": {"year": self.since.year, "month": self.since.month},
        }

    def handle(self, path: str, query: dict[str, list[str]], *, method: str = "GET", body: Any = None) -> dict[str, Any]:
        if method != "GET":
            raise ApiError(405, "Mock serves only GET")
        routes = {
            "/health": lambda: self.health(),
            "/live": lambda: self.live(query),
            "/power-stats": lambda: self.power_stats(query),
            "/history/month": lambda: self.history_month(query),
            "/history/day": lambda: self.history_day(query),
            "/history/year": lambda: self.history_year(query),
            "/history/total": lambda: self.history_total(),
            "/history/range": lambda: self.history_range(),
        }
        if path not in routes:
            raise ApiError(404, f"Unknown endpoint: {path}")
        return routes[path]()


def create_server(state: MockState, host: str = "127.0.0.1", port: int = 8787, quiet: bool = False) -> ThreadingHTTPServer:
    """The HTTP layer is shared with the real backend (energy_backend.server)."""
    return make_server(state.handle, host, port, quiet=quiet)


def start_sampler(state: MockState, stop: threading.Event) -> threading.Thread:
    def run() -> None:
        while not stop.wait(state.interval):
            state.tick()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mock energy-monitor backend.")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--interval", type=float, default=5.0, help="live sample interval (s)")
    parser.add_argument("--buffer-minutes", type=float, default=15.0)
    parser.add_argument("--since", type=date.fromisoformat, help="device added date (YYYY-MM-DD)")
    parser.add_argument("--loading-delay", type=float, default=0.0, help="for this many seconds the first query for a period returns status 'loading'")
    parser.add_argument("--offline", action="store_true", help="simulate an unavailable socket")
    parser.add_argument("--quiet", action="store_true", help="do not log requests")
    args = parser.parse_args(argv)

    state = MockState(
        interval=args.interval,
        buffer_minutes=args.buffer_minutes,
        since=args.since,
        loading_delay=args.loading_delay,
        offline=args.offline,
    )
    server = create_server(state, port=args.port, quiet=args.quiet)
    stop = threading.Event()
    start_sampler(state, stop)

    base = f"http://127.0.0.1:{server.server_address[1]}"
    print(f"Mock backend running: {base}  (Ctrl+C to stop)")
    print(f"  curl '{base}/health'")
    print(f"  curl '{base}/live?n=5'")
    print(f"  curl '{base}/history/month?year={date.today().year}&month={date.today().month}'")
    print(f"  curl '{base}/history/year?year={date.today().year}'")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
