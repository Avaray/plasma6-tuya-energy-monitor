/*
    Ikona na panelu / w zasobniku obok zegara: wykres słupkowy ostatnich odczytów mocy.
    Skaluje się do orientacji panelu (poziomy / pionowy) oraz rozmiaru zasobnika.
*/
import QtQuick
import QtQuick.Layouts

import org.kde.kirigami as Kirigami

Item {
    id: compact

    property var powerValues: []
    property bool online: false
    property int barCount: 12
    property real maxPower: 0
    property bool vertical: false

    signal clicked()

    readonly property int chartMargin: Math.max(
        1,
        Math.min(Kirigami.Units.smallSpacing, Math.floor(Math.min(width, height) * 0.1))
    )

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

    BarChart {
        anchors.fill: parent
        anchors.margins: compact.chartMargin
        values: compact.powerValues
        barCount: compact.barCount
        maxPower: compact.maxPower
        // Gdy backend nie odpowiada, wykres jest przygaszony.
        opacity: compact.online ? 1.0 : 0.35
    }

    MouseArea {
        anchors.fill: parent
        onClicked: compact.clicked()
    }
}
