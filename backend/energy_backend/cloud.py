"""Consumption history from the Tuya cloud (docs/PROJECT.md).

`CloudFetcher` implements `Fetcher` (history.py): it translates queries about days,
months and the total into mobile Tuya API actions (docs/TUYA_API.md §6) and converts replies
into numbers in kWh. It does no pausing or retries: that is `HistoryService`'s job
(docs/TUYA_API.md §9). It logs in once for the whole lifetime of the process.

The login layer (`TuyaAPI`) comes from the tuya/ directory (see tuya/README.md) and is
injected via `api_factory`, so the whole module can be tested on a stub.

Assumptions to confirm on a real account (docs/TUYA_API.md gives one
example reply each):
- in the months reply, the `min` field is the first month with data,
- the days reply always contains the `days` and `values` keys (even when empty),
- errors may come as an exception from the tuya module or as a dict with `errorCode`.

Check this with:

    python -m energy_backend.cloud probe
"""

from __future__ import annotations

import logging
import math
import re
import threading
from collections.abc import Callable, Mapping
from datetime import date, timedelta
from typing import Any

from .config import ConfigError
from .history import FetchError, RateLimitedError

log = logging.getLogger(__name__)

DP_ENERGY = 17  # add_ele: energy increment reported to the cloud (docs/TUYA_API.md §1)
STAT_TOTAL = "tuya.m.dp.stat.total"
STAT_DAYS = "tuya.m.dp.stat.days.list"
STAT_HOURS = "tuya.m.dp.rang.stat.hour.list"  # per-hour sums for one day (docs/TUYA_API.md §6)
STAT_MONTHS = "tuya.m.dp.rang.stat.month.list"

_DAY_KEY = re.compile(r"^(\d{2})-(\d{2})$")
_MONTH_KEY = re.compile(r"^(\d{4})(\d{2})$")
_HOUR_KEY = re.compile(r"^(\d{4})(\d{2})(\d{2})(\d{2})$")


def classify_error(text: str, *, prefix: str = "") -> FetchError:
    """Converts an error message into the right exception (the request limit needs separate handling)."""
    upper = text.upper()
    message = f"{prefix}{text}"
    if "REQUEST_TOO_FREQUENTLY" in upper:
        return RateLimitedError(message)
    if "USER_PASSWD_WRONG" in upper:
        return FetchError(f"{message} (wrong Tuya password; update it with: python -m energy_backend.config set-password)")
    if "API_NOT_FOUND" in upper or "ILLEGAL_ACCESS" in upper:
        return FetchError(f"{message} (the cloud rejected the action; the API may have changed, see docs/TUYA_API.md §12)")
    return FetchError(message)


def _kwh(value: Any, what: str) -> float:
    try:
        if isinstance(value, bool):
            raise ValueError
        number = float(value)
    except (TypeError, ValueError):
        raise FetchError(f"Invalid energy value in cloud reply ({what}): {value!r}") from None
    if not math.isfinite(number) or number < 0:
        raise FetchError(f"Invalid energy value in cloud reply ({what}): {value!r}")
    return number


def _raise_for_payload(result: Any, action: str) -> None:
    if not isinstance(result, dict):
        raise FetchError(f"Unexpected cloud reply for {action}: {result!r}")
    if result.get("success") is False or "errorCode" in result:
        text = f"{result.get('errorCode', '')} {result.get('errorMsg', '')}".strip() or "unknown error"
        raise classify_error(text, prefix=f"Cloud returned an error for {action}: ")


class CloudFetcher:
    """Fetches historical data from the Tuya cloud; thread-safe (queries one at a time)."""

    def __init__(
        self,
        api_factory: Callable[[], Any],
        dev_id: str,
        *,
        today: Callable[[], date] = date.today,
        on_response: Callable[[str, Mapping[str, Any], Any], None] | None = None,
    ):
        self._api_factory = api_factory
        self.dev_id = dev_id
        self._today = today
        self._on_response = on_response  # preview of raw replies (diagnostics)
        self._api: Any = None
        self._lock = threading.Lock()

    # ---- connection ---------------------------------------------------------------

    def _ensure_api(self) -> Any:
        if self._api is None:
            try:
                api = self._api_factory()
                api.login()
            except FetchError:
                raise
            except Exception as exc:
                raise classify_error(
                    str(exc) or exc.__class__.__name__,
                    prefix="Cloud login failed: ",
                ) from exc
            self._api = api  # remember it only after a successful login
            log.info("Logged in to the Tuya cloud")
        return self._api

    def _call(self, action: str, params: Mapping[str, Any]) -> dict[str, Any]:
        data = {"devId": self.dev_id, "dpId": DP_ENERGY, "type": "sum", **params}
        with self._lock:
            api = self._ensure_api()
            try:
                result = api._api({"action": action}, data)
            except FetchError:
                raise
            except Exception as exc:
                upper = (str(exc) or "").upper()
                if "USER_PASSWD_WRONG" in upper or "USER_SESSION_INVALID" in upper or exc.__class__.__name__ in {"InvalidAuthentication", "InvalidUserSession"}:
                    # The next attempt will create a new session and re-read the password from keyring/env.
                    self._api = None
                raise classify_error(
                    str(exc) or exc.__class__.__name__,
                    prefix=f"Query {action} failed: ",
                ) from exc
        if self._on_response is not None:
            self._on_response(action, data, result)
        _raise_for_payload(result, action)
        return result

    # ---- data ---------------------------------------------------------------------

    def fetch_total(self) -> float:
        result = self._call(STAT_TOTAL, {})
        if "total" not in result:
            raise FetchError("Cloud reply does not contain the total field")
        return _kwh(result["total"], "total")

    def fetch_month_days(self, year: int, month: int) -> dict[date, float]:
        first = date(year, month, 1)
        last = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
        today = self._today()
        if first > today:
            return {}  # the future: nothing to query
        end = min(last, today)
        result = self._call(
            STAT_DAYS,
            {"startDay": first.strftime("%Y%m%d"), "endDay": end.strftime("%Y%m%d")},
        )
        days, values = result.get("days"), result.get("values")
        if not isinstance(days, list) or not isinstance(values, list):
            raise FetchError("Cloud reply does not contain the days and values lists")
        if len(days) != len(values):
            raise FetchError(f"The days ({len(days)}) and values ({len(values)}) lists have different lengths")
        out: dict[date, float] = {}
        for key, raw in zip(days, values, strict=True):
            match = _DAY_KEY.match(str(key))
            if not match:
                raise FetchError(f"Invalid day in cloud reply: {key!r}")
            try:
                day = date(year, int(match.group(1)), int(match.group(2)))
            except ValueError:
                raise FetchError(f"Invalid day in cloud reply: {key!r}") from None
            if day.month == month:
                out[day] = _kwh(raw, f"day {key}")
        return out

    def fetch_day_hours(self, day: date) -> dict[int, float]:
        """Per-hour kWh for one day (hour -> kWh, only hours with data).

        Hours absent from the reply are "no data", not zero (docs/TUYA_API.md §6:
        the cloud rounds each value to 0.01 kWh, so the hours may not add up
        exactly to the daily total from the days action).
        """
        if day > self._today():
            return {}  # the future: nothing to query
        result = self._call(STAT_HOURS, {"date": day.strftime("%Y%m%d"), "auto": 1})
        if not isinstance(result, dict):
            raise FetchError("Cloud reply for the day hours is not an object")
        out: dict[int, float] = {}
        for key, raw in result.items():
            match = _HOUR_KEY.match(str(key))
            if not match:
                raise FetchError(f"Invalid hour key in cloud reply: {key!r}")
            try:
                entry_day = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
            except ValueError:
                raise FetchError(f"Invalid hour key in cloud reply: {key!r}") from None
            if entry_day != day:
                continue
            hour = int(match.group(4))
            if not 0 <= hour <= 23:
                raise FetchError(f"Invalid hour in cloud reply: {key!r}")
            out[hour] = _kwh(raw, f"hour {key}")
        return out

    def fetch_year_months(self, year: int) -> dict[int, float]:
        result = self._call(
            STAT_MONTHS,
            {"startMonth": f"{year}01", "endMonth": f"{year}12", "auto": 1},
        )
        values = result.get("result")
        if not isinstance(values, dict):
            raise FetchError("Cloud reply does not contain the result field")
        first = _MONTH_KEY.match(str(result.get("min", "")))
        first_month = (int(first.group(1)), int(first.group(2))) if first else None
        out: dict[int, float] = {}
        for key, raw in values.items():
            match = _MONTH_KEY.match(str(key))
            if not match:
                raise FetchError(f"Invalid month in cloud reply: {key!r}")
            y, m = int(match.group(1)), int(match.group(2))
            if y != year or not 1 <= m <= 12:
                continue
            kwh = _kwh(raw, f"month {key}")
            # The cloud reports "0" also for months before the device was added. Months with data
            # are those from `min` upwards (including zero ones) and any with a positive value.
            if (first_month is not None and (y, m) >= first_month) or kwh > 0:
                out[m] = kwh
        return out


def tuya_api_factory(username: str, password_getter: Callable[[], str], country_code: int) -> Callable[[], Any]:
    """`TuyaAPI` factory; the module and password are fetched only on a login attempt."""

    def factory() -> Any:
        try:
            from .tuya.api import TuyaAPI
        except ImportError as exc:
            raise FetchError("Missing tuya module: copy it as described in backend/energy_backend/tuya/README.md") from exc
        try:
            password = password_getter()
        except ConfigError as exc:
            raise FetchError(str(exc)) from exc
        return TuyaAPI(username, password, country_code=country_code)

    return factory


# ---- diagnostics ------------------------------------------------------------------


def probe(
    fetcher_factory: Callable[[Callable[[str, Mapping[str, Any], Any], None]], CloudFetcher],
    *,
    today: date | None = None,
    out: Callable[[str], None] = print,
    sleep: Callable[[float], None] = lambda _seconds: None,
    pause: float = 2.0,
) -> int:
    """Fetches the total, the current month and year once, and shows raw replies."""
    today = today or date.today()

    def show_raw(action: str, params: Mapping[str, Any], result: Any) -> None:
        out(f"  query {action} {dict(params)}")
        out(f"  raw reply: {result}")

    fetcher = fetcher_factory(show_raw)
    failures = 0
    steps = (
        ("grand total", lambda: fetcher.fetch_total(), lambda v: f"{v:.2f} kWh"),
        (
            f"days {today.year}-{today.month:02d}",
            lambda: fetcher.fetch_month_days(today.year, today.month),
            lambda v: f"{len(v)} days with data, {sum(v.values()):.2f} kWh in total",
        ),
        (
            f"months {today.year}",
            lambda: fetcher.fetch_year_months(today.year),
            lambda v: "months with data: " + (", ".join(f"{m:02d}={k:.2f}" for m, k in sorted(v.items())) or "none"),
        ),
    )
    for index, (label, run, describe) in enumerate(steps):
        out(f"[{index + 1}/{len(steps)}] {label}")
        try:
            out(f"  result: {describe(run())}")
        except FetchError as exc:
            failures += 1
            out(f"  ERROR: {exc}")
        if index + 1 < len(steps):
            sleep(pause)
    if failures == 0:
        out("Check that the values match the LEDVANCE SMART+ app and that the months with data start from the socket's first month in service.")
    return 0 if failures == 0 else 1


def _cli(argv: list[str] | None = None) -> int:
    import argparse
    import sys
    import time

    from .config import get_password, load_config

    parser = argparse.ArgumentParser(prog="python -m energy_backend.cloud", description="Tuya cloud connection diagnostics.")
    sub = parser.add_subparsers(dest="command", required=True)
    probe_cmd = sub.add_parser("probe", help="fetch the total, current month and year and show raw replies")
    probe_cmd.add_argument("--config", help="path to config.toml")
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    factory = tuya_api_factory(
        config.cloud.username,
        lambda: get_password(config.cloud.username),
        config.cloud.country_code,
    )
    return probe(
        lambda hook: CloudFetcher(factory, config.device.dev_id, on_response=hook),
        sleep=time.sleep,
        pause=config.cloud.request_pause_seconds,
    )


if __name__ == "__main__":
    raise SystemExit(_cli())
