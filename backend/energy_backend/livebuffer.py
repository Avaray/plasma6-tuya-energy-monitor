"""Bufor kołowy ostatnich odczytów na żywo (PLAN.md, etap 2).

Czysta logika bez zależności od sieci i od gniazdka: moduł `local` będzie
dopisywał tu kolejne próbki, a serwer HTTP czytał je dla endpointu /live.
Bufor jest bezpieczny wątkowo (zapis i odczyt z różnych wątków).

Próbki zwracane są od najstarszej do najnowszej, czyli w kolejności, w jakiej
wykres rysuje się od lewej do prawej.
"""

from __future__ import annotations

import math
import threading
from collections import deque
from dataclasses import asdict, dataclass


@dataclass(frozen=True, slots=True)
class Sample:
    """Jeden odczyt z gniazdka. `time` to sekundy Unix."""

    time: float
    power_w: float
    voltage_v: float
    current_a: float

    def to_dict(self) -> dict[str, float]:
        return asdict(self)


class LiveBuffer:
    """Ostatnie `capacity` próbek; najstarsze są wypierane automatycznie."""

    def __init__(self, capacity: int):
        if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 1:
            raise ValueError("capacity musi być liczbą całkowitą >= 1")
        self._items: deque[Sample] = deque(maxlen=capacity)
        self._lock = threading.Lock()

    @classmethod
    def for_window(cls, minutes: float, interval_seconds: float) -> "LiveBuffer":
        """Bufor mieszczący `minutes` minut próbek zbieranych co `interval_seconds`."""
        if minutes <= 0 or interval_seconds <= 0:
            raise ValueError("minutes i interval_seconds muszą być dodatnie")
        return cls(max(1, math.ceil(minutes * 60 / interval_seconds)))

    @property
    def capacity(self) -> int:
        return self._items.maxlen or 0

    def append(self, sample: Sample) -> None:
        with self._lock:
            self._items.append(sample)

    def last(self, n: int | None = None) -> list[Sample]:
        """Ostatnie `n` próbek (od najstarszej); bez `n` wszystkie."""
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
