/*
    Window shown after clicking the icon (docs/PROJECT.md, stages 6-8):
    - backend and socket status indicator (GET /health),
    - mini live power chart,
    - month/year navigation limited to [firstMonth, today],
    - day list with kWh (and Wh for small values) and cost,
    - year view (12 months) for quick month picking,
    - summary: total kWh, cost, daily/monthly average,
    - states: loading, no data, error with retry, offline.

    Changing the price or currency in settings immediately recalculates all amounts
    through QML bindings, with no backend queries.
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
    // Effective fixed chart scale (peak or configured; 0 = auto).
    property real effectiveMaxPower: 0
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

    property string selectedDay: ""
    property var dayData: null
    property string dayStatus: "unknown"
    property string dayError: ""

    signal refreshRequested()
    signal retryRequested()
    signal shiftMonthRequested(int delta)
    signal shiftYearRequested(int delta)
    signal shiftDayRequested(int delta)
    signal selectMonthRequested(int year, int month)
    signal toggleViewModeRequested()
    signal openDayRequested(string iso)
    signal backToMonthRequested()
    signal openSettingsRequested()
    signal browseHistoryRequested()

    // False when the backend reports an incomplete setup (first run): the
    // popup then offers the settings instead of connection errors.
    property bool configured: true
    // Today's live-power aggregates (avg/max) from GET /power-stats.
    property var powerStats: null
    // Percentage coloring of the popup live chart (settings scope).
    property bool popupBarColoring: false
    // True when the backend cache already holds some history (firstMonth set).
    property bool hasHistory: false
    // True after the user picks "Browse history" on an offline/first-run
    // screen: cached periods are shown even while the plug is offline.
    property bool historyMode: false

    readonly property real price: Plasmoid.configuration.pricePerKwh
    readonly property string currency: Plasmoid.configuration.currencySymbol
    readonly property string language: Plasmoid.configuration.language
    // Popup live-chart bars (independent of the tray icon count); an
    // unsupported stored value falls back to 12.
    readonly property int liveBarCount: History.normalizeLiveBarCount(Plasmoid.configuration.liveBarCount)

    Component.onCompleted: History.LANGUAGE = full.language

    Connections {
        target: Plasmoid.configuration
        function onLanguageChanged() { History.LANGUAGE = full.language }
    }

    // Opening the popup always lands at the bottom of the history list (the
    // most recent entries). If the data is still loading, the pending scroll
    // is retried when the rows arrive; it is cleared once the data is shown.
    property bool scrollToEndPending: false

    onVisibleChanged: {
        if (visible) {
            scrollToEndPending = true
            Qt.callLater(full.scrollActiveListToEnd)
        }
    }
    onDayRowsChanged: {
        if (scrollToEndPending) {
            Qt.callLater(full.scrollActiveListToEnd)
        }
    }
    onYearRowsChanged: {
        if (scrollToEndPending) {
            Qt.callLater(full.scrollActiveListToEnd)
        }
    }

    function scrollActiveListToEnd() {
        const list = full.isYearView ? yearList : dayList
        if (list.contentHeight > list.height) {
            list.positionViewAtEnd()
        }
        if (full.activeStatus === "ok") {
            full.scrollToEndPending = false
        }
    }
    readonly property var todayMonth: ({ year: today.year, month: today.month })

    readonly property bool isYearView: viewMode === "year"
    readonly property bool isDayView: viewMode === "day"
    // History content is shown when online, or in explicit offline-history mode.
    readonly property bool showContent: online || historyMode
    readonly property string activeStatus: isDayView ? dayStatus : (isYearView ? yearStatus : monthStatus)
    readonly property string activeError: isDayView ? dayError : (isYearView ? yearError : monthError)
    readonly property var activeData: isDayView ? dayData : (isYearView ? yearData : monthData)

    readonly property var hourRows: {
        if (!dayData || dayData.status !== "ok" || !Array.isArray(dayData.hours)) {
            return []
        }
        var rows = History.buildHourRows(dayData.hours, price)
        if (full.selectedDay === full.todayIso) {
            // Hours that have not happened yet are not "missing data".
            var currentHour = new Date().getHours()
            for (var i = 0; i < rows.length; ++i) {
                if (rows[i].hour > currentHour) {
                    rows[i].isFuture = true
                }
            }
        }
        return rows
    }
    readonly property var hourValues: hourRows.map(row => row.kwh)

    readonly property string todayIso: History.isoDate(today.year, today.month, today.day)
    readonly property string minDayIso: firstMonth ? History.isoDate(firstMonth.year, firstMonth.month, 1) : null
    readonly property bool canPrevDay: selectedDay.length > 0 && History.canShiftDay(selectedDay, -1, minDayIso, todayIso)
    readonly property bool canNextDay: selectedDay.length > 0 && History.canShiftDay(selectedDay, 1, minDayIso, todayIso)
    readonly property string selectedDayTitle: {
        const parts = selectedDay.split("-")
        if (parts.length !== 3) {
            return selectedDay
        }
        const y = Number(parts[0])
        const m = Number(parts[1])
        const d = Number(parts[2])
        return History.weekdayName(y, m, d, full.language) + " " + d + " " + History.monthName(m, full.language) + " " + y
    }

    readonly property var dayRows: {
        if (!monthData || monthData.status !== "ok" || !Array.isArray(monthData.days)) {
            return []
        }
        return History.buildRows(selectedYear, selectedMonth, monthData.days, price, today, full.language)
    }

    readonly property var yearRows: {
        if (!yearData || yearData.status !== "ok" || !Array.isArray(yearData.months)) {
            return []
        }
        return History.buildYearRows(selectedYear, yearData.months, price, today, full.language)
    }

    readonly property var activeSummary: History.summarize(isDayView ? hourRows : (isYearView ? yearRows : dayRows), price)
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
            return errorText.length > 0 ? errorText : History.tr(full.language, "Backend offline")
        }
        if (!health) {
            return History.tr(full.language, "Checking status…")
        }
        if (health.device_online === false) {
            return History.tr(full.language, "Socket offline")
        }
        return History.tr(full.language, "Socket online")
    }

    function formatTimestamp(ts) {
        if (!History.isNumber(ts)) {
            return History.tr(full.language, "none")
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

    // No configured popup size: Plasma remembers the manually resized popup.
    Layout.minimumWidth: Kirigami.Units.gridUnit * 22
    Layout.minimumHeight: Kirigami.Units.gridUnit * 24
    spacing: Kirigami.Units.smallSpacing

    // ---- header: title, current power, refresh ------------------------------

    RowLayout {
        Layout.fillWidth: true
        spacing: Kirigami.Units.smallSpacing

        Kirigami.Heading {
            Layout.fillWidth: true
            level: 3
            text: History.tr(full.language, "Energy Monitor")
        }

        QQC2.Label {
            visible: full.online && full.hasReading
            font.bold: true
            text: Math.round(full.latestPower) + "\u00a0W"
        }

        QQC2.Label {
            visible: full.online && full.powerStats && full.powerStats.samples > 0
            font.pointSize: Kirigami.Theme.smallFont.pointSize
            opacity: 0.75
            text: "(" + History.tr(full.language, "avg %1 W · max %2 W",
                                   Math.round(full.powerStats ? full.powerStats.avg_w : 0),
                                   Math.round(full.powerStats ? full.powerStats.max_w : 0)) + ")"
        }

        QQC2.ToolButton {
            icon.name: "view-refresh"
            onClicked: full.refreshRequested()
            QQC2.ToolTip.visible: hovered
            QQC2.ToolTip.text: History.tr(full.language, "Refresh data")
        }
    }

    // ---- status indicator from /health --------------------------------------------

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
                    text: History.tr(full.language, "live: %1 · cloud: %2",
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

    // ---- live power chart -------------------------------------------------

    BarChart {
        id: liveChart
        Layout.fillWidth: true
        Layout.preferredHeight: Kirigami.Units.gridUnit * 3.5
        values: full.powerValues
        barCount: full.liveBarCount
        maxPower: full.effectiveMaxPower
        colorizeByPercent: full.popupBarColoring
        opacity: full.online && full.deviceOnline ? 1.0 : 0.35
    }

    Kirigami.Separator {
        Layout.fillWidth: true
    }

    // ---- navigation: year / month --------------------------------------------

    RowLayout {
        Layout.fillWidth: true
        spacing: 2

        QQC2.ToolButton {
            icon.name: "go-first"
            visible: !full.isYearView && !full.isDayView
            enabled: full.canPrevYear
            onClicked: full.shiftYearRequested(-1)
            QQC2.ToolTip.visible: hovered
            QQC2.ToolTip.text: History.tr(full.language, "Previous year")
        }

        QQC2.ToolButton {
            icon.name: "go-previous"
            enabled: full.isDayView ? full.canPrevDay : (full.isYearView ? full.canPrevYear : full.canPrevMonth)
            onClicked: {
                if (full.isDayView) {
                    full.shiftDayRequested(-1)
                } else if (full.isYearView) {
                    full.shiftYearRequested(-1)
                } else {
                    full.shiftMonthRequested(-1)
                }
            }
            QQC2.ToolTip.visible: hovered
            QQC2.ToolTip.text: full.isDayView
                ? History.tr(full.language, "Previous day")
                : (full.isYearView ? History.tr(full.language, "Previous year") : History.tr(full.language, "Previous month"))
        }

        QQC2.ToolButton {
            Layout.fillWidth: true
            font.bold: true
            text: full.isDayView
                ? full.selectedDayTitle
                : (full.isYearView
                    ? String(full.selectedYear)
                    : History.monthTitle(full.selectedYear, full.selectedMonth, full.language))
            onClicked: full.isDayView ? full.backToMonthRequested() : full.toggleViewModeRequested()
            QQC2.ToolTip.visible: hovered
            QQC2.ToolTip.text: (full.isDayView || full.isYearView)
                ? History.tr(full.language, "Back to month view")
                : History.tr(full.language, "Show all months in the year")
        }

        QQC2.ToolButton {
            icon.name: "go-next"
            enabled: full.isDayView ? full.canNextDay : (full.isYearView ? full.canNextYear : full.canNextMonth)
            onClicked: {
                if (full.isDayView) {
                    full.shiftDayRequested(1)
                } else if (full.isYearView) {
                    full.shiftYearRequested(1)
                } else {
                    full.shiftMonthRequested(1)
                }
            }
            QQC2.ToolTip.visible: hovered
            QQC2.ToolTip.text: full.isDayView
                ? History.tr(full.language, "Next day")
                : (full.isYearView ? History.tr(full.language, "Next year") : History.tr(full.language, "Next month"))
        }

        QQC2.ToolButton {
            icon.name: "go-last"
            visible: !full.isYearView && !full.isDayView
            enabled: full.canNextYear
            onClicked: full.shiftYearRequested(1)
            QQC2.ToolTip.visible: hovered
            QQC2.ToolTip.text: History.tr(full.language, "Next year")
        }
    }

    // ---- period summary -------------------------------------------------

    ColumnLayout {
        Layout.fillWidth: true
        visible: full.showContent && full.activeStatus === "ok"
        spacing: 2

        RowLayout {
            Layout.fillWidth: true

            QQC2.Label {
                Layout.fillWidth: true
                font.bold: true
                text: full.activeSummary.totalKwh !== null
                    ? History.tr(full.language, "Total: %1", History.formatKwh(full.activeSummary.totalKwh, full.language))
                    : History.tr(full.language, "Total: no data")
            }

            QQC2.Label {
                font.bold: true
                color: Kirigami.Theme.highlightColor
                text: History.formatMoney(full.activeSummary.totalCost, full.currency, full.language)
            }
        }

        RowLayout {
            Layout.fillWidth: true

            QQC2.Label {
                Layout.fillWidth: true
                font.pointSize: Kirigami.Theme.smallFont.pointSize
                opacity: 0.75
                // Wrap instead of clipping: for today the line is the
                // longest (average + max + missing) and used to overflow.
                wrapMode: Text.WordWrap
                text: {
                    if (full.activeSummary.averageKwh === null) {
                        return History.tr(full.language, "No readings in this period")
                    }
                    const avgLabel = full.isDayView ? History.tr(full.language, "Avg/hour") : (full.isYearView ? History.tr(full.language, "Avg/month") : History.tr(full.language, "Avg/day"))
                    let line = avgLabel + ": " + History.formatKwh(full.activeSummary.averageKwh, full.language)
                    if (full.isDayView && full.activeSummary.peak) {
                        line += " · " + History.tr(full.language, "Max: %1 (%2)",
                                                     History.formatKwh(full.activeSummary.peak.kwh, full.language),
                                                     full.activeSummary.peak.label)
                    }
                    if (full.activeSummary.missing > 0) {
                        line += " · " + History.tr(full.language, "missing: %1", full.activeSummary.missing)
                    }
                    return line
                }
            }

            QQC2.Label {
                font.pointSize: Kirigami.Theme.smallFont.pointSize
                opacity: 0.75
                text: History.tr(full.language, "%1 %2/kWh",
                           Number(full.price).toLocaleString(Qt.locale(), "f", 2),
                           full.currency)
            }
        }
    }

    Kirigami.Separator {
        Layout.fillWidth: true
    }

    // ---- main content: day list / month list / states ----------------

    Item {
        Layout.fillWidth: true
        Layout.fillHeight: true

        // Offline (configured, but the backend/plug cannot be reached).
        // "Browse history" is offered next to "Try again" whenever the
        // backend cache already holds some periods.
        ColumnLayout {
            anchors.centerIn: parent
            width: parent.width - Kirigami.Units.largeSpacing * 2
            visible: !full.showContent && full.configured
            spacing: Kirigami.Units.smallSpacing

            Kirigami.PlaceholderMessage {
                Layout.fillWidth: true
                icon.name: "network-disconnect"
                text: History.tr(full.language, "No connection to backend")
                explanation: full.errorText
            }

            RowLayout {
                Layout.alignment: Qt.AlignHCenter
                spacing: Kirigami.Units.smallSpacing

                QQC2.Button {
                    text: History.tr(full.language, "Try again")
                    icon.name: "view-refresh"
                    onClicked: full.refreshRequested()
                }

                QQC2.Button {
                    visible: full.hasHistory
                    text: History.tr(full.language, "Browse history")
                    icon.name: "view-calendar-month"
                    onClicked: full.browseHistoryRequested()
                }
            }
        }

        // First run: nothing configured yet. Retrying a connection is
        // pointless — guide the user to the settings page instead (cached
        // history, if any, remains browsable next to it).
        ColumnLayout {
            anchors.centerIn: parent
            width: parent.width - Kirigami.Units.largeSpacing * 2
            visible: !full.showContent && !full.configured
            spacing: Kirigami.Units.smallSpacing

            Kirigami.PlaceholderMessage {
                Layout.fillWidth: true
                icon.name: "configure"
                text: History.tr(full.language, "Widget not configured yet")
                explanation: History.tr(full.language, "Set the plug address, device id, login and password in the settings to start measuring energy consumption.")
            }

            RowLayout {
                Layout.alignment: Qt.AlignHCenter
                spacing: Kirigami.Units.smallSpacing

                QQC2.Button {
                    text: History.tr(full.language, "Open settings")
                    icon.name: "configure"
                    onClicked: full.openSettingsRequested()
                }

                QQC2.Button {
                    visible: full.hasHistory
                    text: History.tr(full.language, "Browse history")
                    icon.name: "view-calendar-month"
                    onClicked: full.browseHistoryRequested()
                }
            }
        }

        // Loading
        ColumnLayout {
            anchors.centerIn: parent
            visible: full.showContent && (full.activeStatus === "loading" || full.activeStatus === "unknown")
            spacing: Kirigami.Units.smallSpacing

            QQC2.BusyIndicator {
                Layout.alignment: Qt.AlignHCenter
                running: parent.visible
            }

            QQC2.Label {
                Layout.alignment: Qt.AlignHCenter
                opacity: 0.75
                text: History.tr(full.language, "Fetching data from the cloud…")
            }
        }

        // Error
        Kirigami.PlaceholderMessage {
            anchors.centerIn: parent
            width: parent.width - Kirigami.Units.largeSpacing * 2
            visible: full.showContent && full.activeStatus === "error"
            icon.name: "dialog-error"
            text: History.tr(full.language, "Failed to fetch data")
            explanation: full.activeError
            helpfulAction: Kirigami.Action {
                text: History.tr(full.language, "Try again")
                icon.name: "view-refresh"
                onTriggered: full.retryRequested()
            }
        }

        // Empty period (no data at all in the month/year)
        Kirigami.PlaceholderMessage {
            anchors.centerIn: parent
            width: parent.width - Kirigami.Units.largeSpacing * 2
            visible: full.showContent && full.activeStatus === "ok" && full.activeSummary.count === 0 && !full.isYearView && !full.isDayView
            icon.name: "view-calendar-month"
            text: History.tr(full.language, "No data for this month")
            explanation: full.firstMonth
                ? History.tr(full.language, "Data available from: %1", History.monthTitle(full.firstMonth.year, full.firstMonth.month, full.language))
                : ""
        }

        // Day view without any hourly data
        Kirigami.PlaceholderMessage {
            anchors.centerIn: parent
            width: parent.width - Kirigami.Units.largeSpacing * 2
            visible: full.showContent && full.isDayView && full.activeStatus === "ok" && full.activeSummary.count === 0
            icon.name: "view-calendar-month"
            text: History.tr(full.language, "No hourly data for this day")
        }

        // Day view: hourly bar chart + hour list
        ColumnLayout {
            anchors.fill: parent
            visible: full.showContent && full.isDayView && full.activeStatus === "ok" && full.activeSummary.count > 0
            spacing: Kirigami.Units.smallSpacing

            BarChart {
                id: hourChart
                Layout.fillWidth: true
                Layout.preferredHeight: Kirigami.Units.gridUnit * 4
                values: full.hourValues
                barCount: 24
                maxPower: 0
                barColor: liveChart.barColor
            }

            RowLayout {
                Layout.fillWidth: true

                QQC2.Label {
                    font.pointSize: Kirigami.Theme.smallFont.pointSize
                    opacity: 0.7
                    text: "00:00"
                }
                Item { Layout.fillWidth: true }
                QQC2.Label {
                    font.pointSize: Kirigami.Theme.smallFont.pointSize
                    opacity: 0.7
                    text: "06:00"
                }
                Item { Layout.fillWidth: true }
                QQC2.Label {
                    font.pointSize: Kirigami.Theme.smallFont.pointSize
                    opacity: 0.7
                    text: "12:00"
                }
                Item { Layout.fillWidth: true }
                QQC2.Label {
                    font.pointSize: Kirigami.Theme.smallFont.pointSize
                    opacity: 0.7
                    text: "18:00"
                }
                Item { Layout.fillWidth: true }
                QQC2.Label {
                    font.pointSize: Kirigami.Theme.smallFont.pointSize
                    opacity: 0.7
                    text: "24:00"
                }
            }

            QQC2.ScrollView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                QQC2.ScrollBar.horizontal.policy: QQC2.ScrollBar.AlwaysOff

                ListView {
                    id: hourList
                    model: full.hourRows
                    spacing: 1

                    delegate: Rectangle {
                        required property var modelData
                        required property int index

                        width: hourList.width
                        height: Kirigami.Units.gridUnit * 1.7
                        color: index % 2 === 1
                            ? Qt.rgba(Kirigami.Theme.textColor.r,
                                      Kirigami.Theme.textColor.g,
                                      Kirigami.Theme.textColor.b, 0.04)
                            : "transparent"
                        opacity: modelData.hasData ? 1.0 : 0.6

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: Kirigami.Units.smallSpacing
                            anchors.rightMargin: Kirigami.Units.smallSpacing
                            spacing: Kirigami.Units.smallSpacing

                            QQC2.Label {
                                Layout.preferredWidth: Kirigami.Units.gridUnit * 2.2
                                horizontalAlignment: Text.AlignRight
                                font.bold: full.activeSummary.peak && full.activeSummary.peak.hour === modelData.hour
                                text: modelData.label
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
                                Layout.preferredWidth: Kirigami.Units.gridUnit * 5.8
                                horizontalAlignment: Text.AlignRight
                                font.pointSize: Kirigami.Theme.smallFont.pointSize
                                text: History.formatKwh(modelData.kwh, full.language)
                            }

                            QQC2.Label {
                                Layout.preferredWidth: Kirigami.Units.gridUnit * 3.8
                                horizontalAlignment: Text.AlignRight
                                font.bold: modelData.hasData
                                text: History.formatMoney(modelData.cost, full.currency, full.language)
                            }
                        }
                    }
                }
            }
        }

        // Month view: day list
        QQC2.ScrollView {
            anchors.fill: parent
            visible: full.showContent && full.activeStatus === "ok" && !full.isYearView && !full.isDayView && full.activeSummary.count > 0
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

                        // Bar proportional to the largest day of the month.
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
                            text: History.formatKwh(modelData.kwh, full.language)
                        }

                        QQC2.Label {
                            Layout.preferredWidth: Kirigami.Units.gridUnit * 3.8
                            horizontalAlignment: Text.AlignRight
                            font.bold: modelData.hasData
                            text: History.formatMoney(modelData.cost, full.currency, full.language)
                        }

                        QQC2.Label {
                            Layout.preferredWidth: Kirigami.Units.gridUnit * 0.9
                            horizontalAlignment: Text.AlignHCenter
                            visible: modelData.hasData
                            opacity: 0.55
                            text: "›"
                        }
                    }

                    // A day with data opens its hourly breakdown.
                    MouseArea {
                        id: dayRowMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        enabled: modelData.hasData
                        cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                        onClicked: full.openDayRequested(modelData.date)
                        QQC2.ToolTip.visible: containsMouse && modelData.hasData
                        QQC2.ToolTip.text: History.tr(full.language, "Show hourly breakdown")
                    }
                }
            }
        }

        // Year view: 12 months to choose from
        QQC2.ScrollView {
            anchors.fill: parent
            visible: full.showContent && full.activeStatus === "ok" && full.isYearView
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
                            text: modelData.isFuture ? "—" : History.formatKwh(modelData.kwh, full.language)
                        }

                        QQC2.Label {
                            Layout.preferredWidth: Kirigami.Units.gridUnit * 4.2
                            horizontalAlignment: Text.AlignRight
                            font.bold: modelData.hasData
                            text: History.formatMoney(modelData.cost, full.currency, full.language)
                        }
                    }
                }
            }
        }
    }

    // ---- footer: data range and fetch time -------------------------------

    RowLayout {
        Layout.fillWidth: true
        visible: full.showContent

        QQC2.Label {
            Layout.fillWidth: true
            font.pointSize: Kirigami.Theme.smallFont.pointSize
            opacity: 0.65
            elide: Text.ElideRight
            text: {
                if (full.rangeStatus === "ok") {
                    return full.firstMonth
                        ? History.tr(full.language, "Data from: %1", History.monthTitle(full.firstMonth.year, full.firstMonth.month, full.language))
                        : History.tr(full.language, "No saved data")
                }
                if (full.rangeStatus === "error") {
                    return History.tr(full.language, "Failed to determine the range")
                }
                return History.tr(full.language, "Determining range…")
            }
        }

        QQC2.Label {
            visible: full.activeStatus === "ok" && full.activeData && History.isNumber(full.activeData.fetched_at)
            font.pointSize: Kirigami.Theme.smallFont.pointSize
            opacity: 0.65
            text: History.tr(full.language, "fetched: %1",
                       full.formatTimestamp(full.activeData ? full.activeData.fetched_at : null))
        }
    }
}
