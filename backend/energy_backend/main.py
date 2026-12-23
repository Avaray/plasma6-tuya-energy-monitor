"""Backend entry point: python -m energy_backend.main [--config FILE]

Starts live readings from the socket, fetching history from the Tuya cloud (cache
in SQLite) and the HTTP server on localhost.
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .cloud import CloudFetcher, tuya_api_factory
from .config import (
    Config,
    ConfigError,
    default_cache_path,
    default_config_path,
    get_password,
    load_config,
    read_public_config,
    store_password,
    update_config_file,
)
from .discovery import KnownPlug, discover_plugs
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
    """SQLite cache + fetch queue + cloud client, according to the configuration."""
    store = Store(
        cache_path if cache_path is not None else default_cache_path(),
        policy=FreshnessPolicy(current_ttl_seconds=config.cloud.refresh_current_month_minutes * 60),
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


SERVICE_NAME = "energy-backend.service"


def _default_restart_hook() -> None:
    """Restarts the systemd service after a short delay (after sending the response).

    When systemd does not manage this process (manual run), it terminates it
    with SIGTERM — the user restarts the backend themselves.
    """

    def _do() -> None:
        time.sleep(0.5)
        ok = False
        try:
            ok = (
                subprocess.run(
                    ["systemctl", "--user", "restart", SERVICE_NAME],
                    capture_output=True,
                    timeout=30,
                    check=False,
                ).returncode
                == 0
            )
        except Exception:
            ok = False
        if not ok:
            os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=_do, name="backend-restart", daemon=True).start()


def build_app(
    config: Config,
    *,
    device_factory: Callable[[], Any] | None = None,
    history: HistoryProvider | None = None,
    cache_path: str | Path | None = None,
    api_factory: Callable[[], Any] | None = None,
    port: int | None = None,
    quiet: bool = False,
    config_path: str | Path | None = None,
    password_store: Callable[[str, str], None] | None = None,
    restart_hook: Callable[[], None] | None = None,
) -> App:
    """Assembles the backend from the configuration; optional parameters serve tests."""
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

    resolved_config_path = Path(config_path).expanduser() if config_path else default_config_path()
    store_pw = password_store or store_password

    def set_password(username: str | None, password: str) -> None:
        resolved = username or read_public_config(resolved_config_path)["username"] or config.cloud.username
        if not resolved:
            raise ConfigError("No login to store the password for (save username first)")
        store_pw(resolved, password)

    def discover_with_known_plug(timeout: float) -> list[dict[str, Any]]:
        # The configured plug is located actively (ARP + credential probe) as
        # well as passively: on networks where UDP broadcasts from the Wi-Fi
        # side never reach this host, the passive scan alone finds nothing.
        # The config is re-read per call, so a changed plug address/key or a
        # replaced config is picked up without a backend restart.
        try:
            cfg = load_config(resolved_config_path)
            known = KnownPlug(
                dev_id=cfg.device.dev_id,
                local_key=cfg.device.local_key,
                version=cfg.device.protocol_version,
                ip=cfg.device.ip,
            )
        except Exception:
            known = None
        return discover_plugs(timeout, known=known)

    api = Api(
        buffer,
        config.live.poll_interval_seconds,
        history,
        health,
        config_info=lambda: read_public_config(resolved_config_path),
        config_update=lambda values: update_config_file(
            resolved_config_path,
            ip=values.get("ip"),
            username=values.get("username"),
        ),
        password_set=set_password,
        restart=restart_hook or _default_restart_hook,
        discover=discover_with_known_plug,
    )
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
    parser.add_argument("--config", help="path to config.toml")
    parser.add_argument("-v", "--verbose", action="store_true", help="more logs")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )

    try:
        config = load_config(args.config)
        app = build_app(config, quiet=True, config_path=args.config)
    except (ConfigError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    def shutdown(*_: Any) -> None:
        # shutdown() must be called from a different thread than serve_forever()
        threading.Thread(target=app.server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    host, port = app.server.server_address[:2]
    log.info("Backend is listening on http://%s:%s", host, port)
    app.poller.start()
    _call_if_present(app.history, "start")
    try:
        app.server.serve_forever()
    finally:
        app.poller.stop(timeout=2.0)
        _call_if_present(app.history, "stop", 2.0)
        app.server.server_close()
        log.info("Backend stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
