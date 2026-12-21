import threading

import pytest

from energy_backend.livebuffer import LiveBuffer, Sample


def make(i: int) -> Sample:
    return Sample(time=float(i), power_w=float(i), voltage_v=230.0, current_a=0.1)


def test_empty_buffer():
    buf = LiveBuffer(3)
    assert len(buf) == 0
    assert buf.latest() is None
    assert buf.last() == []
    assert buf.last(5) == []


def test_oldest_samples_are_evicted():
    buf = LiveBuffer(3)
    for i in range(5):
        buf.append(make(i))
    assert len(buf) == 3
    assert [s.time for s in buf.last()] == [2.0, 3.0, 4.0]
    assert buf.latest().time == 4.0


def test_last_returns_chronological_tail():
    buf = LiveBuffer(10)
    for i in range(6):
        buf.append(make(i))
    assert [s.time for s in buf.last(2)] == [4.0, 5.0]
    assert [s.time for s in buf.last(100)] == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]


@pytest.mark.parametrize("n", [0, -1, -100])
def test_last_with_non_positive_n_is_empty(n):
    buf = LiveBuffer(3)
    buf.append(make(1))
    assert buf.last(n) == []


def test_clear():
    buf = LiveBuffer(3)
    buf.append(make(1))
    buf.clear()
    assert len(buf) == 0


@pytest.mark.parametrize("capacity", [0, -1, 2.5, True, "3"])
def test_invalid_capacity(capacity):
    with pytest.raises(ValueError):
        LiveBuffer(capacity)


@pytest.mark.parametrize(
    "minutes, interval, expected",
    [(15, 5, 180), (1, 7, 9), (0.5, 5, 6), (0.01, 5, 1)],
)
def test_for_window_capacity(minutes, interval, expected):
    assert LiveBuffer.for_window(minutes, interval).capacity == expected


@pytest.mark.parametrize("minutes, interval", [(0, 5), (5, 0), (-1, 5), (5, -1)])
def test_for_window_rejects_non_positive(minutes, interval):
    with pytest.raises(ValueError):
        LiveBuffer.for_window(minutes, interval)


def test_sample_to_dict_has_contract_fields():
    assert set(make(1).to_dict()) == {"time", "power_w", "voltage_v", "current_a"}


def test_concurrent_appends_respect_capacity():
    buf = LiveBuffer(50)

    def worker(offset: int) -> None:
        for i in range(500):
            buf.append(make(offset + i))
            buf.last(10)

    threads = [threading.Thread(target=worker, args=(k * 1000,)) for k in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(buf) == 50
