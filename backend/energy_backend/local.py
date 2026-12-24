"""Live readings from the socket over the local network (docs/PROJECT.md).

Scope:
- `parse_dps`: raw device DPs -> a sample in W / V / A,
- `LocalPoller`: a thread polling the socket every few seconds, writing to
  the circular buffer (livebuffer.py), with reconnection and growing backoff
  after errors,
- `probe`: one-off diagnostics that shows raw replies.

Meaning of DP 18/19/20: docs/TUYA_API.md §1. The unit scales (`Scales`) were
confirmed on the target socket with
`python -m energy_backend.local probe` (2026-12-21; result in docs/TUYA_API.md §1);
the socket can send a partial reply without DP 20, which `LocalPoller` handles
by merging the last known DPs.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from .config import Config
from .livebuffer import LiveBuffer, Sample

log = logging.getLogger(__name__)

DP_CURRENT = "18"
DP_POWER = "19"
DP_VOLTAGE = "20"


@dataclass(frozen=True)
class Scales:
    """Divisors of raw DP values: base value = raw / divisor."""

    current: float = 1000.0  # DP 18: mA -> A (confirmed by probe-local)
    power: float = 10.0  # DP 19: 0.1 W -> W (confirmed by probe-local)
    voltage: float = 10.0  # DP 20: 0.1 V -> V (confirmed by probe-local)


class ReadingError(Exception):
    """The socket reply is erroneous or incomplete."""


def _raw(dps: Mapping[Any, Any], key: str, label: str) -> float:
    value = dps.get(key, dps.get(int(key)))
    if value is None:
        raise ReadingError(f"Missing DP {key} ({label}) in reply")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ReadingError(f"DP {key} ({label}) has a non-numeric value: {value!r}")
    if value < 0:
        raise ReadingError(f"DP {key} ({label}) has a negative value: {value!r}")
    return float(value)


def parse_dps(dps: Mapping[Any, Any], *, timestamp: float, scales: Scales = Scales()) -> Sample:
    """Converts raw DPs into a sample (power in W, voltage in V, current in A)."""
    current = _raw(dps, DP_CURRENT, "current") / scales.current
    power = _raw(dps, DP_POWER, "power") / scales.power
    voltage = _raw(dps, DP_VOLTAGE, "voltage") / scales.voltage
    return Sample(
        time=round(timestamp, 3),
        power_w=round(power, 1),
        voltage_v=round(voltage, 1),
        current_a=round(current, 3),
    )


def extract_dps(reply: Any) -> Mapping[Any, Any]:
    """Extracts the DP dict from a TinyTuya reply or raises ReadingError."""
    if not isinstance(reply, dict):
        raise ReadingError(f"Unexpected device reply: {reply!r}")
    if "Error" in reply or "Err" in reply:
        raise ReadingError(f"Device reported an error: {reply.get('Error', '?')} (code {reply.get('Err', '?')})")
    dps = reply.get("dps")
    if not isinstance(dps, dict):
        raise ReadingError("Reply is missing the dps field")
    return dps


def _close(device: Any) -> None:
    close = getattr(device, "close", None)
    if callable(close):
        try:
            close()
        except Exception:  # closing a broken connection must not break the loop
            log.debug("Error while closing the connection", exc_info=True)


def tinytuya_device_factory(dev_id: str, ip: str, local_key: str, *, version: str = "3.3", timeout: float = 5.0) -> Callable[[], Any]:
    """TinyTuya device factory with a persistent connection; import only on use.

    TinyTuya's own connection retries (5 attempts every 5 s by default) are disabled:
    LocalPoller retries with growing backoff, and with an unreachable socket
    a single reading would otherwise block for about 20 s.
    """

    def factory() -> Any:
        import tinytuya

        device = tinytuya.Device(
            dev_id,
            ip,
            local_key,
            version=float(version),
            connection_timeout=timeout,
            connection_retry_limit=1,
            connection_retry_delay=0,
        )
        device.set_socketPersistent(True)
        device.set_socketTimeout(timeout)
        return device

    return factory


class LocalPoller:
    """Polls the socket in a separate thread and feeds the circular buffer."""

    def __init__(
        self,
        device_factory: Callable[[], Any],
        buffer: LiveBuffer,
        *,
        interval: float = 5.0,
        max_backoff: float = 60.0,
        scales: Scales = Scales(),
        clock: Callable[[], float] = time.time,
        on_sample: Callable[[Sample], None] | None = None,
    ):
        if interval <= 0 or max_backoff < interval:
            raise ValueError("interval must be > 0 and max_backoff >= interval")
        self._factory = device_factory
        self.buffer = buffer
        self.interval = interval
        self.max_backoff = max_backoff
        self.scales = scales
        self.clock = clock
        self._lock = threading.Lock()
        self._online = False
        self._last_live_at: float | None = None
        self._last_error: str | None = None
        self._last_dps: dict[str, Any] = {}
        self.on_sample = on_sample
        self._stop: threading.Event | None = None
        self._thread: threading.Thread | None = None

    def backoff_delay(self, failures: int) -> float:
        """Delay before the next attempt after `failures` consecutive errors."""
        return min(self.max_backoff, self.interval * 2 ** max(failures, 0))

    def poll_once(self, device: Any) -> Sample:
        """One reading: queries the device, merges partial DPs, parses and appends to the buffer."""
        raw = extract_dps(device.status())
        # Tuya sockets can send only changed DPs (e.g. 18 and 19 without 20).
        merged = {**self._last_dps, **{str(k): v for k, v in raw.items()}}
        sample = parse_dps(merged, timestamp=self.clock(), scales=self.scales)
        self._last_dps = merged
        self.buffer.append(sample)
        if self.on_sample is not None:
            try:
                self.on_sample(sample)
            except Exception:
                log.warning("on_sample callback failed", exc_info=True)
        return sample

    def status(self) -> dict[str, Any]:
        """Status for /health: whether the last reading succeeded, when, and the last error."""
        with self._lock:
            return {
                "device_online": self._online,
                "last_live_at": self._last_live_at,
                "last_error": self._last_error,
            }

    def _mark_ok(self, sample: Sample) -> None:
        with self._lock:
            recovered = not self._online and self._last_error is not None
            self._online, self._last_live_at, self._last_error = True, sample.time, None
        if recovered:
            log.info("Socket is responding again")

    def _mark_error(self, exc: Exception) -> None:
        message = str(exc) or exc.__class__.__name__
        with self._lock:
            first = self._online or self._last_error is None
            self._online, self._last_error = False, message
        if first:
            log.warning("Socket unavailable: %s", message)
        else:
            log.debug("Socket still unavailable: %s", message)

    def run(self, stop: Any) -> None:
        """Reading loop; `stop` is a threading.Event (or a stub with is_set/wait)."""
        device: Any = None
        failures = 0
        while not stop.is_set():
            try:
                if device is None:
                    device = self._factory()
                self._mark_ok(self.poll_once(device))
                failures, delay = 0, self.interval
            except Exception as exc:  # network and protocol errors: retry with backoff
                failures += 1
                self._mark_error(exc)
                if device is not None:
                    _close(device)
                device = None
                self._last_dps.clear()
                delay = self.backoff_delay(failures)
            stop.wait(delay)
        if device is not None:
            _close(device)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self.run, args=(self._stop,), name="local-poller", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        if self._stop is not None:
            self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None


def poller_from_config(
    config: Config,
    buffer: LiveBuffer,
    *,
    device_factory: Callable[[], Any] | None = None,
    scales: Scales = Scales(),
) -> LocalPoller:
    """Builds a poller from the configuration; without `device_factory` it uses TinyTuya."""
    if device_factory is None:
        ip, local_key = config.require_local()
        device_factory = tinytuya_device_factory(config.device.dev_id, ip, local_key, version=config.device.protocol_version)
    return LocalPoller(device_factory, buffer, interval=config.live.poll_interval_seconds, scales=scales)


# ---- diagnostics ------------------------------------------------------------


def probe(
    device_factory: Callable[[], Any],
    *,
    count: int = 5,
    interval: float = 2.0,
    scales: Scales = Scales(),
    out: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Prints raw replies and their interpretation. Returns 0 when at least one succeeded."""
    successes = 0
    device = device_factory()
    try:
        for i in range(1, count + 1):
            reply = device.status()
            out(f"[{i}/{count}] raw reply: {reply}")
            try:
                sample = parse_dps(extract_dps(reply), timestamp=time.time(), scales=scales)
            except ReadingError as exc:
                out(f"    cannot interpret: {exc}")
            else:
                successes += 1
                out(f"    using the default scales: power {sample.power_w} W, voltage {sample.voltage_v} V, current {sample.current_a} A")
            if i < count:
                sleep(interval)
    finally:
        _close(device)
    if successes:
        out("Check that the voltage looks like approx. 230 V and the power like the consumption of the connected device. If not, fix `Scales` in local.py.")
    return 0 if successes else 1


def _cli(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    from .config import ConfigError, load_config

    parser = argparse.ArgumentParser(prog="python -m energy_backend.local", description="Local reading diagnostics.")
    sub = parser.add_subparsers(dest="command", required=True)
    probe_cmd = sub.add_parser("probe", help="show raw replies from the socket")
    probe_cmd.add_argument("--config", help="path to config.toml")
    probe_cmd.add_argument("--count", type=int, default=5)
    probe_cmd.add_argument("--interval", type=float, default=2.0)
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
        ip, local_key = config.require_local()
        factory = tinytuya_device_factory(config.device.dev_id, ip, local_key, version=config.device.protocol_version)
        return probe(factory, count=args.count, interval=args.interval)
    except ConfigError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"Error connecting to the socket: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(_cli())
