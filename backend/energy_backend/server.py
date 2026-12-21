"""Serwer HTTP backendu, tylko na localhost (PLAN.md, etap 3).

Endpointy i format odpowiedzi: PLAN.md §3. Ten moduł zawiera samo
trasowanie i warstwę HTTP; skąd biorą się dane, wstrzykujemy z zewnątrz:
- /live czyta z LiveBuffer,
- /history/* deleguje do `HistoryProvider`,
- /health korzysta z funkcji dostarczonej przez wywołującego.

Tę samą warstwę HTTP wykorzystuje atrapa (tools/mock_backend.py).

Zabezpieczenia: nasłuch wyłącznie na adresie lokalnym oraz sprawdzanie
nagłówka Host (ochrona przed DNS rebinding: strona z internetu nie
odczyta danych przez przeglądarkę).
"""

from __future__ import annotations

import json
import logging
import socket
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Mapping, Protocol
from urllib.parse import parse_qs, urlparse

from .livebuffer import LiveBuffer

log = logging.getLogger(__name__)

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_REQUIRED = object()

Query = Mapping[str, list[str]]


class ApiError(Exception):
    """Błąd zapytania: status HTTP i komunikat zwracany jako {"error": ...}."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def int_param(query: Query, name: str, *, default: Any = _REQUIRED, lo: int, hi: int) -> int:
    values = query.get(name)
    if not values:
        if default is _REQUIRED:
            raise ApiError(400, f"Brak parametru {name}")
        return default
    try:
        value = int(values[0])
    except ValueError:
        raise ApiError(400, f"Parametr {name} musi być liczbą całkowitą") from None
    if not lo <= value <= hi:
        raise ApiError(400, f"Parametr {name} poza zakresem {lo}-{hi}")
    return value


class HistoryProvider(Protocol):
    """Źródło danych historycznych; każda metoda zwraca gotową odpowiedź (PLAN.md §3)."""

    def month(self, year: int, month: int) -> dict[str, Any]: ...

    def year(self, year: int) -> dict[str, Any]: ...

    def total(self) -> dict[str, Any]: ...

    def data_range(self) -> dict[str, Any]: ...


class UnavailableHistory:
    """Zaślepka do czasu, aż powstanie prawdziwe źródło historii: zwraca status "error"."""

    def __init__(self, message: str = "Historia jest niedostępna (moduł chmury nie jest jeszcze podłączony)"):
        self.message = message

    def month(self, year: int, month: int) -> dict[str, Any]:
        return {"year": year, "month": month, "status": "error", "fetched_at": None,
                "days": [], "total_kwh": None, "error": self.message}

    def year(self, year: int) -> dict[str, Any]:
        return {"year": year, "status": "error", "fetched_at": None,
                "months": [], "total_kwh": None, "error": self.message}

    def total(self) -> dict[str, Any]:
        return {"status": "error", "fetched_at": None, "total_kwh": None, "error": self.message}

    def data_range(self) -> dict[str, Any]:
        return {"status": "error", "fetched_at": None, "first_month": None, "error": self.message}


class Api:
    """Trasowanie zapytań do odpowiedzi; niezależne od HTTP, więc łatwe do testów."""

    def __init__(
        self,
        buffer: LiveBuffer,
        interval_seconds: float,
        history: HistoryProvider,
        health: Callable[[], dict[str, Any]],
    ):
        self.buffer = buffer
        self.interval_seconds = interval_seconds
        self.history = history
        self.health = health

    def handle(self, path: str, query: Query) -> dict[str, Any]:
        if path == "/health":
            return self.health()
        if path == "/live":
            n = int_param(query, "n", default=24, lo=1, hi=100000)
            return {
                "interval_seconds": self.interval_seconds,
                "samples": [s.to_dict() for s in self.buffer.last(n)],
            }
        if path == "/history/month":
            year = int_param(query, "year", lo=2000, hi=2100)
            month = int_param(query, "month", lo=1, hi=12)
            return self.history.month(year, month)
        if path == "/history/year":
            return self.history.year(int_param(query, "year", lo=2000, hi=2100))
        if path == "/history/total":
            return self.history.total()
        if path == "/history/range":
            return self.history.data_range()
        raise ApiError(404, f"Nieznany endpoint: {path}")


# ---- HTTP -----------------------------------------------------------------


def host_allowed(header: str) -> bool:
    """Czy nagłówek Host wskazuje adres lokalny (z portem lub bez)."""
    host = header.strip().lower()
    if host.startswith("["):  # IPv6 w nawiasach, np. [::1]:8787
        name = host[1 : host.find("]")] if "]" in host else ""
    elif host.count(":") == 1:
        name = host.rsplit(":", 1)[0]
    else:
        name = host
    return name in LOCAL_HOSTS


class _Handler(BaseHTTPRequestHandler):
    server_version = "EnergyBackend/0.1"

    def do_GET(self) -> None:  # noqa: N802 (nazwa wymagana przez http.server)
        if not host_allowed(self.headers.get("Host", "")):
            self._send(403, {"error": "Niedozwolony nagłówek Host"})
            return
        url = urlparse(self.path)
        try:
            status, payload = 200, self.server.handle(url.path, parse_qs(url.query))  # type: ignore[attr-defined]
        except ApiError as exc:
            status, payload = exc.status, {"error": exc.message}
        except Exception:
            log.exception("Nieoczekiwany błąd przy obsłudze %s", self.path)
            status, payload = 500, {"error": "Błąd wewnętrzny backendu"}
        self._send(status, payload)

    def _send(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        if not getattr(self.server, "quiet", False):
            sys.stderr.write("%s %s\n" % (self.log_date_time_string(), format % args))


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], handler: type[BaseHTTPRequestHandler]):
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(address, handler)


def make_server(
    handle: Callable[[str, Query], dict[str, Any]],
    host: str = "127.0.0.1",
    port: int = 8787,
    *,
    quiet: bool = False,
) -> ThreadingHTTPServer:
    """Serwer HTTP wywołujący `handle(path, query)`; port 0 wybiera wolny port."""
    if host not in LOCAL_HOSTS:
        raise ValueError(f"Serwer może nasłuchiwać tylko na adresie lokalnym, nie na {host!r}")
    server = _Server((host, port), _Handler)
    server.handle = handle  # type: ignore[attr-defined]
    server.quiet = quiet  # type: ignore[attr-defined]
    return server
