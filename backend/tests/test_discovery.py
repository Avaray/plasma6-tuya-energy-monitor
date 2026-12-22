"""Tests of LAN plug discovery (energy_backend/discovery.py) with a fake scanner."""

import pytest
from energy_backend.discovery import DiscoveryError, discover_plugs, normalize_devices


def raw_device(**overrides):
    device = {
        "ip": "192.168.0.50",
        "gwId": "abc123def456abc123de",
        "version": "3.3",
        "name": "Smart Plug",
        "key": "",
        "mac": "",
        "origin": "broadcast",
    }
    device.update(overrides)
    return device


def test_normalize_devices_by_ip():
    out = normalize_devices({"192.168.0.50": raw_device()})
    assert out == [
        {
            "ip": "192.168.0.50",
            "dev_id": "abc123def456abc123de",
            "version": "3.3",
            "name": "Smart Plug",
            "local_key": None,
        }
    ]


def test_normalize_keeps_a_found_local_key_for_local_use():
    out = normalize_devices({"192.168.0.50": raw_device(key="0123456789abcdef")})
    assert out[0]["local_key"] == "0123456789abcdef"


def test_normalize_accepts_id_key_and_numeric_version():
    out = normalize_devices({"abc123def456abc123de": raw_device(version=3.3, ip="192.168.0.51")})
    assert out[0]["ip"] == "192.168.0.51"
    assert out[0]["version"] == "3.3"


def test_normalize_skips_unusable_entries():
    raw = {
        "192.168.0.50": raw_device(),
        "10.0.0.9": {"version": "3.3"},  # no gwId/id
        "999.0.0.1": raw_device(gwId="otherdev", ip="999.0.0.1"),  # invalid IPv4 address
        "not-an-ip": raw_device(ip="", gwId="noipdev"),  # neither the ip field nor the key is an IPv4
        "junk": "not-a-dict",
    }
    out = normalize_devices(raw)
    assert [d["dev_id"] for d in out] == ["abc123def456abc123de"]


def test_normalize_dedupes_by_dev_id_and_sorts_by_ip():
    raw = {
        "192.168.0.60": raw_device(ip="192.168.0.60"),
        "192.168.0.40": raw_device(ip="192.168.0.40"),
        "192.168.0.70": raw_device(gwId="zzzdev", ip="192.168.0.70"),
    }
    out = normalize_devices(raw)
    assert [(d["ip"], d["dev_id"]) for d in out] == [
        ("192.168.0.40", "abc123def456abc123de"),
        ("192.168.0.70", "zzzdev"),
    ]


@pytest.mark.parametrize("raw", [None, {}, [], "nope", 42])
def test_normalize_tolerates_empty_scanner_results(raw):
    assert normalize_devices(raw) == []


def test_discover_plugs_calls_scanner_without_prompts_or_polling():
    calls = []

    def fake_scanner(**kwargs):
        calls.append(kwargs)
        return {"192.168.0.50": raw_device()}

    out = discover_plugs(7.5, scanner=fake_scanner)
    assert out[0]["dev_id"] == "abc123def456abc123de"
    assert calls == [
        {
            "verbose": False,
            "color": False,
            "poll": False,
            "scantime": 7.5,
            "assume_yes": True,
            "discover": True,
            "forcescan": False,
        }
    ]


@pytest.mark.parametrize("timeout", [0, -1, 0.5, 61, "10", True, None])
def test_discover_plugs_rejects_bad_timeouts(timeout):
    with pytest.raises(DiscoveryError):
        discover_plugs(timeout, scanner=lambda **kw: {})


def test_discover_plugs_wraps_scanner_failures():
    def boom(**kwargs):
        raise OSError("permission denied")

    with pytest.raises(DiscoveryError, match="permission denied"):
        discover_plugs(5, scanner=boom)
