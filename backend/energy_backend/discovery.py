"""Automatic discovery of Tuya plugs on the LAN (docs/PROJECT.md).

Listens for the devices' UDP broadcasts (ports 6666/6667/7000) through
TinyTuya's scanner and returns the plugs seen on the local network: their IP
address and device id come from the broadcast itself. The `local_key` is
*not* part of it (a 3.3 broadcast is encrypted) — it is returned only when
TinyTuya already knows it from its local `devices.json`; otherwise it still
has to be entered manually (from the LEDVANCE app, docs/TUYA_API.md §10).

The scanner is injectable, so the parsing/normalisation is testable offline.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import sys
from collections.abc import Callable, Mapping
from typing import Any

Scanner = Callable[..., Any]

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


def discover_plugs(timeout: float = 10.0, *, scanner: Scanner | None = None) -> list[dict[str, Any]]:
    """Scans the LAN for `timeout` seconds and returns the plugs found.

    The scanner runs without polling the devices (no key needed to *see* a
    broadcast) and without ever prompting on stdin (`assume_yes=True`), so
    this is safe to call from the backend service and from the installer
    under `curl | bash`.
    """
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise DiscoveryError(f"Scan timeout must be a number of seconds, got {timeout!r}")
    if not MIN_TIMEOUT_SECONDS <= float(timeout) <= MAX_TIMEOUT_SECONDS:
        raise DiscoveryError(f"Scan timeout must be between {MIN_TIMEOUT_SECONDS:g} and {MAX_TIMEOUT_SECONDS:g} seconds, got {timeout!r}")
    scan = scanner or _default_scanner()
    try:
        raw = scan(
            verbose=False,
            color=False,
            poll=False,
            scantime=float(timeout),
            assume_yes=True,
            discover=True,
            forcescan=False,
        )
    except DiscoveryError:
        raise
    except Exception as exc:
        raise DiscoveryError(str(exc) or exc.__class__.__name__) from exc
    return normalize_devices(raw)


def format_device(device: Mapping[str, Any]) -> str:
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
    parser.add_argument("--json", action="store_true", dest="json_output", help="print the found devices as JSON")
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="list the found plugs, let the user pick one, and print the chosen device as JSON to stdout (all prompts go to stderr / /dev/tty); prints null when the user picks manual entry or nothing was found",
    )
    args = parser.parse_args(argv)
    try:
        devices = discover_plugs(args.timeout)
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
