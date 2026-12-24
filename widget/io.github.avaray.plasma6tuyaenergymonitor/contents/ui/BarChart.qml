/*
    Bar chart with no Plasma dependencies (QtQuick only), so it can be
    tested outside Plasma (widget/tests/).

    Rules:
    - bars draw the last `barCount` values; missing leading ones are empty,
      so the chart is right-aligned,
    - the tallest bar in the visible window reaches full height, and zero means no bar,
    - non-numeric and negative values are treated as zero.
*/
pragma ComponentBehavior: Bound

import QtQuick

Item {
    id: chart

    // Numbers >= 0 from oldest to newest.
    property var values: []
    property int barCount: 12
    // Fixed scale in watts (0 = automatic maximum from the visible window).
    property real maxPower: 0
    // The only place where we set the bar color (light green).
    property color barColor: "#6EE06E"
    // Percentage coloring: with a fixed scale (maxPower > 0) bars at >= 75%
    // of the scale turn warning yellow and >= 90% turn error red. Without a
    // fixed scale the percentages would be meaningless, so it stays off.
    property bool colorizeByPercent: false
    property color warningColor: "#E6C229"
    property color errorColor: "#EE5B5B"

    function colorForValue(v) {
        if (colorizeByPercent && maxPower > 0 && scaleMax > 0 && v > 0) {
            const percent = v / scaleMax * 100
            if (percent >= 90) {
                return errorColor
            }
            if (percent >= 75) {
                return warningColor
            }
        }
        return barColor
    }

    // Visible-window values: always exactly `barCount` numbers >= 0.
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

    // For a narrow chart we drop the gaps so the bars do not vanish.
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
            color: chart.colorForValue(value)
        }
    }
}
