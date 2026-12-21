"""Historia zużycia z chmury Tuya (PLAN.md, etap 1).

`CloudFetcher` implementuje `Fetcher` (history.py): tłumaczy zapytania o dni,
miesiące i sumę na akcje mobilnego API Tuya (docs/TUYA_API.md §6) i zamienia odpowiedzi
na liczby w kWh. Nie robi pauz ani ponowień: to zadanie `HistoryService`
(docs/TUYA_API.md §9). Loguje się raz na cały czas życia procesu.

Warstwa logowania (`TuyaAPI`) pochodzi z katalogu tuya/ (zob. tuya/README.md) i jest
wstrzykiwana przez `api_factory`, więc cały moduł da się testować na atrapie.

Założenia do potwierdzenia na prawdziwym koncie (docs/TUYA_API.md podaje po jednym
przykładzie odpowiedzi):
- w odpowiedzi o miesiące pole `min` to pierwszy miesiąc z danymi,
- odpowiedź o dni zawsze zawiera klucze `days` i `values` (także gdy są puste),
- błędy mogą przyjść jako wyjątek z modułu tuya albo jako słownik z `errorCode`.

Sprawdzisz to poleceniem:

    python -m energy_backend.cloud probe
"""

from __future__ import annotations

import logging
import math
import re
import threading
from datetime import date, timedelta
from typing import Any, Callable, Mapping

from .config import ConfigError
from .history import FetchError, RateLimitedError

log = logging.getLogger(__name__)

DP_ENERGY = 17  # add_ele: przyrost energii raportowany do chmury (docs/TUYA_API.md §1)
STAT_TOTAL = "tuya.m.dp.stat.total"
STAT_DAYS = "tuya.m.dp.stat.days.list"
STAT_MONTHS = "tuya.m.dp.rang.stat.month.list"

_DAY_KEY = re.compile(r"^(\d{2})-(\d{2})$")
_MONTH_KEY = re.compile(r"^(\d{4})(\d{2})$")


def classify_error(text: str, *, prefix: str = "") -> FetchError:
    """Zamienia komunikat błędu na właściwy wyjątek (limit zapytań wymaga osobnej obsługi)."""
    upper = text.upper()
    message = f"{prefix}{text}"
    if "REQUEST_TOO_FREQUENTLY" in upper:
        return RateLimitedError(message)
    if "USER_PASSWD_WRONG" in upper:
        return FetchError(
            f"{message} (błędne hasło Tuya; zaktualizuj je poleceniem: "
            "python -m energy_backend.config set-password)"
        )
    if "API_NOT_FOUND" in upper or "ILLEGAL_ACCESS" in upper:
        return FetchError(
            f"{message} (chmura odrzuciła akcję; API mogło się zmienić, zob. docs/TUYA_API.md §12)"
        )
    return FetchError(message)


def _kwh(value: Any, what: str) -> float:
    try:
        if isinstance(value, bool):
            raise ValueError
        number = float(value)
    except (TypeError, ValueError):
        raise FetchError(f"Nieprawidłowa wartość energii w odpowiedzi chmury ({what}): {value!r}") from None
    if not math.isfinite(number) or number < 0:
        raise FetchError(f"Nieprawidłowa wartość energii w odpowiedzi chmury ({what}): {value!r}")
    return number


def _raise_for_payload(result: Any, action: str) -> None:
    if not isinstance(result, dict):
        raise FetchError(f"Nieoczekiwana odpowiedź chmury dla {action}: {result!r}")
    if result.get("success") is False or "errorCode" in result:
        text = f"{result.get('errorCode', '')} {result.get('errorMsg', '')}".strip() or "nieznany błąd"
        raise classify_error(text, prefix=f"Chmura zwróciła błąd dla {action}: ")


class CloudFetcher:
    """Pobiera dane historyczne z chmury Tuya; bezpieczny wątkowo (zapytania po kolei)."""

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
        self._on_response = on_response  # podgląd surowych odpowiedzi (diagnostyka)
        self._api: Any = None
        self._lock = threading.Lock()

    # ---- połączenie ---------------------------------------------------------------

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
                    prefix="Logowanie do chmury nie powiodło się: ",
                ) from exc
            self._api = api  # zapamiętujemy dopiero po udanym logowaniu
            log.info("Zalogowano do chmury Tuya")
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
                if (
                    "USER_PASSWD_WRONG" in upper
                    or "USER_SESSION_INVALID" in upper
                    or exc.__class__.__name__ in {"InvalidAuthentication", "InvalidUserSession"}
                ):
                    # Następna próba utworzy nową sesję i ponownie odczyta hasło z keyring/env.
                    self._api = None
                raise classify_error(
                    str(exc) or exc.__class__.__name__,
                    prefix=f"Zapytanie {action} nie powiodło się: ",
                ) from exc
        if self._on_response is not None:
            self._on_response(action, data, result)
        _raise_for_payload(result, action)
        return result

    # ---- dane ---------------------------------------------------------------------

    def fetch_total(self) -> float:
        result = self._call(STAT_TOTAL, {})
        if "total" not in result:
            raise FetchError("Odpowiedź chmury nie zawiera pola total")
        return _kwh(result["total"], "total")

    def fetch_month_days(self, year: int, month: int) -> dict[date, float]:
        first = date(year, month, 1)
        last = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
        today = self._today()
        if first > today:
            return {}  # przyszłość: nie ma czego pytać
        end = min(last, today)
        result = self._call(
            STAT_DAYS,
            {"startDay": first.strftime("%Y%m%d"), "endDay": end.strftime("%Y%m%d")},
        )
        days, values = result.get("days"), result.get("values")
        if not isinstance(days, list) or not isinstance(values, list):
            raise FetchError("Odpowiedź chmury nie zawiera list days i values")
        if len(days) != len(values):
            raise FetchError(f"Listy days ({len(days)}) i values ({len(values)}) mają różną długość")
        out: dict[date, float] = {}
        for key, raw in zip(days, values):
            match = _DAY_KEY.match(str(key))
            if not match:
                raise FetchError(f"Nieprawidłowy dzień w odpowiedzi chmury: {key!r}")
            try:
                day = date(year, int(match.group(1)), int(match.group(2)))
            except ValueError:
                raise FetchError(f"Nieprawidłowy dzień w odpowiedzi chmury: {key!r}") from None
            if day.month == month:
                out[day] = _kwh(raw, f"dzień {key}")
        return out

    def fetch_year_months(self, year: int) -> dict[int, float]:
        result = self._call(
            STAT_MONTHS,
            {"startMonth": f"{year}01", "endMonth": f"{year}12", "auto": 1},
        )
        values = result.get("result")
        if not isinstance(values, dict):
            raise FetchError("Odpowiedź chmury nie zawiera pola result")
        first = _MONTH_KEY.match(str(result.get("min", "")))
        first_month = (int(first.group(1)), int(first.group(2))) if first else None
        out: dict[int, float] = {}
        for key, raw in values.items():
            match = _MONTH_KEY.match(str(key))
            if not match:
                raise FetchError(f"Nieprawidłowy miesiąc w odpowiedzi chmury: {key!r}")
            y, m = int(match.group(1)), int(match.group(2))
            if y != year or not 1 <= m <= 12:
                continue
            kwh = _kwh(raw, f"miesiąc {key}")
            # Chmura podaje "0" także dla miesięcy sprzed dodania urządzenia. Za miesiące z danymi
            # uznajemy te od `min` wzwyż (także zerowe) oraz każdy z dodatnią wartością.
            if (first_month is not None and (y, m) >= first_month) or kwh > 0:
                out[m] = kwh
        return out


def tuya_api_factory(
    username: str, password_getter: Callable[[], str], country_code: int
) -> Callable[[], Any]:
    """Fabryka `TuyaAPI`; moduł i hasło są pobierane dopiero przy próbie logowania."""

    def factory() -> Any:
        try:
            from .tuya.api import TuyaAPI
        except ImportError as exc:
            raise FetchError(
                "Brak modułu tuya: skopiuj go zgodnie z backend/energy_backend/tuya/README.md"
            ) from exc
        try:
            password = password_getter()
        except ConfigError as exc:
            raise FetchError(str(exc)) from exc
        return TuyaAPI(username, password, country_code=country_code)

    return factory


# ---- diagnostyka ------------------------------------------------------------------


def probe(
    fetcher_factory: Callable[[Callable[[str, Mapping[str, Any], Any], None]], CloudFetcher],
    *,
    today: date | None = None,
    out: Callable[[str], None] = print,
    sleep: Callable[[float], None] = lambda _seconds: None,
    pause: float = 2.0,
) -> int:
    """Jednorazowo pobiera sumę, bieżący miesiąc i rok oraz pokazuje surowe odpowiedzi."""
    today = today or date.today()

    def show_raw(action: str, params: Mapping[str, Any], result: Any) -> None:
        out(f"  zapytanie {action} {dict(params)}")
        out(f"  surowa odpowiedź: {result}")

    fetcher = fetcher_factory(show_raw)
    failures = 0
    steps = (
        ("suma całkowita", lambda: fetcher.fetch_total(), lambda v: f"{v:.2f} kWh"),
        (
            f"dni {today.year}-{today.month:02d}",
            lambda: fetcher.fetch_month_days(today.year, today.month),
            lambda v: f"{len(v)} dni z danymi, razem {sum(v.values()):.2f} kWh",
        ),
        (
            f"miesiące {today.year}",
            lambda: fetcher.fetch_year_months(today.year),
            lambda v: "miesiące z danymi: " + (", ".join(f"{m:02d}={k:.2f}" for m, k in sorted(v.items())) or "brak"),
        ),
    )
    for index, (label, run, describe) in enumerate(steps):
        out(f"[{index + 1}/{len(steps)}] {label}")
        try:
            out(f"  wynik: {describe(run())}")
        except FetchError as exc:
            failures += 1
            out(f"  BŁĄD: {exc}")
        if index + 1 < len(steps):
            sleep(pause)
    if failures == 0:
        out("Sprawdź, czy wartości zgadzają się z aplikacją LEDVANCE SMART+ i czy miesiące "
            "z danymi zaczynają się od pierwszego miesiąca działania gniazdka.")
    return 0 if failures == 0 else 1


def _cli(argv: list[str] | None = None) -> int:
    import argparse
    import sys
    import time

    from .config import get_password, load_config

    parser = argparse.ArgumentParser(
        prog="python -m energy_backend.cloud", description="Diagnostyka połączenia z chmurą Tuya."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    probe_cmd = sub.add_parser("probe", help="pobierz sumę, bieżący miesiąc i rok i pokaż surowe odpowiedzi")
    probe_cmd.add_argument("--config", help="ścieżka do config.toml")
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"Błąd: {exc}", file=sys.stderr)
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
