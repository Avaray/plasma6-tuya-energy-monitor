"""Backend HTTP server, localhost only (docs/PROJECT.md).

Endpoints and response format: docs/PROJECT.md, HTTP API section. Additionally (POST, localhost only):
/config (socket address and login), /password (password for the keyring) and /restart —
all delegated to callables injected by main.py; without them they
return 503. This module contains only routing and the HTTP layer;
where the data comes from is injected from outside:
- /live reads from LiveBuffer,
- /history/* delegates to `HistoryProvider`,
- /health uses a function supplied by the caller.

The mock (tools/mock_backend.py) uses the same HTTP layer.

Security: listening only on a local address and checking the
Host header (protection against DNS rebinding: a website from the internet
cannot read data through the browser).
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import socket
import sys
from collections.abc import Callable, Mapping
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Protocol
from urllib.parse import parse_qs, urlparse

from .config import ConfigError
from .livebuffer import LiveBuffer

log = logging.getLogger(__name__)

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_REQUIRED = object()

Query = Mapping[str, list[str]]


class ApiError(Exception):
    """Request error: HTTP status and message returned as {"error": ...}."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def int_param(query: Query, name: str, *, default: Any = _REQUIRED, lo: int, hi: int) -> int:
    values = query.get(name)
    if not values:
        if default is _REQUIRED:
            raise ApiError(400, f"Missing parameter {name}")
        return default
    try:
        value = int(values[0])
    except ValueError:
        raise ApiError(400, f"Parameter {name} must be an integer") from None
    if not lo <= value <= hi:
        raise ApiError(400, f"Parameter {name} out of range {lo}-{hi}")
    return value


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def date_param(query: Query, name: str) -> date:
    """Required `YYYY-MM-DD` query parameter (strictly formatted)."""
    values = query.get(name)
    if not values:
        raise ApiError(400, f"Missing parameter {name}")
    text = values[0]
    if not _DATE_RE.match(text):
        raise ApiError(400, f"Parameter {name} must be a date YYYY-MM-DD")
    try:
        value = date.fromisoformat(text)
    except ValueError:
        raise ApiError(400, f"Parameter {name} must be a date YYYY-MM-DD") from None
    if not 2000 <= value.year <= 2100:
        raise ApiError(400, f"Parameter {name} out of range 2000-2100")
    return value


class HistoryProvider(Protocol):
    """Source of historical data; each method returns a ready response (docs/PROJECT.md, HTTP API section)."""

    def month(self, year: int, month: int) -> dict[str, Any]: ...

    def day(self, day: date) -> dict[str, Any]: ...

    def year(self, year: int) -> dict[str, Any]: ...

    def total(self) -> dict[str, Any]: ...

    def data_range(self) -> dict[str, Any]: ...


class Api:
    """Routing requests to responses; independent of HTTP, so easy to test."""

    def __init__(
        self,
        buffer: LiveBuffer,
        interval_seconds: float,
        history: HistoryProvider,
        health: Callable[[], dict[str, Any]],
        *,
        config_info: Callable[[], Mapping[str, Any]] | None = None,
        config_update: Callable[[dict[str, str]], Mapping[str, Any]] | None = None,
        password_set: Callable[[str | None, str], None] | None = None,
        restart: Callable[[], None] | None = None,
        discover: Callable[[float], list[Mapping[str, Any]]] | None = None,
        power_stats: Callable[[date], dict[str, Any] | None] | None = None,
        power_peak: Callable[[], dict[str, Any] | None] | None = None,
        reset_power_peak: Callable[[], None] | None = None,
    ):
        self.buffer = buffer
        self.interval_seconds = interval_seconds
        self.history = history
        self.health = health
        self.config_info = config_info
        self.config_update = config_update
        self.password_set = password_set
        self.restart = restart
        self.discover = discover
        self.power_stats = power_stats
        self.power_peak = power_peak
        self.reset_power_peak = reset_power_peak

    def handle(self, path: str, query: Query, *, method: str = "GET", body: Any = None) -> dict[str, Any]:
        if method == "POST":
            return self._handle_post(path, body)
        if path == "/config":
            if self.config_info is None:
                raise ApiError(503, "Endpoint /config is not available in this backend")
            info = self.config_info()
            return {"ip": info.get("ip"), "username": info.get("username"), "dev_id": info.get("dev_id")}
        if path == "/health":
            return self.health()
        if path == "/power-stats":
            values = query.get("date")
            day = date_param(query, "date") if values else date.today()
            stats = self.power_stats(day) if self.power_stats is not None else None
            if stats is None:
                return {"date": day.isoformat(), "samples": 0, "avg_w": None, "max_w": None, "max_at": None}
            return stats
        if path == "/live":
            n = int_param(query, "n", default=24, lo=1, hi=100000)
            peak = self.power_peak() if self.power_peak is not None else None
            return {
                "interval_seconds": self.interval_seconds,
                "samples": [s.to_dict() for s in self.buffer.last(n)],
                "peak_w": peak["max_w"] if peak else None,
                "peak_at": peak["max_at"] if peak else None,
            }
        if path == "/history/month":
            year = int_param(query, "year", lo=2000, hi=2100)
            month = int_param(query, "month", lo=1, hi=12)
            return self.history.month(year, month)
        if path == "/history/day":
            return self.history.day(date_param(query, "date"))
        if path == "/history/year":
            return self.history.year(int_param(query, "year", lo=2000, hi=2100))
        if path == "/history/total":
            return self.history.total()
        if path == "/history/range":
            return self.history.data_range()
        raise ApiError(404, f"Unknown endpoint: {path}")

    # ---- POST: settings from the widget ----------------------------------------

    def _handle_post(self, path: str, body: Any) -> dict[str, Any]:
        if path == "/config":
            return self._post_config(body)
        if path == "/password":
            return self._post_password(body)
        if path == "/power-peak/reset":
            if self.reset_power_peak is None:
                raise ApiError(503, "Endpoint /power-peak/reset is not available in this backend")
            self.reset_power_peak()
            peak = self.power_peak() if self.power_peak is not None else None
            return {"peak_w": peak["max_w"] if peak else None, "peak_at": peak["max_at"] if peak else None}
        if path == "/restart":
            if self.restart is None:
                raise ApiError(503, "Endpoint /restart is not available in this backend")
            self.restart()
            return {"status": "restarting"}
        if path == "/discover":
            return self._post_discover(body)
        raise ApiError(404, f"Unknown endpoint: {path}")

    @staticmethod
    def _body_object(body: Any, allowed: set[str]) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise ApiError(400, "Request body must be a JSON object")
        unknown = set(body) - allowed
        if unknown:
            raise ApiError(400, "Unknown fields: " + ", ".join(sorted(unknown)))
        return body

    @staticmethod
    def _clean_ip(value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ApiError(400, "Parameter ip must be a non-empty IPv4 address")
        text = value.strip()
        try:
            return str(ipaddress.IPv4Address(text))
        except ValueError:
            raise ApiError(400, "Parameter ip must be a valid IPv4 address") from None

    @staticmethod
    def _clean_username(value: Any) -> str:
        if not isinstance(value, str):
            raise ApiError(400, "Parameter username must be text (an e-mail address)")
        text = value.strip()
        if not 3 <= len(text) <= 254 or "@" not in text or text.startswith("@") or text.endswith("@") or any(ch.isspace() or ord(ch) < 32 for ch in text):
            raise ApiError(400, "Parameter username must be a valid e-mail address")
        return text

    @staticmethod
    def _clean_token(name: str, value: Any) -> str:
        if not isinstance(value, str):
            raise ApiError(400, f"Parameter {name} must be text")
        text = value.strip()
        if not text or len(text) > 200 or any(ch.isspace() or ord(ch) < 32 for ch in text):
            raise ApiError(400, f"Parameter {name} must be a non-empty token without spaces")
        return text

    def _post_config(self, body: Any) -> dict[str, Any]:
        if self.config_update is None:
            raise ApiError(503, "Endpoint /config is not available in this backend")
        data = self._body_object(body, {"ip", "username", "dev_id", "local_key"})
        if not data:
            raise ApiError(400, "No fields to save (expected at least one of: ip, username, dev_id, local_key)")
        values: dict[str, str] = {}
        if "ip" in data:
            values["ip"] = self._clean_ip(data["ip"])
        if "username" in data:
            values["username"] = self._clean_username(data["username"])
        if "dev_id" in data:
            values["dev_id"] = self._clean_token("dev_id", data["dev_id"])
        if "local_key" in data:
            values["local_key"] = self._clean_token("local_key", data["local_key"])
        try:
            applied = self.config_update(values)
        except ConfigError as exc:
            raise ApiError(400, str(exc)) from exc
        result: dict[str, Any] = {"status": "ok", "restart_required": True}
        # local_key is a secret: it is saved but never echoed back.
        for key in ("ip", "username", "dev_id"):
            if key in applied:
                result[key] = applied[key]
        return result

    # Default scan window used when the widget does not ask for one (seconds).
    DISCOVER_DEFAULT_TIMEOUT = 8.0

    def _post_discover(self, body: Any) -> dict[str, Any]:
        """LAN scan for Tuya plugs. Only public fields are returned: the local
        key (when the scanner happens to know it) never leaves the backend."""
        if self.discover is None:
            raise ApiError(503, "Endpoint /discover is not available in this backend")
        if body is None:
            body = {}
        data = self._body_object(body, {"timeout_seconds"})
        timeout = data.get("timeout_seconds", self.DISCOVER_DEFAULT_TIMEOUT)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 1 <= timeout <= 30:
            raise ApiError(400, "Parameter timeout_seconds must be a number in the range 1-30")
        try:
            found = self.discover(float(timeout))
        except Exception as exc:
            raise ApiError(503, f"Network scan failed: {exc}") from exc
        devices = []
        for item in found or []:
            devices.append(
                {
                    "ip": str(item.get("ip") or ""),
                    "dev_id": str(item.get("dev_id") or ""),
                    "version": (str(item["version"]) if item.get("version") is not None else None),
                    "name": str(item.get("name") or ""),
                }
            )
        return {"devices": devices}

    def _post_password(self, body: Any) -> dict[str, Any]:
        if self.password_set is None:
            raise ApiError(503, "Endpoint /password is not available in this backend")
        data = self._body_object(body, {"username", "password"})
        password = data.get("password")
        if not isinstance(password, str) or not password or len(password) > 1024:
            raise ApiError(400, "Parameter password must be non-empty text")
        username = self._clean_username(data["username"]) if "username" in data else None
        try:
            self.password_set(username, password)
        except ConfigError as exc:
            raise ApiError(400, str(exc)) from exc
        return {"status": "ok"}


# ---- HTTP -----------------------------------------------------------------


def host_allowed(header: str) -> bool:
    """Whether the Host header points to a local address (with or without a port)."""
    host = header.strip().lower()
    if host.startswith("["):  # IPv6 in brackets, e.g. [::1]:8787
        name = host[1 : host.find("]")] if "]" in host else ""
    elif host.count(":") == 1:
        name = host.rsplit(":", 1)[0]
    else:
        name = host
    return name in LOCAL_HOSTS


class _Handler(BaseHTTPRequestHandler):
    server_version = "EnergyBackend/0.1"

    def do_GET(self) -> None:  # name required by http.server
        self._dispatch("GET")

    def do_POST(self) -> None:  # name required by http.server
        self._dispatch("POST")

    def _dispatch(self, method: str) -> None:
        if not host_allowed(self.headers.get("Host", "")):
            self._send(403, {"error": "Host header not allowed"})
            return
        url = urlparse(self.path)
        body: Any = None
        if method == "POST":
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length < 0:
                self._send(400, {"error": "Invalid Content-Length header"})
                return
            if length > 16384:
                self._send(413, {"error": "Request body is too large"})
                return
            raw = self.rfile.read(length) if length else b""
            if raw:
                try:
                    body = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self._send(400, {"error": "Invalid JSON in request body"})
                    return
        try:
            status = 200
            payload = self.server.handle(
                url.path,
                parse_qs(url.query),  # type: ignore[attr-defined]
                method=method,
                body=body,
            )
        except ApiError as exc:
            status, payload = exc.status, {"error": exc.message}
        except Exception:
            log.exception("Unexpected error while handling %s", self.path)
            status, payload = 500, {"error": "Internal backend error"}
        self._send(status, payload)

    def _send(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:  # signature required by http.server
        if not getattr(self.server, "quiet", False):
            sys.stderr.write(f"{self.log_date_time_string()} {format % args}\n")


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], handler: type[BaseHTTPRequestHandler]):
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(address, handler)


def make_server(
    handle: Callable[..., dict[str, Any]],
    host: str = "127.0.0.1",
    port: int = 8787,
    *,
    quiet: bool = False,
) -> ThreadingHTTPServer:
    """HTTP server calling `handle(path, query)`; port 0 picks a free port."""
    if host not in LOCAL_HOSTS:
        raise ValueError(f"Server may listen only on a local address, not on {host!r}")
    server = _Server((host, port), _Handler)
    server.handle = handle  # type: ignore[attr-defined]
    server.quiet = quiet  # type: ignore[attr-defined]
    return server
