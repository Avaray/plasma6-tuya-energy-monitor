/*
    Icon on the panel / in the tray next to the clock: bar chart of the latest power readings.
    Scales to the panel orientation (horizontal / vertical) and the tray size.
*/
import QtQuick
import QtQuick.Layouts

import org.kde.kirigami as Kirigami

Item {
    id: compact

    property var powerValues: []
    property bool online: false
    property int barCount: 4
    property real maxPower: 0
    property bool colorizeBars: false
    property bool vertical: false

    signal clicked()

    readonly property int chartMargin: Math.max(
        1,
        Math.min(Kirigami.Units.smallSpacing, Math.floor(Math.min(width, height) * 0.1))
    )

    // True when the visible window holds at least one positive reading.
    // Before the first samples arrive (system start, fresh applet) — or when
    // the plug draws 0 W — the chart would be an empty icon, so a plain bolt
    // glyph is shown instead.
    readonly property bool hasBars: {
        const source = powerValues ? powerValues : []
        const visible = source.slice(-barCount)
        for (let i = 0; i < visible.length; ++i) {
            if (Number(visible[i]) > 0) {
                return true
            }
        }
        return false
    }

    Layout.minimumWidth: Kirigami.Units.iconSizes.small
    Layout.minimumHeight: Kirigami.Units.iconSizes.small
    Layout.preferredWidth: vertical
        ? -1
        : Math.max(Kirigami.Units.iconSizes.medium, Math.min(Kirigami.Units.gridUnit * 5, barCount * 4))
    Layout.preferredHeight: vertical
        ? Math.max(Kirigami.Units.iconSizes.medium, Kirigami.Units.iconSizes.large)
        : -1
    Layout.fillHeight: !vertical
    Layout.fillWidth: vertical

    // Placeholder until the first positive readings arrive: the plain
    // Material Symbols bolt glyph, colorized to the theme foreground like
    // the other monochrome system-tray icons.
    Kirigami.Icon {
        anchors.fill: parent
        visible: !compact.hasBars
        // Qt.resolvedUrl is required: a plain string would be looked up as a
        // theme icon name and never found, leaving the spot empty.
        source: Qt.resolvedUrl("../icons/bolt-boost.svg")
        fallback: "preferences-system-power"
        // Tinting only happens in mask mode: the glyph's alpha channel is
        // filled with `color`. Without isMask the SVG's own (black) fill is
        // used as-is. roundToIconSize would shrink the glyph to the nearest
        // theme icon size instead of filling the tray slot.
        isMask: true
        color: Kirigami.Theme.textColor
        roundToIconSize: false
        opacity: compact.online ? 1.0 : 0.35
    }

    BarChart {
        anchors.fill: parent
        anchors.margins: compact.chartMargin
        visible: compact.hasBars
        values: compact.powerValues
        barCount: compact.barCount
        maxPower: compact.maxPower
        colorizeByPercent: compact.colorizeBars
        // Dimmed when the backend does not respond.
        opacity: compact.online ? 1.0 : 0.35
    }

    MouseArea {
        anchors.fill: parent
        onClicked: compact.clicked()
    }
}
