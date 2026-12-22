"""Circular buffer of recent live readings (docs/PROJECT.md).

Pure logic with no network or socket dependencies: the `local` module will
append further samples here, and the HTTP server will read them for the /live
endpoint. The buffer is thread-safe (writes and reads from different threads).

Samples are returned from oldest to newest, i.e. in the order the chart is
drawn from left to right.
"""

from __future__ import annotations

import math
import threading
from collections import deque
from dataclasses import asdict, dataclass


@dataclass(frozen=True, slots=True)
class Sample:
    """One reading from the socket. `time` is Unix seconds."""

    time: float
    power_w: float
    voltage_v: float
    current_a: float

    def to_dict(self) -> dict[str, float]:
        return asdict(self)


class LiveBuffer:
    """The last `capacity` samples; the oldest are evicted automatically."""

    def __init__(self, capacity: int):
        if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 1:
            raise ValueError("capacity must be an integer >= 1")
        self._items: deque[Sample] = deque(maxlen=capacity)
        self._lock = threading.Lock()

    @classmethod
    def for_window(cls, minutes: float, interval_seconds: float) -> LiveBuffer:
        """Buffer holding `minutes` minutes of samples collected every `interval_seconds`."""
        if minutes <= 0 or interval_seconds <= 0:
            raise ValueError("minutes and interval_seconds must be positive")
        return cls(max(1, math.ceil(minutes * 60 / interval_seconds)))

    @property
    def capacity(self) -> int:
        return self._items.maxlen or 0

    def append(self, sample: Sample) -> None:
        with self._lock:
            self._items.append(sample)

    def last(self, n: int | None = None) -> list[Sample]:
        """The last `n` samples (from the oldest); with no `n`, all of them."""
        with self._lock:
            items = list(self._items)
        if n is None:
            return items
        if n <= 0:
            return []
        return items[-n:]

    def latest(self) -> Sample | None:
        with self._lock:
            return self._items[-1] if self._items else None

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)
