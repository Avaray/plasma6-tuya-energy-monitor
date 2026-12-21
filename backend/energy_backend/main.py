"""Punkt wejścia backendu: python -m energy_backend.main [--config PLIK]

Uruchamia odczyty na żywo z gniazdka, pobieranie historii z chmury Tuya (cache
w SQLite) i serwer HTTP na localhost.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from dataclasses import dataclass
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from .cloud import CloudFetcher, tuya_api_factory
from .config import Config, ConfigError, default_cache_path, get_password, load_config
from .history import HistoryService
from .livebuffer import LiveBuffer
from .local import LocalPoller, poller_from_config
from .server import Api, HistoryProvider, make_server
from .store import FreshnessPolicy, Store

log = logging.getLogger("energy_backend")


@dataclass
class App:
    server: ThreadingHTTPServer
    poller: LocalPoller
    buffer: LiveBuffer
    history: HistoryProvider


def build_history(
    config: Config,
    *,
    cache_path: str | Path | None = None,
    api_factory: Callable[[], Any] | None = None,
) -> HistoryService:
    """Cache SQLite + kolejka pobierania + klient chmury, według konfiguracji."""
    store = Store(
        cache_path if cache_path is not None else default_cache_path(),
        policy=FreshnessPolicy(
            current_ttl_seconds=config.cloud.refresh_current_month_minutes * 60
        ),
    )
    factory = api_factory or tuya_api_factory(
        config.cloud.username,
        lambda: get_password(config.cloud.username),
        config.cloud.country_code,
    )
    return HistoryService(
        store,
        CloudFetcher(factory, config.device.dev_id),
        request_pause=config.cloud.request_pause_seconds,
        rate_limit_backoff=config.cloud.rate_limit_backoff_seconds,
    )


def build_app(
    config: Config,
    *,
    device_factory: Callable[[], Any] | None = None,
    history: HistoryProvider | None = None,
    cache_path: str | Path | None = None,
    api_factory: Callable[[], Any] | None = None,
    port: int | None = None,
    quiet: bool = False,
) -> App:
    """Składa backend z konfiguracji; parametry opcjonalne służą testom."""
    buffer = LiveBuffer.for_window(config.live.buffer_minutes, config.live.poll_interval_seconds)
    poller = poller_from_config(config, buffer, device_factory=device_factory)
    if history is None:
        history = build_history(config, cache_path=cache_path, api_factory=api_factory)

    def health() -> dict[str, Any]:
        device = poller.status()
        status = getattr(history, "status", None)
        cloud = status() if callable(status) else {}
        return {
            "status": "ok",
            "device_online": device["device_online"],
            "last_live_at": device["last_live_at"],
            "last_cloud_sync_at": cloud.get("last_cloud_sync_at"),
            "last_error": device["last_error"] or cloud.get("last_error"),
        }

    api = Api(buffer, config.live.poll_interval_seconds, history, health)
    server = make_server(
        api.handle,
        config.server.host,
        config.server.port if port is None else port,
        quiet=quiet,
    )
    return App(server=server, poller=poller, buffer=buffer, history=history)


def _call_if_present(obj: Any, name: str, *args: Any) -> None:
    method = getattr(obj, name, None)
    if callable(method):
        method(*args)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m energy_backend.main", description=__doc__)
    parser.add_argument("--config", help="ścieżka do config.toml")
    parser.add_argument("-v", "--verbose", action="store_true", help="więcej logów")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )

    try:
        config = load_config(args.config)
        app = build_app(config, quiet=True)
    except (ConfigError, OSError) as exc:
        print(f"Błąd: {exc}", file=sys.stderr)
        return 1

    def shutdown(*_: Any) -> None:
        # shutdown() musi być wywołane z innego wątku niż serve_forever()
        threading.Thread(target=app.server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    host, port = app.server.server_address[:2]
    log.info("Backend nasłuchuje na http://%s:%s", host, port)
    app.poller.start()
    _call_if_present(app.history, "start")
    try:
        app.server.serve_forever()
    finally:
        app.poller.stop(timeout=2.0)
        _call_if_present(app.history, "stop", 2.0)
        app.server.server_close()
        log.info("Backend zatrzymany")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
