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


# ---- locating the configured plug actively (ARP + credential probe) -----------------


def test_parse_neighbors():
    from energy_backend.discovery import parse_neighbors

    text = (
        "192.168.0.30 dev eno2 lladdr d4:a6:51:c0:40:a0 REACHABLE\n"
        "192.168.0.1 dev eno2 lladdr 68:02:b8:97:cb:a5 DELAY\n"
        "192.168.0.99 dev eno2 FAILED\n"
        "garbage line\n"
    )
    assert parse_neighbors(text) == [
        {"ip": "192.168.0.30", "mac": "d4:a6:51:c0:40:a0"},
        {"ip": "192.168.0.1", "mac": "68:02:b8:97:cb:a5"},
    ]
    assert parse_neighbors("") == []


def test_mac_from_dev_id():
    from energy_backend.discovery import mac_from_dev_id

    assert mac_from_dev_id("aaaaaaaaD4A651C040A0") == "d4:a6:51:c0:40:a0"
    assert mac_from_dev_id("bfa7e1719499a7db7dy3as") is None  # not 20 hex chars
    assert mac_from_dev_id("short") is None
    assert mac_from_dev_id("") is None


def test_locate_known_plug_prefers_mac_match_over_other_candidates():
    from energy_backend.discovery import KnownPlug, locate_known_plug

    known = KnownPlug(dev_id="aaaaaaaaD4A651C040A0", local_key="key123", version="3.3", ip="192.168.0.99")
    neighbors = [
        {"ip": "192.168.0.1", "mac": "68:02:b8:97:cb:a5"},
        {"ip": "192.168.0.30", "mac": "d4:a6:51:c0:40:a0"},
    ]
    probed = []

    def prober(ip, timeout):
        probed.append(ip)
        return ip in ("192.168.0.1", "192.168.0.30")  # both answer, the MAC match must win

    found = locate_known_plug(known, neighbors, prober, budget=5.0)
    assert found == {
        "ip": "192.168.0.30",
        "dev_id": "aaaaaaaaD4A651C040A0",
        "version": "3.3",
        "name": "",
        "local_key": "key123",
    }
    assert "192.168.0.99" in probed  # the configured IP is tried too


def test_discover_plugs_finds_known_plug_even_when_broadcasts_are_blocked():
    from energy_backend.discovery import KnownPlug

    known = KnownPlug(dev_id="dev123", local_key="key123", version="3.3", ip="192.168.0.30")

    def fake_scanner(**kwargs):
        assert 0 < kwargs["scantime"] <= 10
        return {}  # the router blocks the broadcasts: the passive scan hears nothing

    out = discover_plugs(
        10,
        scanner=fake_scanner,
        known=known,
        neighbors=lambda: [{"ip": "192.168.0.30", "mac": "d4:a6:51:c0:40:a0"}],
        prober=lambda ip, timeout: ip == "192.168.0.30",
    )
    assert out == [
        {"ip": "192.168.0.30", "dev_id": "dev123", "version": "3.3", "name": "", "local_key": "key123"}
    ]


def test_discover_plugs_falls_back_to_passive_scan_when_probe_fails():
    from energy_backend.discovery import KnownPlug

    known = KnownPlug(dev_id="dev123", local_key="key123", version="3.3", ip="192.168.0.30")
    out = discover_plugs(
        10,
        scanner=lambda **kw: {"192.168.0.77": raw_device(ip="192.168.0.77")},
        known=known,
        neighbors=lambda: [{"ip": "192.168.0.30", "mac": "d4:a6:51:c0:40:a0"}],
        prober=lambda ip, timeout: False,
    )
    assert [d["ip"] for d in out] == ["192.168.0.77"]


def test_discover_plugs_without_local_key_skips_active_probing():
    from energy_backend.discovery import KnownPlug

    known = KnownPlug(dev_id="dev123", local_key=None, version="3.3", ip="192.168.0.30")
    probed = []
    out = discover_plugs(
        10,
        scanner=lambda **kw: {},
        known=known,
        neighbors=lambda: [{"ip": "192.168.0.30", "mac": None}],
        prober=lambda ip, timeout: probed.append(ip) or True,
    )
    assert out == []
    assert probed == []  # cannot authenticate to the plug without its key: do not even try


# ---- port candidates: ARP neighbours with the Tuya local-API port open ----


def test_discover_plugs_finds_port_candidates_when_passive_scan_is_empty():
    from energy_backend.discovery import discover_plugs as dp

    probed = []

    def port_prober(ip, timeout):
        probed.append(ip)
        return ip == "192.168.0.30"

    out = dp(
        5,
        scanner=lambda **kw: {},  # broadcasts blocked: passive hears nothing
        neighbors=lambda: [
            {"ip": "192.168.0.1", "mac": "68:02:b8:97:cb:a5"},
            {"ip": "192.168.0.30", "mac": "d4:a6:51:c0:40:a0"},
        ],
        include_port_candidates=True,
        port_prober=port_prober,
    )
    assert out == [
        {"ip": "192.168.0.30", "dev_id": "", "version": None, "name": "", "local_key": None}
    ]
    assert set(probed) == {"192.168.0.1", "192.168.0.30"}


def test_port_candidates_not_probed_when_device_identified():
    from energy_backend.discovery import discover_plugs as dp

    probed = []
    out = dp(
        5,
        scanner=lambda **kw: {"192.168.0.50": raw_device()},
        neighbors=lambda: [{"ip": "192.168.0.50", "mac": "aa:bb:cc:dd:ee:ff"}],
        include_port_candidates=True,
        port_prober=lambda ip, timeout: probed.append(ip) or True,
    )
    assert [d["dev_id"] for d in out] == ["abc123def456abc123de"]
    assert probed == []


def test_port_candidates_off_by_default():
    from energy_backend.discovery import discover_plugs as dp

    out = dp(
        5,
        scanner=lambda **kw: {},
        neighbors=lambda: [{"ip": "192.168.0.30", "mac": None}],
        port_prober=lambda ip, timeout: True,
    )
    assert out == []
