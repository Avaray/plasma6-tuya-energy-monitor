"""Automatic discovery of Tuya plugs on the LAN (docs/PROJECT.md).

Three mechanisms, merged into one result:

1. **Passive scan** — listens for the devices' UDP broadcasts (ports
   6666/6667/7000) through TinyTuya's scanner. This finds *unknown* plugs,
   but many routers block broadcasts between the wired and wireless sides,
   so it can hear nothing even when a plug is happily connected.
2. **Active location of the configured plug** — when the caller knows a
   plug's `dev_id` + `local_key` (from `config.toml`), candidates are taken
   from the ARP neighbour table (`ip neigh`) and each candidate is probed
   with a real TinyTuya connection using those credentials. This works over
   plain unicast TCP, so it finds the plug even when broadcasts never
   arrive — the common case for the widget's "Find in network" button.
3. **Port candidates (CLI/installer fallback)** — when nothing was identified
   by 1–2, ARP neighbours are probed for an open Tuya local-API TCP port
   (6667) and offered by IP address only (`dev_id` empty): enough to
   preselect the address in the installer, whose remaining prompts collect
   the credentials manually.

The `local_key` is *not* part of a broadcast (a 3.3 broadcast is encrypted) —
the passive scan returns it only when TinyTuya already knows it from its
local `devices.json`; otherwise it still has to be entered manually (from
the LEDVANCE app, docs/TUYA_API.md §10).

The scanner, neighbour table and prober are injectable, so everything is
testable offline.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import ipaddress
import json
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

Scanner = Callable[..., Any]
NeighborsFn = Callable[[], list[dict[str, Any]]]
PortProber = Callable[[str, float], bool]

# TCP port of the Tuya local API (tinytuya's TCPPORT; 6667 is the encrypted
# UDP broadcast port); an open port on a LAN neighbour is a strong hint of
# a Tuya device even when its broadcasts are blocked and its credentials
# are unknown.
TUYA_LOCAL_PORT = 6668
Prober = Callable[[str, float], bool]

MIN_TIMEOUT_SECONDS = 1.0
MAX_TIMEOUT_SECONDS = 60.0


class DiscoveryError(Exception):
    """Discovery failed (bad timeout, scanner error, missing tty, ...)."""


def _default_scanner() -> Scanner:
    try:
        from tinytuya.scanner import devices
    except ImportError as exc:
        raise DiscoveryError("Missing tinytuya package (run: scripts/dev.sh setup)") from exc
    return devices


def normalize_devices(raw: Any) -> list[dict[str, Any]]:
    """Normalises a TinyTuya scanner result into a list of plug dicts.

    Accepts the scanner's dictionary keyed by IP (default) or by device id;
    anything unusable (no id, no valid IPv4 address, not a dict) is skipped.
    The result is sorted by IP and de-duplicated by device id.
    """
    if not isinstance(raw, Mapping):
        return []
    found: list[dict[str, Any]] = []
    for key, item in raw.items():
        if not isinstance(item, Mapping):
            continue
        ip_text = str(item.get("ip") or key or "").strip()
        try:
            ip = str(ipaddress.IPv4Address(ip_text))
        except ValueError:
            continue
        dev_id = str(item.get("gwId") or item.get("id") or "").strip()
        if not dev_id:
            continue
        version = item.get("version")
        key_value = item.get("key")
        found.append(
            {
                "ip": ip,
                "dev_id": dev_id,
                "version": str(version) if version is not None else None,
                "name": str(item.get("name") or ""),
                "local_key": str(key_value) if isinstance(key_value, str) and key_value else None,
            }
        )
    found.sort(key=lambda d: (d["ip"], d["dev_id"]))
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for device in found:
        if device["dev_id"] not in seen:
            seen.add(device["dev_id"])
            unique.append(device)
    return unique


@dataclass(frozen=True)
class KnownPlug:
    """A plug whose credentials are already known (from `config.toml`)."""

    dev_id: str
    local_key: str | None
    version: str | None = None
    ip: str | None = None


def parse_neighbors(output: str) -> list[dict[str, Any]]:
    """Parses `ip neigh show` output into [{"ip": ..., "mac": ...|None}]."""
    out: list[dict[str, Any]] = []
    for line in output.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        try:
            ip = str(ipaddress.IPv4Address(parts[0]))
        except ValueError:
            continue
        mac = None
        if "lladdr" in parts:
            at = parts.index("lladdr")
            if at + 1 < len(parts):
                mac = parts[at + 1].lower()
        if mac is None:
            continue  # FAILED/INCOMPLETE entries have no hardware address
        out.append({"ip": ip, "mac": mac})
    return out


def system_neighbors() -> list[dict[str, Any]]:
    """The kernel ARP neighbour table, via `ip neigh show` ([] when unavailable)."""
    try:
        result = subprocess.run(["ip", "neigh", "show"], capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_neighbors(result.stdout or "")


def mac_from_dev_id(dev_id: str) -> str | None:
    """MAC address encoded in a 20-hex-char device id (last 12 hex chars), or None."""
    if len(dev_id) != 20:
        return None
    try:
        raw = bytes.fromhex(dev_id[-12:])
    except ValueError:
        return None
    return ":".join(f"{byte:02x}" for byte in raw)


def _candidate_ips(known: KnownPlug, neighbors: list[dict[str, Any]]) -> list[str]:
    """Probe order: MAC match, then the configured IP, then the rest of the ARP table."""
    ordered: list[str] = []

    def add(value: Any) -> None:
        try:
            ip = str(ipaddress.IPv4Address(str(value)))
        except ValueError:
            return
        if ip not in ordered:
            ordered.append(ip)

    mac = mac_from_dev_id(known.dev_id)
    if mac:
        for neighbor in neighbors:
            if str(neighbor.get("mac") or "").lower() == mac:
                add(neighbor.get("ip"))
    if known.ip:
        add(known.ip)
    for neighbor in neighbors:
        add(neighbor.get("ip"))
    return ordered


def _make_default_prober(known: KnownPlug) -> Prober:
    """Prober answering "does a Tuya device with these credentials live at this IP?"."""

    def prober(ip: str, timeout: float) -> bool:
        try:
            import tinytuya
        except ImportError:
            return False
        try:
            version = float(known.version) if known.version else 3.3
        except ValueError:
            version = 3.3
        device = None
        try:
            device = tinytuya.Device(
                known.dev_id,
                ip,
                known.local_key,
                version=version,
                connection_timeout=timeout,
                connection_retry_limit=1,
                connection_retry_delay=0,
            )
            device.set_socketTimeout(timeout)
            reply = device.status()
            return isinstance(reply, dict) and isinstance(reply.get("dps"), dict)
        except Exception:
            return False
        finally:
            if device is not None:
                with contextlib.suppress(Exception):
                    device.close()

    return prober


def locate_known_plug(
    known: KnownPlug,
    neighbors: list[dict[str, Any]],
    prober: Prober,
    *,
    budget: float,
) -> dict[str, Any] | None:
    """Probes ARP candidates concurrently (within `budget` seconds) and returns
    the highest-priority candidate that answers with the known credentials."""
    candidates = _candidate_ips(known, neighbors)
    if not candidates or budget <= 0:
        return None
    per_probe = max(0.2, min(2.0, budget))
    answered: set[str] = set()
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(candidates))) as pool:
        futures = {pool.submit(prober, ip, per_probe): ip for ip in candidates}
        done, _pending = concurrent.futures.wait(futures, timeout=budget)
        for future in done:
            with contextlib.suppress(Exception):
                if future.result():
                    answered.add(futures[future])
    for ip in candidates:
        if ip in answered:
            return {"ip": ip, "dev_id": known.dev_id, "version": known.version, "name": "", "local_key": known.local_key}
    return None


def _default_port_prober(ip: str, timeout: float) -> bool:
    try:
        with socket.create_connection((ip, TUYA_LOCAL_PORT), timeout=timeout):
            return True
    except OSError:
        return False


def find_port_candidates(
    neighbors: list[dict[str, Any]],
    port_prober: PortProber,
    *,
    per_probe: float = 0.7,
) -> list[dict[str, Any]]:
    """ARP neighbours with the Tuya local-API port open, as unidentified
    candidates (`dev_id` empty — credentials are still needed to use one)."""
    ips: list[str] = []
    for neighbor in neighbors:
        try:
            ip = str(ipaddress.IPv4Address(str(neighbor.get("ip"))))
        except ValueError:
            continue
        if ip not in ips:
            ips.append(ip)
    if not ips:
        return []
    answered: set[str] = set()
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(16, len(ips))) as pool:
        futures = {pool.submit(port_prober, ip, per_probe): ip for ip in ips}
        for future in concurrent.futures.as_completed(futures):
            with contextlib.suppress(Exception):
                if future.result():
                    answered.add(futures[future])
    return [{"ip": ip, "dev_id": "", "version": None, "name": "", "local_key": None} for ip in sorted(answered)]


def discover_plugs(
    timeout: float = 10.0,
    *,
    scanner: Scanner | None = None,
    known: KnownPlug | None = None,
    neighbors: NeighborsFn | None = None,
    prober: Prober | None = None,
    include_port_candidates: bool = False,
    port_prober: PortProber | None = None,
) -> list[dict[str, Any]]:
    """Scans the LAN for `timeout` seconds and returns the plugs found.

    With `known` (a plug whose `dev_id` + `local_key` are already known), the
    configured plug is first located actively: ARP neighbours are probed with
    its credentials within half the budget. The passive broadcast scan then
    runs for the remaining time and may add other plugs. Without `known` the
    whole budget goes to the passive scan — the scanner runs without polling
    the devices (no key needed to *see* a broadcast) and without ever
    prompting on stdin (`assume_yes=True`), so this is safe to call from the
    backend service and from the installer under `curl | bash`.
    """
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise DiscoveryError(f"Scan timeout must be a number of seconds, got {timeout!r}")
    if not MIN_TIMEOUT_SECONDS <= float(timeout) <= MAX_TIMEOUT_SECONDS:
        raise DiscoveryError(f"Scan timeout must be between {MIN_TIMEOUT_SECONDS:g} and {MAX_TIMEOUT_SECONDS:g} seconds, got {timeout!r}")
    started = time.monotonic()
    found: list[dict[str, Any]] = []
    active_attempted = False
    if known is not None and known.dev_id and known.local_key:
        active_attempted = True
        try:
            neighbor_list = (neighbors or system_neighbors)()
        except Exception:
            neighbor_list = []
        located = locate_known_plug(
            known,
            neighbor_list or [],
            prober or _make_default_prober(known),
            budget=max(1.0, float(timeout) * 0.5),
        )
        if located is not None:
            found.append(located)
    remaining = float(timeout) - (time.monotonic() - started)
    scantime = float(timeout) if not active_attempted else max(1.0, remaining)
    scan = scanner or _default_scanner()
    try:
        raw = scan(
            verbose=False,
            color=False,
            poll=False,
            scantime=scantime,
            assume_yes=True,
            discover=True,
            forcescan=False,
        )
    except DiscoveryError:
        raise
    except Exception as exc:
        raise DiscoveryError(str(exc) or exc.__class__.__name__) from exc
    seen = {device["dev_id"] for device in found}
    for device in normalize_devices(raw):
        if device["dev_id"] not in seen:
            seen.add(device["dev_id"])
            found.append(device)
    if include_port_candidates and not found:
        # No broadcast heard and no configured plug located: fall back to
        # probing ARP neighbours for the Tuya local-API port. The caller
        # (installer) can preselect such an address; dev_id/local_key still
        # have to be entered manually for it.
        try:
            neighbor_list = (neighbors or system_neighbors)()
        except Exception:
            neighbor_list = []
        found.extend(find_port_candidates(neighbor_list or [], port_prober or _default_port_prober))
    found.sort(key=lambda d: (d["ip"], d["dev_id"]))
    return found


def format_device(device: Mapping[str, Any]) -> str:
    if not device.get("dev_id"):
        return f"{device['ip']}  (Tuya local API port open; dev_id/local_key unknown — enter manually)"
    version = device.get("version") or "?"
    name = str(device.get("name") or "-")
    key_note = "found" if device.get("local_key") else "missing (enter it manually)"
    return f"{device['ip']}  dev_id={device['dev_id']}  version={version}  name={name}  local_key: {key_note}"


# ---- command line ---------------------------------------------------------------


def _prompt_choice(count: int) -> int:
    """Asks on /dev/tty (never stdin: under `curl | bash` stdin is the script)."""
    try:
        tty_in = open("/dev/tty", encoding="utf-8")  # noqa: SIM115 - closed in the finally below
    except OSError as exc:
        raise DiscoveryError("No terminal available for the interactive picker") from exc
    try:
        for _ in range(5):
            print(f"Pick a plug [1-{count}] or 0 to enter the data manually: ", end="", file=sys.stderr, flush=True)
            line = tty_in.readline()
            if not line:
                return 0
            try:
                choice = int(line.strip())
            except ValueError:
                choice = -1
            if 0 <= choice <= count:
                return choice
            print("Please enter a number from the list.", file=sys.stderr)
        return 0
    finally:
        tty_in.close()


def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m energy_backend.discovery", description="Find Tuya plugs on the LAN.")
    parser.add_argument("--timeout", type=float, default=10.0, help="scan window in seconds (default 10)")
    parser.add_argument(
        "--config",
        help="config.toml whose plug is also located actively (ARP neighbours probed with its dev_id/local_key), for networks where UDP broadcasts never arrive",
    )
    parser.add_argument("--json", action="store_true", dest="json_output", help="print the found devices as JSON")
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="list the found plugs, let the user pick one, and print the chosen device as JSON to stdout (all prompts go to stderr / /dev/tty); prints null when the user picks manual entry or nothing was found",
    )
    args = parser.parse_args(argv)
    known = None
    if args.config is not None:
        from .config import ConfigError, load_config

        try:
            cfg = load_config(args.config)
        except (ConfigError, OSError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        known = KnownPlug(
            dev_id=cfg.device.dev_id,
            local_key=cfg.device.local_key,
            version=cfg.device.protocol_version,
            ip=cfg.device.ip,
        )
    try:
        devices = discover_plugs(
            args.timeout,
            known=known,
            include_port_candidates=args.interactive or not args.json_output,
        )
    except DiscoveryError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if args.interactive:
        if not devices:
            print("No Tuya devices found on the network. Entering the data manually.", file=sys.stderr)
            print("null")
            return 0
        for index, device in enumerate(devices, start=1):
            print(f"  {index}) {format_device(device)}", file=sys.stderr)
        try:
            choice = _prompt_choice(len(devices))
        except DiscoveryError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        print("null" if choice == 0 else json.dumps(devices[choice - 1], ensure_ascii=False))
        return 0
    if args.json_output:
        print(json.dumps(devices, ensure_ascii=False, indent=2))
    else:
        for device in devices:
            print(format_device(device))
        if not devices:
            print("No Tuya devices found on the network.")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
