/*
    Wykres słupkowy bez zależności od Plasmy (tylko QtQuick), dzięki czemu
    da się go testować poza Plasmą (widget/tests/).

    Zasady:
    - słupki rysują ostatnie `barCount` wartości; brakujące na początku są puste,
      więc wykres jest dosunięty do prawej,
    - najwyższy słupek z widocznego okna sięga pełnej wysokości, a zero to brak słupka,
    - wartości nieliczbowe i ujemne traktujemy jak zero.
*/
pragma ComponentBehavior: Bound

import QtQuick

Item {
    id: chart

    // Liczby >= 0 od najstarszej do najnowszej.
    property var values: []
    property int barCount: 12
    // Stała skala w watach (0 = automatycznie maksimum z widocznego okna).
    property real maxPower: 0
    // Jedyne miejsce, w którym ustalamy kolor słupków (jasna zieleń).
    property color barColor: "#6EE06E"

    // Wartości widocznego okna: zawsze dokładnie `barCount` liczb >= 0.
    readonly property var visibleValues: {
        const count = Math.max(1, barCount)
        const source = values ? values : []
        const offset = source.length - count
        const out = []
        for (let i = 0; i < count; ++i) {
            const raw = offset + i >= 0 ? Number(source[offset + i]) : NaN
            out.push(isFinite(raw) && raw > 0 ? raw : 0)
        }
        return out
    }

    readonly property real maxValue: {
        let max = 0
        for (const v of visibleValues) {
            if (v > max) max = v
        }
        return max
    }

    readonly property real scaleMax: maxPower > 0 ? maxPower : maxValue

    // Przy wąskim wykresie rezygnujemy z odstępów, żeby słupki nie znikły.
    readonly property real gap: visibleValues.length > 0 && width / visibleValues.length >= 3 ? 1 : 0
    readonly property real barWidth: visibleValues.length > 0
        ? Math.max(0, (width - gap * (visibleValues.length - 1)) / visibleValues.length)
        : 0

    Repeater {
        model: chart.visibleValues.length

        delegate: Rectangle {
            id: bar

            required property int index
            readonly property real value: chart.visibleValues[index]

            objectName: "bar" + index
            x: index * (chart.barWidth + chart.gap)
            width: chart.barWidth
            height: chart.scaleMax > 0 && value > 0
                ? Math.max(1, Math.min(chart.height, Math.round(value / chart.scaleMax * chart.height)))
                : 0
            y: chart.height - height
            color: chart.barColor
        }
    }
}
