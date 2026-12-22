import threading
import time

import pytest
from energy_backend.livebuffer import LiveBuffer
from energy_backend.local import (
    LocalPoller,
    ReadingError,
    Scales,
    extract_dps,
    parse_dps,
    poller_from_config,
    probe,
    tinytuya_device_factory,
)

GOOD_DPS = {"1": True, "18": 543, "19": 1250, "20": 2308}


def reply(dps=None):
    return {"devId": "abc", "dps": dict(GOOD_DPS if dps is None else dps)}


class FakeDevice:
    def __init__(self, replies):
        self.replies = list(replies)
        self.closed = False

    def status(self):
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def close(self):
        self.closed = True


class FakeStop:
    """Fake Event: ends the loop after `limit` iterations and remembers the delays."""

    def __init__(self, limit):
        self.limit, self.delays = limit, []

    def is_set(self):
        return len(self.delays) >= self.limit

    def wait(self, delay):
        self.delays.append(delay)


# ---- parsing --------------------------------------------------------------


def test_parse_dps_default_scales():
    s = parse_dps(GOOD_DPS, timestamp=100.1234)
    assert (s.time, s.power_w, s.voltage_v, s.current_a) == (100.123, 125.0, 230.8, 0.543)


def test_parse_dps_custom_scales_and_int_keys():
    s = parse_dps({18: 1, 19: 5, 20: 2300}, timestamp=1.0, scales=Scales(1.0, 1.0, 10.0))
    assert (s.power_w, s.voltage_v, s.current_a) == (5.0, 230.0, 1.0)


@pytest.mark.parametrize(
    "dps, fragment",
    [
        ({"19": 1, "20": 2}, "DP 18"),
        ({"18": 1, "20": 2}, "DP 19"),
        ({"18": 1, "19": 2}, "DP 20"),
        ({"18": "x", "19": 1, "20": 2}, "non-numeric"),
        ({"18": True, "19": 1, "20": 2}, "non-numeric"),
        ({"18": 1, "19": -5, "20": 2}, "negative"),
    ],
)
def test_parse_dps_errors(dps, fragment):
    with pytest.raises(ReadingError, match=fragment):
        parse_dps(dps, timestamp=1.0)


@pytest.mark.parametrize(
    "bad, fragment",
    [
        (None, "Unexpected"),
        ("text", "Unexpected"),
        ({"Error": "Network Error: Unable to Connect", "Err": "901"}, "901"),
        ({"devId": "x"}, "dps"),
        ({"dps": "not-a-dict"}, "dps"),
    ],
)
def test_extract_dps_errors(bad, fragment):
    with pytest.raises(ReadingError, match=fragment):
        extract_dps(bad)


# ---- poller ------------------------------------------------------------------


def make_poller(factory, **kwargs):
    buf = LiveBuffer(10)
    kwargs.setdefault("interval", 5.0)
    kwargs.setdefault("clock", lambda: 1000.0)
    return LocalPoller(factory, buf, **kwargs), buf


def test_poll_once_appends_to_buffer():
    poller, buf = make_poller(lambda: None)
    sample = poller.poll_once(FakeDevice([reply()]))
    assert buf.latest() == sample and sample.power_w == 125.0


def test_poll_once_merges_partial_dps_updates():
    poller, buf = make_poller(lambda: None)
    device = FakeDevice(
        [
            reply({"18": 146, "19": 265, "20": 2428}),
            reply({"18": 102, "19": 219}),  # DP 20 missing in the partial packet
        ]
    )
    first = poller.poll_once(device)
    second = poller.poll_once(device)
    assert (first.power_w, first.voltage_v, first.current_a) == (26.5, 242.8, 0.146)
    assert (second.power_w, second.voltage_v, second.current_a) == (21.9, 242.8, 0.102)
    assert len(buf) == 2


def test_backoff_delay_grows_and_is_capped():
    poller, _ = make_poller(lambda: None, interval=5.0, max_backoff=60.0)
    assert [poller.backoff_delay(n) for n in range(0, 6)] == [5.0, 10.0, 20.0, 40.0, 60.0, 60.0]


def test_invalid_poller_arguments():
    with pytest.raises(ValueError):
        make_poller(lambda: None, interval=0)
    with pytest.raises(ValueError):
        make_poller(lambda: None, interval=10, max_backoff=5)


def test_run_reconnects_after_failures_and_recovers():
    devices = []

    def factory():
        # 1st device: one good read, then an error; 2nd: protocol error; 3rd: works
        plan = [
            [reply(), OSError("connection broken")],
            [{"Error": "Network Error: Unable to Connect", "Err": "901"}],
            [reply(), reply()],
        ][len(devices)]
        devices.append(FakeDevice(plan))
        return devices[-1]

    poller, buf = make_poller(factory)
    stop = FakeStop(limit=5)
    poller.run(stop)

    # success (5 s), error 1 (10 s), error 2 (20 s), success (5 s), success (5 s)
    assert stop.delays == [5.0, 10.0, 20.0, 5.0, 5.0]
    assert len(devices) == 3  # a new device after each error
    assert devices[0].closed and devices[1].closed and devices[2].closed
    assert len(buf) == 3
    state = poller.status()
    assert state["device_online"] is True and state["last_error"] is None
    assert state["last_live_at"] == 1000.0


def test_status_reports_error_while_offline():
    poller, _ = make_poller(lambda: (_ for _ in ()).throw(ConnectionError("no route")))
    poller.run(FakeStop(limit=2))
    state = poller.status()
    assert state["device_online"] is False
    assert "no route" in state["last_error"]
    assert state["last_live_at"] is None


def test_initial_status_is_offline_without_error():
    poller, _ = make_poller(lambda: None)
    assert poller.status() == {"device_online": False, "last_live_at": None, "last_error": None}


def test_real_thread_start_and_stop():
    device = FakeDevice([reply() for _ in range(1000)])
    poller, buf = make_poller(lambda: device, interval=0.01, max_backoff=0.05)
    poller.start()
    deadline = time.time() + 5
    while len(buf) < 3 and time.time() < deadline:
        time.sleep(0.01)
    poller.stop()
    assert len(buf) >= 3
    assert device.closed
    assert not any(t.name == "local-poller" and t.is_alive() for t in threading.enumerate())
    poller.stop()  # stopping again does no harm


# ---- configuration and factory --------------------------------------------------


def test_poller_from_config_requires_local_keys():
    from energy_backend.config import ConfigError, parse_config

    cfg = parse_config({"device": {"dev_id": "x"}, "cloud": {"username": "u"}})
    with pytest.raises(ConfigError, match="ip, local_key"):
        poller_from_config(cfg, LiveBuffer(5))
    full = parse_config(
        {
            "device": {"dev_id": "x", "ip": "192.0.2.1", "local_key": "k"},
            "cloud": {"username": "u"},
            "live": {"poll_interval_seconds": 2},
        }
    )
    poller = poller_from_config(full, LiveBuffer(5))
    assert poller.interval == 2.0


def test_tinytuya_factory_builds_device_without_network():
    pytest.importorskip("tinytuya")
    device = tinytuya_device_factory("devid123", "192.0.2.1", "0123456789abcdef", version="3.3")()
    assert callable(device.status)


def test_tinytuya_factory_disables_internal_retries(monkeypatch):
    tinytuya = pytest.importorskip("tinytuya")
    calls = []

    class Recorder:
        def __init__(self, *args, **kwargs):
            calls.append((args, kwargs))

        def set_socketPersistent(self, value):
            calls.append(("persistent", value))

        def set_socketTimeout(self, value):
            calls.append(("timeout", value))

    monkeypatch.setattr(tinytuya, "Device", Recorder)
    tinytuya_device_factory("id1", "192.0.2.1", "key", version="3.4", timeout=3.0)()
    args, kwargs = calls[0]
    assert args == ("id1", "192.0.2.1", "key")
    assert kwargs["version"] == 3.4
    assert kwargs["connection_retry_limit"] == 1 and kwargs["connection_retry_delay"] == 0
    assert kwargs["connection_timeout"] == 3.0
    assert ("persistent", True) in calls and ("timeout", 3.0) in calls


# ---- probe -------------------------------------------------------------------


def test_probe_prints_raw_and_interpreted_values():
    device = FakeDevice([reply(), {"Error": "Timeout", "Err": "902"}])
    lines = []
    code = probe(lambda: device, count=2, interval=0, out=lines.append, sleep=lambda s: None)
    text = "\n".join(lines)
    assert code == 0 and device.closed
    assert "'19': 1250" in text and "power 125.0 W" in text and "voltage 230.8 V" in text
    assert "interpret" in text and "Scales" in text


def test_probe_fails_when_nothing_works():
    device = FakeDevice([{"Error": "Timeout", "Err": "902"}])
    lines = []
    assert probe(lambda: device, count=1, out=lines.append, sleep=lambda s: None) == 1
    assert "Scales" not in "\n".join(lines)
