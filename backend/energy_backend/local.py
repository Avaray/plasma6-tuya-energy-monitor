"""Odczyty na żywo z gniazdka przez sieć lokalną (PLAN.md, etap 2).

Zakres:
- `parse_dps`: surowe DP urządzenia -> próbka w W / V / A,
- `LocalPoller`: wątek odpytujący gniazdko co kilka sekund, zapisujący do
  bufora kołowego (livebuffer.py), z ponownym łączeniem i rosnącym odstępem
  po błędach,
- `probe`: jednorazowa diagnostyka, która pokazuje surowe odpowiedzi.

Znaczenie DP 18/19/20: docs/TUYA_API.md §1. Skale jednostek (`Scales`) to wartości
typowe dla gniazdek Tuya i NIE są jeszcze potwierdzone na Twoim urządzeniu;
sprawdź je poleceniem:

    python -m energy_backend.local probe

Wynik dopisz do docs/TUYA_API.md §1 i w razie potrzeby popraw `Scales`.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from .config import Config
from .livebuffer import LiveBuffer, Sample

log = logging.getLogger(__name__)

DP_CURRENT = "18"
DP_POWER = "19"
DP_VOLTAGE = "20"


@dataclass(frozen=True)
class Scales:
    """Dzielniki surowych wartości DP: wartość podstawowa = surowa / dzielnik."""

    current: float = 1000.0  # DP 18: mA -> A (do weryfikacji)
    power: float = 10.0      # DP 19: 0,1 W -> W (do weryfikacji)
    voltage: float = 10.0    # DP 20: 0,1 V -> V (do weryfikacji)


class ReadingError(Exception):
    """Odpowiedź gniazdka jest błędna albo niekompletna."""


def _raw(dps: Mapping[Any, Any], key: str, label: str) -> float:
    value = dps.get(key, dps.get(int(key)))
    if value is None:
        raise ReadingError(f"Brak DP {key} ({label}) w odpowiedzi")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ReadingError(f"DP {key} ({label}) ma nieliczbową wartość: {value!r}")
    if value < 0:
        raise ReadingError(f"DP {key} ({label}) ma ujemną wartość: {value!r}")
    return float(value)


def parse_dps(dps: Mapping[Any, Any], *, timestamp: float, scales: Scales = Scales()) -> Sample:
    """Zamienia surowe DP na próbkę (moc w W, napięcie w V, prąd w A)."""
    current = _raw(dps, DP_CURRENT, "prąd") / scales.current
    power = _raw(dps, DP_POWER, "moc") / scales.power
    voltage = _raw(dps, DP_VOLTAGE, "napięcie") / scales.voltage
    return Sample(
        time=round(timestamp, 3),
        power_w=round(power, 1),
        voltage_v=round(voltage, 1),
        current_a=round(current, 3),
    )


def extract_dps(reply: Any) -> Mapping[Any, Any]:
    """Wyciąga słownik DP z odpowiedzi TinyTuya albo zgłasza ReadingError."""
    if not isinstance(reply, dict):
        raise ReadingError(f"Nieoczekiwana odpowiedź urządzenia: {reply!r}")
    if "Error" in reply or "Err" in reply:
        raise ReadingError(
            f"Urządzenie zgłosiło błąd: {reply.get('Error', '?')} (kod {reply.get('Err', '?')})"
        )
    dps = reply.get("dps")
    if not isinstance(dps, dict):
        raise ReadingError("W odpowiedzi brakuje pola dps")
    return dps


def _close(device: Any) -> None:
    close = getattr(device, "close", None)
    if callable(close):
        try:
            close()
        except Exception:  # zamykanie zepsutego połączenia nie może przerwać pętli
            log.debug("Błąd przy zamykaniu połączenia", exc_info=True)


def tinytuya_device_factory(
    dev_id: str, ip: str, local_key: str, *, version: str = "3.3", timeout: float = 5.0
) -> Callable[[], Any]:
    """Fabryka urządzeń TinyTuya z trwałym połączeniem; import dopiero przy użyciu.

    Własne ponawianie połączeń TinyTuya (domyślnie 5 prób co 5 s) jest wyłączone:
    ponawia LocalPoller z rosnącym odstępem, a przy nieosiągalnym gniazdku
    pojedynczy odczyt blokowałby się inaczej na ok. 20 s.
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
    """Odpytuje gniazdko w osobnym wątku i zasila bufor kołowy."""

    def __init__(
        self,
        device_factory: Callable[[], Any],
        buffer: LiveBuffer,
        *,
        interval: float = 5.0,
        max_backoff: float = 60.0,
        scales: Scales = Scales(),
        clock: Callable[[], float] = time.time,
    ):
        if interval <= 0 or max_backoff < interval:
            raise ValueError("interval musi być > 0, a max_backoff >= interval")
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
        self._stop: threading.Event | None = None
        self._thread: threading.Thread | None = None

    def backoff_delay(self, failures: int) -> float:
        """Odstęp przed kolejną próbą po `failures` kolejnych błędach."""
        return min(self.max_backoff, self.interval * 2 ** max(failures, 0))

    def poll_once(self, device: Any) -> Sample:
        """Jeden odczyt: pyta urządzenie, scala częściowe DP, parsuje i dopisuje do bufora."""
        raw = extract_dps(device.status())
        # Gniazdka Tuya potrafią wysyłać tylko zmienione DP (np. 18 i 19 bez 20).
        merged = {**self._last_dps, **{str(k): v for k, v in raw.items()}}
        sample = parse_dps(merged, timestamp=self.clock(), scales=self.scales)
        self._last_dps = merged
        self.buffer.append(sample)
        return sample

    def status(self) -> dict[str, Any]:
        """Stan do /health: czy ostatni odczyt się udał, kiedy i jaki był ostatni błąd."""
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
            log.info("Gniazdko znowu odpowiada")

    def _mark_error(self, exc: Exception) -> None:
        message = str(exc) or exc.__class__.__name__
        with self._lock:
            first = self._online or self._last_error is None
            self._online, self._last_error = False, message
        if first:
            log.warning("Gniazdko niedostępne: %s", message)
        else:
            log.debug("Gniazdko nadal niedostępne: %s", message)

    def run(self, stop: Any) -> None:
        """Pętla odczytów; `stop` to threading.Event (lub atrapa z is_set/wait)."""
        device: Any = None
        failures = 0
        while not stop.is_set():
            try:
                if device is None:
                    device = self._factory()
                self._mark_ok(self.poll_once(device))
                failures, delay = 0, self.interval
            except Exception as exc:  # błędy sieci i protokołu: ponawiamy z backoffem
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
        self._thread = threading.Thread(
            target=self.run, args=(self._stop,), name="local-poller", daemon=True
        )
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
    """Buduje poller z konfiguracji; bez `device_factory` użyje TinyTuya."""
    if device_factory is None:
        ip, local_key = config.require_local()
        device_factory = tinytuya_device_factory(
            config.device.dev_id, ip, local_key, version=config.device.protocol_version
        )
    return LocalPoller(
        device_factory, buffer, interval=config.live.poll_interval_seconds, scales=scales
    )


# ---- diagnostyka ------------------------------------------------------------


def probe(
    device_factory: Callable[[], Any],
    *,
    count: int = 5,
    interval: float = 2.0,
    scales: Scales = Scales(),
    out: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Wypisuje surowe odpowiedzi i ich interpretację. Zwraca 0, gdy choć raz się udało."""
    successes = 0
    device = device_factory()
    try:
        for i in range(1, count + 1):
            reply = device.status()
            out(f"[{i}/{count}] surowa odpowiedź: {reply}")
            try:
                sample = parse_dps(extract_dps(reply), timestamp=time.time(), scales=scales)
            except ReadingError as exc:
                out(f"    nie da się zinterpretować: {exc}")
            else:
                successes += 1
                out(
                    f"    wg skal domyślnych: moc {sample.power_w} W, "
                    f"napięcie {sample.voltage_v} V, prąd {sample.current_a} A"
                )
            if i < count:
                sleep(interval)
    finally:
        _close(device)
    if successes:
        out("Sprawdź, czy napięcie wygląda jak ok. 230 V, a moc jak zużycie podłączonego "
            "urządzenia. Jeśli nie, popraw `Scales` w local.py.")
    return 0 if successes else 1


def _cli(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    from .config import ConfigError, load_config

    parser = argparse.ArgumentParser(
        prog="python -m energy_backend.local", description="Diagnostyka odczytów lokalnych."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    probe_cmd = sub.add_parser("probe", help="pokaż surowe odpowiedzi gniazdka")
    probe_cmd.add_argument("--config", help="ścieżka do config.toml")
    probe_cmd.add_argument("--count", type=int, default=5)
    probe_cmd.add_argument("--interval", type=float, default=2.0)
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
        ip, local_key = config.require_local()
        factory = tinytuya_device_factory(
            config.device.dev_id, ip, local_key, version=config.device.protocol_version
        )
        return probe(factory, count=args.count, interval=args.interval)
    except ConfigError as exc:
        print(f"Błąd: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"Błąd połączenia z gniazdkiem: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(_cli())
