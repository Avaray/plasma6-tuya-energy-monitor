"""Testy komponentu BarChart.qml bez ekranu (Qt offscreen).

Wymagają PySide6 (widget/requirements-dev.txt); bez niego testy są pomijane.
Sprawdzamy sam wykres, bo to jedyny element widgetu niezależny od Plasmy.
"""

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")

pytest.importorskip("PySide6.QtQml")

from PySide6.QtCore import QCoreApplication, QUrl  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtQml import QQmlComponent, QQmlEngine  # noqa: E402
from PySide6.QtQuick import QQuickItem  # noqa: E402
from shiboken6 import getCppPointer, wrapInstance  # noqa: E402

QML = (
    Path(__file__).resolve().parents[1]
    / "org.example.energymonitor" / "contents" / "ui" / "BarChart.qml"
)
GREEN = "#6ee06e"


@pytest.fixture(scope="module")
def qapp():
    return QGuiApplication.instance() or QGuiApplication([])


class Chart:
    """Opakowanie na instancję BarChart: trzyma silnik QML przy życiu."""

    def __init__(self, qapp, **props):
        self.engine = QQmlEngine()
        # Komponent musi żyć tak długo jak obiekt: jego usunięcie niszczy utworzone elementy.
        component = self.component = QQmlComponent(self.engine, QUrl.fromLocalFile(str(QML)))
        assert component.status() == QQmlComponent.Status.Ready, component.errors()
        created = component.create()
        assert created is not None, component.errors()
        # create() zwraca ogólny QObject; potrzebujemy QQuickItem, żeby przejść po dzieciach
        self.item = wrapInstance(getCppPointer(created)[0], QQuickItem)
        self._created = created
        props.setdefault("width", 120)
        props.setdefault("height", 40)
        self.set(**props)

    def set(self, **props):
        for name, value in props.items():
            self.item.setProperty(name, value)
        QCoreApplication.processEvents()

    def bars(self):
        found = []

        def walk(item):
            for child in item.childItems():
                if child.objectName().startswith("bar"):
                    found.append(child)
                walk(child)

        walk(self.item)
        return sorted(found, key=lambda b: int(b.objectName()[3:]))

    def heights(self):
        return [round(b.property("height")) for b in self.bars()]


def test_tallest_bar_fills_the_whole_height(qapp):
    chart = Chart(qapp, values=[10, 50, 100, 25], barCount=4)
    assert chart.heights() == [4, 20, 40, 10]
    top = chart.bars()[2]
    assert top.property("height") == 40 and top.property("y") == 0


def test_zero_value_has_no_bar_and_bars_sit_on_the_bottom(qapp):
    chart = Chart(qapp, values=[0, 100, 50], barCount=3)
    assert chart.heights() == [0, 40, 20]
    for bar in chart.bars():
        assert bar.property("y") + bar.property("height") == 40


def test_tiny_positive_value_is_still_visible(qapp):
    chart = Chart(qapp, values=[1, 100000], barCount=2)
    assert chart.heights()[0] >= 1


def test_short_series_is_right_aligned(qapp):
    chart = Chart(qapp, values=[100], barCount=4)
    assert chart.heights() == [0, 0, 0, 40]


def test_only_the_last_bar_count_values_are_used_and_scaled(qapp):
    # stara, wielka wartość spoza okna nie może wpływać na skalę
    chart = Chart(qapp, values=[9999, 1, 2, 3, 4], barCount=4)
    assert chart.heights() == [10, 20, 30, 40]


def test_fixed_max_power_scales_bars_and_clamps_overflow(qapp):
    chart = Chart(qapp, values=[14, 50, 100, 150], barCount=4, maxPower=100)
    assert chart.heights() == [6, 20, 40, 40]


def test_all_zero_series_gives_flat_chart(qapp):
    chart = Chart(qapp, values=[0, 0, 0], barCount=3)
    assert chart.heights() == [0, 0, 0]
    assert chart.item.property("maxValue") == 0


def test_invalid_entries_count_as_zero(qapp):
    chart = Chart(qapp, values=[None, "abc", -5, 50], barCount=4)
    assert chart.heights() == [0, 0, 0, 40]


def test_empty_values(qapp):
    chart = Chart(qapp, values=[], barCount=5)
    assert chart.heights() == [0] * 5


def test_updating_values_redraws(qapp):
    chart = Chart(qapp, values=[10, 20], barCount=2)
    assert chart.heights() == [20, 40]
    chart.set(values=[40, 10])
    assert chart.heights() == [40, 10]


def test_changing_bar_count_rebuilds_bars(qapp):
    chart = Chart(qapp, values=[1, 2, 3, 4, 5, 6], barCount=3)
    assert len(chart.bars()) == 3
    chart.set(barCount=6)
    assert len(chart.bars()) == 6
    assert chart.heights()[-1] == 40


def test_zero_or_negative_bar_count_does_not_break(qapp):
    for count in (0, -3):
        chart = Chart(qapp, values=[5, 10], barCount=count)
        assert len(chart.bars()) == 1


def test_bars_fit_in_the_width_and_use_green(qapp):
    chart = Chart(qapp, values=list(range(1, 13)), barCount=12, width=120)
    bars = chart.bars()
    last = bars[-1]
    assert last.property("x") + last.property("width") <= 120 + 1e-6
    assert chart.item.property("gap") == 1            # 120 / 12 = 10 px na słupek
    assert all(b.property("color").name() == GREEN for b in bars)


def test_narrow_chart_drops_the_gaps(qapp):
    chart = Chart(qapp, values=list(range(1, 25)), barCount=24, width=22)
    assert chart.item.property("gap") == 0
    last = chart.bars()[-1]
    assert last.property("x") + last.property("width") <= 22 + 1e-6
    assert all(b.property("width") > 0 for b in chart.bars())


def test_bar_color_is_configurable(qapp):
    chart = Chart(qapp, values=[1], barCount=1, barColor="#ff0000")
    assert chart.bars()[0].property("color").name() == "#ff0000"
