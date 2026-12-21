/*
    Okno po kliknięciu w ikonę (PLAN.md, etapy 6-8):
    - wskaźnik stanu backendu i gniazdka (GET /health),
    - mini wykres mocy na żywo,
    - nawigacja po miesiącach i latach ograniczona do zakresu [firstMonth, dzisiaj],
    - lista dni z kWh (i Wh dla małych wartości) oraz kosztem,
    - widok roczny (12 miesięcy) do szybkiego wyboru miesiąca,
    - podsumowanie: suma kWh, koszt, średnia dzienna/miesięczna,
    - stany: ładowanie, brak danych, błąd z ponowieniem, offline.

    Zmiana ceny lub waluty w ustawieniach natychmiast przelicza wszystkie kwoty
    przez wiązania QML, bez zapytań do backendu.
*/
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as QQC2

import org.kde.plasma.plasmoid
import org.kde.kirigami as Kirigami

import "../code/history.js" as History

ColumnLayout {
    id: full

    property var powerValues: []
    property real latestPower: 0
    property bool hasReading: false
    property bool online: false
    property string errorText: ""
    property var health: null

    property var today: History.todayOf(new Date())
    property var firstMonth: null
    property string rangeStatus: "unknown"

    property string viewMode: "month"
    property int selectedYear: today.year
    property int selectedMonth: today.month

    property var monthData: null
    property string monthStatus: "unknown"
    property string monthError: ""

    property var yearData: null
    property string yearStatus: "unknown"
    property string yearError: ""

    signal refreshRequested()
    signal retryRequested()
    signal shiftMonthRequested(int delta)
    signal shiftYearRequested(int delta)
    signal selectMonthRequested(int year, int month)
    signal toggleViewModeRequested()

    readonly property real price: Plasmoid.configuration.pricePerKwh
    readonly property string currency: Plasmoid.configuration.currencySymbol
    readonly property var todayMonth: ({ year: today.year, month: today.month })

    readonly property bool isYearView: viewMode === "year"
    readonly property string activeStatus: isYearView ? yearStatus : monthStatus
    readonly property string activeError: isYearView ? yearError : monthError
    readonly property var activeData: isYearView ? yearData : monthData

    readonly property var dayRows: {
        if (!monthData || monthData.status !== "ok" || !Array.isArray(monthData.days)) {
            return []
        }
        return History.buildRows(selectedYear, selectedMonth, monthData.days, price, today)
    }

    readonly property var yearRows: {
        if (!yearData || yearData.status !== "ok" || !Array.isArray(yearData.months)) {
            return []
        }
        return History.buildYearRows(selectedYear, yearData.months, price, today)
    }

    readonly property var activeSummary: History.summarize(isYearView ? yearRows : dayRows, price)
    readonly property real peakKwh: activeSummary.peak && activeSummary.peak.kwh > 0
        ? activeSummary.peak.kwh
        : 0

    readonly property bool canPrevMonth: History.canShiftMonth(selectedYear, selectedMonth, -1, firstMonth, todayMonth)
    readonly property bool canNextMonth: History.canShiftMonth(selectedYear, selectedMonth, 1, firstMonth, todayMonth)
    readonly property bool canPrevYear: !firstMonth || (selectedYear - 1) >= firstMonth.year
    readonly property bool canNextYear: (selectedYear + 1) <= today.year

    readonly property bool deviceOnline: health ? health.device_online === true : online
    readonly property color statusColor: {
        if (!online) {
            return Kirigami.Theme.negativeTextColor
        }
        if (!deviceOnline || (health && health.last_error)) {
            return Kirigami.Theme.neutralTextColor
        }
        return "#49C949"
    }

    readonly property string statusText: {
        if (!online) {
            return errorText.length > 0 ? errorText : i18n("Backend offline")
        }
        if (!health) {
            return i18n("Sprawdzanie stanu…")
        }
        if (health.device_online === false) {
            return i18n("Gniazdko offline")
        }
        return i18n("Gniazdko online")
    }

    function formatTimestamp(ts) {
        if (!History.isNumber(ts)) {
            return i18n("brak")
        }
        const d = new Date(ts * 1000)
        const now = new Date()
        const hh = History.pad2(d.getHours())
        const mm = History.pad2(d.getMinutes())
        if (d.getFullYear() === now.getFullYear()
            && d.getMonth() === now.getMonth()
            && d.getDate() === now.getDate()) {
            return hh + ":" + mm
        }
        return History.pad2(d.getDate()) + "." + History.pad2(d.getMonth() + 1) + " " + hh + ":" + mm
    }

    Layout.minimumWidth: Math.min(Plasmoid.configuration.popupWidth, Kirigami.Units.gridUnit * 22)
    Layout.minimumHeight: Math.min(Plasmoid.configuration.popupHeight, Kirigami.Units.gridUnit * 24)
    Layout.preferredWidth: Plasmoid.configuration.popupWidth
    Layout.preferredHeight: Plasmoid.configuration.popupHeight
    spacing: Kirigami.Units.smallSpacing

    // ---- nagłówek: tytuł, aktualna moc, odśwież ------------------------------

    RowLayout {
        Layout.fillWidth: true
        spacing: Kirigami.Units.smallSpacing

        Kirigami.Heading {
            Layout.fillWidth: true
            level: 3
            text: i18n("Monitor energii")
        }

        QQC2.Label {
            visible: full.online && full.hasReading
            font.bold: true
            text: Math.round(full.latestPower) + "\u00a0W"
        }

        QQC2.ToolButton {
            icon.name: "view-refresh"
            onClicked: full.refreshRequested()
            QQC2.ToolTip.visible: hovered
            QQC2.ToolTip.text: i18n("Odśwież dane")
        }
    }

    // ---- wskaźnik stanu z /health --------------------------------------------

    Rectangle {
        Layout.fillWidth: true
        implicitHeight: statusLayout.implicitHeight + Kirigami.Units.smallSpacing * 2
        radius: Kirigami.Units.smallSpacing
        color: Qt.rgba(full.statusColor.r, full.statusColor.g, full.statusColor.b, 0.12)
        border.color: Qt.rgba(full.statusColor.r, full.statusColor.g, full.statusColor.b, 0.35)
        border.width: 1

        ColumnLayout {
            id: statusLayout
            anchors.fill: parent
            anchors.margins: Kirigami.Units.smallSpacing
            spacing: 2

            RowLayout {
                Layout.fillWidth: true
                spacing: Kirigami.Units.smallSpacing

                Rectangle {
                    width: 8
                    height: 8
                    radius: 4
                    color: full.statusColor
                }

                QQC2.Label {
                    Layout.fillWidth: true
                    font.pointSize: Kirigami.Theme.smallFont.pointSize
                    font.bold: true
                    elide: Text.ElideRight
                    text: full.statusText
                }

                QQC2.Label {
                    visible: full.online && full.health !== null
                    font.pointSize: Kirigami.Theme.smallFont.pointSize
                    opacity: 0.75
                    text: i18n("live: %1 · chmura: %2",
                               full.formatTimestamp(full.health ? full.health.last_live_at : null),
                               full.formatTimestamp(full.health ? full.health.last_cloud_sync_at : null))
                }
            }

            QQC2.Label {
                Layout.fillWidth: true
                visible: full.online && full.health !== null && full.health.last_error !== null && full.health.last_error.length > 0
                font.pointSize: Kirigami.Theme.smallFont.pointSize
                color: Kirigami.Theme.negativeTextColor
                wrapMode: Text.Wrap
                maximumLineCount: 2
                elide: Text.ElideRight
                text: full.health && full.health.last_error ? full.health.last_error : ""
            }
        }
    }

    // ---- wykres mocy na żywo -------------------------------------------------

    BarChart {
        id: liveChart
        Layout.fillWidth: true
        Layout.preferredHeight: Kirigami.Units.gridUnit * 3.5
        values: full.powerValues
        barCount: Plasmoid.configuration.barCount
        maxPower: Plasmoid.configuration.maxPowerW
        opacity: full.online && full.deviceOnline ? 1.0 : 0.35
    }

    Kirigami.Separator {
        Layout.fillWidth: true
    }

    // ---- nawigacja: rok / miesiąc --------------------------------------------

    RowLayout {
        Layout.fillWidth: true
        spacing: 2

        QQC2.ToolButton {
            icon.name: "go-first"
            visible: !full.isYearView
            enabled: full.canPrevYear
            onClicked: full.shiftYearRequested(-1)
            QQC2.ToolTip.visible: hovered
            QQC2.ToolTip.text: i18n("Poprzedni rok")
        }

        QQC2.ToolButton {
            icon.name: "go-previous"
            enabled: full.isYearView ? full.canPrevYear : full.canPrevMonth
            onClicked: {
                if (full.isYearView) {
                    full.shiftYearRequested(-1)
                } else {
                    full.shiftMonthRequested(-1)
                }
            }
            QQC2.ToolTip.visible: hovered
            QQC2.ToolTip.text: full.isYearView ? i18n("Poprzedni rok") : i18n("Poprzedni miesiąc")
        }

        QQC2.ToolButton {
            Layout.fillWidth: true
            font.bold: true
            text: full.isYearView
                ? String(full.selectedYear)
                : History.monthTitle(full.selectedYear, full.selectedMonth)
            onClicked: full.toggleViewModeRequested()
            QQC2.ToolTip.visible: hovered
            QQC2.ToolTip.text: full.isYearView
                ? i18n("Wróć do widoku miesiąca")
                : i18n("Pokaż wszystkie miesiące w roku")
        }

        QQC2.ToolButton {
            icon.name: "go-next"
            enabled: full.isYearView ? full.canNextYear : full.canNextMonth
            onClicked: {
                if (full.isYearView) {
                    full.shiftYearRequested(1)
                } else {
                    full.shiftMonthRequested(1)
                }
            }
            QQC2.ToolTip.visible: hovered
            QQC2.ToolTip.text: full.isYearView ? i18n("Następny rok") : i18n("Następny miesiąc")
        }

        QQC2.ToolButton {
            icon.name: "go-last"
            visible: !full.isYearView
            enabled: full.canNextYear
            onClicked: full.shiftYearRequested(1)
            QQC2.ToolTip.visible: hovered
            QQC2.ToolTip.text: i18n("Następny rok")
        }
    }

    // ---- podsumowanie okresu -------------------------------------------------

    ColumnLayout {
        Layout.fillWidth: true
        visible: full.online && full.activeStatus === "ok"
        spacing: 2

        RowLayout {
            Layout.fillWidth: true

            QQC2.Label {
                Layout.fillWidth: true
                font.bold: true
                text: full.activeSummary.totalKwh !== null
                    ? i18n("Suma: %1", History.formatKwh(full.activeSummary.totalKwh))
                    : i18n("Suma: brak danych")
            }

            QQC2.Label {
                font.bold: true
                color: Kirigami.Theme.highlightColor
                text: History.formatMoney(full.activeSummary.totalCost, full.currency)
            }
        }

        RowLayout {
            Layout.fillWidth: true

            QQC2.Label {
                Layout.fillWidth: true
                font.pointSize: Kirigami.Theme.smallFont.pointSize
                opacity: 0.75
                text: {
                    if (full.activeSummary.averageKwh === null) {
                        return i18n("Brak odczytów w tym okresie")
                    }
                    const avgLabel = full.isYearView ? i18n("Śr./mies.") : i18n("Śr./dzień")
                    let line = avgLabel + ": " + History.formatKwh(full.activeSummary.averageKwh)
                    if (full.activeSummary.missing > 0) {
                        line += " · " + i18n("brak: %1", full.activeSummary.missing)
                    }
                    return line
                }
            }

            QQC2.Label {
                font.pointSize: Kirigami.Theme.smallFont.pointSize
                opacity: 0.75
                text: i18n("%1 %2/kWh",
                           Number(full.price).toLocaleString(Qt.locale(), "f", 2),
                           full.currency)
            }
        }
    }

    Kirigami.Separator {
        Layout.fillWidth: true
    }

    // ---- główna zawartość: lista dni / lista miesięcy / stany ----------------

    Item {
        Layout.fillWidth: true
        Layout.fillHeight: true

        // Offline
        Kirigami.PlaceholderMessage {
            anchors.centerIn: parent
            width: parent.width - Kirigami.Units.largeSpacing * 2
            visible: !full.online
            icon.name: "network-disconnect"
            text: i18n("Brak połączenia z backendem")
            explanation: full.errorText
            helpfulAction: Kirigami.Action {
                text: i18n("Spróbuj ponownie")
                icon.name: "view-refresh"
                onTriggered: full.refreshRequested()
            }
        }

        // Ładowanie
        ColumnLayout {
            anchors.centerIn: parent
            visible: full.online && (full.activeStatus === "loading" || full.activeStatus === "unknown")
            spacing: Kirigami.Units.smallSpacing

            QQC2.BusyIndicator {
                Layout.alignment: Qt.AlignHCenter
                running: parent.visible
            }

            QQC2.Label {
                Layout.alignment: Qt.AlignHCenter
                opacity: 0.75
                text: i18n("Pobieranie danych z chmury…")
            }
        }

        // Błąd
        Kirigami.PlaceholderMessage {
            anchors.centerIn: parent
            width: parent.width - Kirigami.Units.largeSpacing * 2
            visible: full.online && full.activeStatus === "error"
            icon.name: "dialog-error"
            text: i18n("Nie udało się pobrać danych")
            explanation: full.activeError
            helpfulAction: Kirigami.Action {
                text: i18n("Spróbuj ponownie")
                icon.name: "view-refresh"
                onTriggered: full.retryRequested()
            }
        }

        // Pusty okres (brak żadnych danych w miesiącu/roku)
        Kirigami.PlaceholderMessage {
            anchors.centerIn: parent
            width: parent.width - Kirigami.Units.largeSpacing * 2
            visible: full.online && full.activeStatus === "ok" && full.activeSummary.count === 0 && !full.isYearView
            icon.name: "view-calendar-month"
            text: i18n("Brak danych dla tego miesiąca")
            explanation: full.firstMonth
                ? i18n("Dane dostępne od: %1", History.monthTitle(full.firstMonth.year, full.firstMonth.month))
                : ""
        }

        // Widok miesiąca: lista dni
        QQC2.ScrollView {
            anchors.fill: parent
            visible: full.online && full.activeStatus === "ok" && !full.isYearView && full.activeSummary.count > 0
            clip: true
            QQC2.ScrollBar.horizontal.policy: QQC2.ScrollBar.AlwaysOff

            ListView {
                id: dayList
                model: full.dayRows
                spacing: 1

                delegate: Rectangle {
                    required property var modelData
                    required property int index

                    width: dayList.width
                    height: Kirigami.Units.gridUnit * 1.7
                    color: modelData.isToday
                        ? Qt.rgba(Kirigami.Theme.highlightColor.r,
                                  Kirigami.Theme.highlightColor.g,
                                  Kirigami.Theme.highlightColor.b, 0.14)
                        : (index % 2 === 1
                            ? Qt.rgba(Kirigami.Theme.textColor.r,
                                      Kirigami.Theme.textColor.g,
                                      Kirigami.Theme.textColor.b, 0.04)
                            : "transparent")
                    opacity: modelData.hasData ? 1.0 : 0.6

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: Kirigami.Units.smallSpacing
                        anchors.rightMargin: Kirigami.Units.smallSpacing
                        spacing: Kirigami.Units.smallSpacing

                        QQC2.Label {
                            Layout.preferredWidth: Kirigami.Units.gridUnit * 1.4
                            horizontalAlignment: Text.AlignRight
                            font.bold: modelData.isToday
                            text: History.pad2(modelData.day)
                        }

                        QQC2.Label {
                            Layout.preferredWidth: Kirigami.Units.gridUnit * 1.5
                            font.pointSize: Kirigami.Theme.smallFont.pointSize
                            opacity: 0.7
                            text: modelData.weekday
                        }

                        // Pasek proporcjonalny względem największego dnia miesiąca.
                        Item {
                            Layout.fillWidth: true
                            Layout.minimumWidth: Kirigami.Units.gridUnit * 2
                            implicitHeight: 6

                            Rectangle {
                                anchors.left: parent.left
                                anchors.verticalCenter: parent.verticalCenter
                                width: modelData.hasData && full.peakKwh > 0
                                    ? Math.max(2, Math.round(modelData.kwh / full.peakKwh * parent.width))
                                    : 0
                                height: parent.height
                                radius: 2
                                color: liveChart.barColor
                            }
                        }

                        QQC2.Label {
                            Layout.preferredWidth: Kirigami.Units.gridUnit * 5.8
                            horizontalAlignment: Text.AlignRight
                            font.pointSize: Kirigami.Theme.smallFont.pointSize
                            text: History.formatKwh(modelData.kwh)
                        }

                        QQC2.Label {
                            Layout.preferredWidth: Kirigami.Units.gridUnit * 3.8
                            horizontalAlignment: Text.AlignRight
                            font.bold: modelData.hasData
                            text: History.formatMoney(modelData.cost, full.currency)
                        }
                    }
                }
            }
        }

        // Widok roku: 12 miesięcy do wyboru
        QQC2.ScrollView {
            anchors.fill: parent
            visible: full.online && full.activeStatus === "ok" && full.isYearView
            clip: true
            QQC2.ScrollBar.horizontal.policy: QQC2.ScrollBar.AlwaysOff

            ListView {
                id: yearList
                model: full.yearRows
                spacing: 1

                delegate: QQC2.ItemDelegate {
                    required property var modelData
                    required property int index

                    width: yearList.width
                    height: Kirigami.Units.gridUnit * 2.0
                    enabled: !modelData.isFuture
                    highlighted: modelData.isCurrent
                    opacity: modelData.isFuture ? 0.45 : (modelData.hasData ? 1.0 : 0.7)
                    onClicked: full.selectMonthRequested(full.selectedYear, modelData.month)

                    contentItem: RowLayout {
                        spacing: Kirigami.Units.smallSpacing

                        QQC2.Label {
                            Layout.preferredWidth: Kirigami.Units.gridUnit * 5.5
                            font.bold: modelData.isCurrent
                            text: modelData.name
                        }

                        Item {
                            Layout.fillWidth: true
                            Layout.minimumWidth: Kirigami.Units.gridUnit * 2
                            implicitHeight: 6

                            Rectangle {
                                anchors.left: parent.left
                                anchors.verticalCenter: parent.verticalCenter
                                width: modelData.hasData && full.peakKwh > 0
                                    ? Math.max(2, Math.round(modelData.kwh / full.peakKwh * parent.width))
                                    : 0
                                height: parent.height
                                radius: 2
                                color: liveChart.barColor
                            }
                        }

                        QQC2.Label {
                            Layout.preferredWidth: Kirigami.Units.gridUnit * 5.5
                            horizontalAlignment: Text.AlignRight
                            font.pointSize: Kirigami.Theme.smallFont.pointSize
                            text: modelData.isFuture ? "—" : History.formatKwh(modelData.kwh)
                        }

                        QQC2.Label {
                            Layout.preferredWidth: Kirigami.Units.gridUnit * 4.2
                            horizontalAlignment: Text.AlignRight
                            font.bold: modelData.hasData
                            text: History.formatMoney(modelData.cost, full.currency)
                        }
                    }
                }
            }
        }
    }

    // ---- stopka: zakres danych i czas pobrania -------------------------------

    RowLayout {
        Layout.fillWidth: true
        visible: full.online

        QQC2.Label {
            Layout.fillWidth: true
            font.pointSize: Kirigami.Theme.smallFont.pointSize
            opacity: 0.65
            elide: Text.ElideRight
            text: {
                if (full.rangeStatus === "ok") {
                    return full.firstMonth
                        ? i18n("Dane od: %1", History.monthTitle(full.firstMonth.year, full.firstMonth.month))
                        : i18n("Brak zapisanych danych")
                }
                if (full.rangeStatus === "error") {
                    return i18n("Nie udało się ustalić zakresu")
                }
                return i18n("Ustalanie zakresu…")
            }
        }

        QQC2.Label {
            visible: full.activeStatus === "ok" && full.activeData && History.isNumber(full.activeData.fetched_at)
            font.pointSize: Kirigami.Theme.smallFont.pointSize
            opacity: 0.65
            text: i18n("pobrano: %1",
                       full.formatTimestamp(full.activeData ? full.activeData.fetched_at : null))
        }
    }
}
