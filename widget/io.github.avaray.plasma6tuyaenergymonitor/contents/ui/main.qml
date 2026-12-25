/*
    Energy Monitor: Plasma 6 widget (docs/PROJECT.md, stages 4-8).

    Live readings come from the local backend (GET /live), service status
    from GET /health, the history range from GET /history/range, and
    monthly/yearly data from GET /history/month and GET /history/year.

    Costs (kWh * price) are computed exclusively in the widget (history.js), so
    changing the price recalculates everything immediately, with no backend queries.
*/
import QtQuick

import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.kirigami as Kirigami

import "../code/history.js" as History

PlasmoidItem {
    id: root

    // Instantaneous power (W) from the oldest to the newest sample.
    property var powerValues: []
    // Highest power reading ever recorded by the backend (0 = none yet).
    property real peakW: 0
    readonly property real effectiveMaxPower: History.effectiveMaxPower(
        Plasmoid.configuration.maxPowerW, Plasmoid.configuration.chartScaleUsePeak, peakW)
    property bool backendOnline: false
    property string backendError: ""

    // Response from GET /health (or null before the first successful reading).
    property var health: null

    // Current date ({year, month, day}), refreshed on open and with each history cycle.
    property var today: History.todayOf(new Date())

    // First month with data: {year, month}, or null when there is no data yet.
    // rangeStatus: "unknown", "loading", "ok" or "error".
    property var firstMonth: null
    property string rangeStatus: "unknown"

    // History view state: "month" (day list) or "year" (pick one of 12 months).
    property string viewMode: "month"
    property int selectedYear: today.year
    property int selectedMonth: today.month

    // Most recently fetched month / year data.
    property var monthData: null
    property string monthStatus: "unknown"
    property string monthError: ""

    property var yearData: null
    property string yearStatus: "unknown"
    property string yearError: ""

    // Day view: selectedDay is "YYYY-MM-DD" while viewMode === "day".
    property string selectedDay: ""
    property var dayData: null
    property string dayStatus: "unknown"
    property string dayError: ""

    // Today's usage (kWh or null) for the tray tooltip.
    property var todayKwh: null
    // Today's live-power aggregates from GET /power-stats (or null).
    property var powerStats: null

    readonly property bool hasReading: powerValues.length > 0
    readonly property real latestPower: hasReading ? powerValues[powerValues.length - 1] : 0
    readonly property bool deviceOnline: health ? health.device_online === true : backendOnline

    // False only when the backend itself reports an incomplete setup
    // (/health "configured": false, e.g. template config in degraded mode).
    // An older backend without the field is treated as configured.
    readonly property bool configured: health ? (health.configured !== undefined ? health.configured === true : true) : true

    // Set when the user chooses "Browse history" on an offline/first-run
    // screen: cached periods stay browsable even while the plug is offline
    // or not configured yet. Reset whenever the popup closes.
    property bool historyMode: false
    readonly property bool isVertical: Plasmoid.formFactor === PlasmaCore.Types.Vertical
    // Widget UI language ("en" default, "pl"); History.tr() calls read this
    // property, so changing it in settings re-evaluates the bindings.
    readonly property string language: Plasmoid.configuration.language

    Plasmoid.icon: "io.github.avaray.plasma6tuyaenergymonitor"
    // Active status: the icon is visible in the tray, not hidden among hidden entries.
    Plasmoid.status: PlasmaCore.Types.ActiveStatus

    toolTipMainText: History.tr(root.language, "Energy Monitor")
    toolTipSubText: {
        if (!backendOnline) {
            return backendError.length > 0 ? backendError : History.tr(root.language, "Connecting to backend…")
        }
        let line1 = hasReading
            ? History.tr(root.language, "Current power: %1 W", Math.round(latestPower))
            : History.tr(root.language, "No readings from the socket")
        if (health && health.device_online === false) {
            line1 += " " + History.tr(root.language, "(socket offline)")
        }
        var result = line1
        if (History.isNumber(todayKwh)) {
            const kwhText = History.formatKwh(todayKwh, root.language)
            const cost = History.dayCost(todayKwh, Plasmoid.configuration.pricePerKwh)
            const costText = cost !== null
                ? " (" + History.formatMoney(cost, Plasmoid.configuration.currencySymbol, root.language) + ")"
                : ""
            result += "\n" + History.tr(root.language, "Today: %1%2", kwhText, costText)
        }
        if (root.powerStats && root.powerStats.samples > 0 && History.isNumber(root.powerStats.avg_w)) {
            result += "\n" + History.tr(root.language, "Today avg power: %1 W · max: %2 W (%3)",
                                         Math.round(root.powerStats.avg_w),
                                         Math.round(root.powerStats.max_w),
                                         History.formatHhMm(root.powerStats.max_at))
        }
        return result
    }

    switchWidth: Kirigami.Units.gridUnit * 10
    switchHeight: Kirigami.Units.gridUnit * 10
    preferredRepresentation: Plasmoid.formFactor === PlasmaCore.Types.Planar ? fullRepresentation : null

    compactRepresentation: CompactRepresentation {
        powerValues: root.powerValues
        online: root.backendOnline && root.deviceOnline
        barCount: Plasmoid.configuration.barCount
        maxPower: root.effectiveMaxPower
        colorizeBars: Plasmoid.configuration.barColoring === "both" || Plasmoid.configuration.barColoring === "tray"
        vertical: root.isVertical
        onClicked: root.expanded = !root.expanded
    }

    fullRepresentation: FullRepresentation {
        effectiveMaxPower: root.effectiveMaxPower
        powerValues: root.powerValues
        latestPower: root.latestPower
        hasReading: root.hasReading
        online: root.backendOnline
        errorText: root.backendError
        health: root.health

        today: root.today
        firstMonth: root.firstMonth
        rangeStatus: root.rangeStatus

        viewMode: root.viewMode
        selectedYear: root.selectedYear
        selectedMonth: root.selectedMonth

        monthData: root.monthData
        monthStatus: root.monthStatus
        monthError: root.monthError

        yearData: root.yearData
        yearStatus: root.yearStatus
        yearError: root.yearError

        selectedDay: root.selectedDay
        dayData: root.dayData
        dayStatus: root.dayStatus
        dayError: root.dayError

        configured: root.configured
        powerStats: root.powerStats
        popupBarColoring: Plasmoid.configuration.barColoring === "both" || Plasmoid.configuration.barColoring === "popup"
        hasHistory: root.firstMonth !== null
        historyMode: root.historyMode

        onRefreshRequested: root.refreshAll()
        onRetryRequested: root.refreshCurrentView()
        onShiftMonthRequested: delta => root.shiftMonth(delta)
        onShiftYearRequested: delta => root.shiftYear(delta)
        onShiftDayRequested: delta => root.shiftDay(delta)
        onSelectMonthRequested: (year, month) => root.openMonth(year, month)
        onToggleViewModeRequested: root.toggleViewMode()
        onOpenDayRequested: iso => root.openDay(iso)
        onBackToMonthRequested: root.backToMonth()
        onOpenSettingsRequested: {
            const configureAction = Plasmoid.internalAction("configure")
            if (configureAction) {
                configureAction.trigger()
            }
        }
        onBrowseHistoryRequested: {
            root.historyMode = true
            root.refreshCurrentView()
        }
    }

    // ---- HTTP communication -----------------------------------------------------

    // GET to the backend; onSuccess receives parsed JSON, onFailure a user-facing message.
    function request(path, onSuccess, onFailure) {
        const base = Plasmoid.configuration.backendUrl.replace(/\/+$/, "")
        const xhr = new XMLHttpRequest()
        let finished = false
        xhr.timeout = 8000
        xhr.ontimeout = function () {
            if (finished) {
                return
            }
            finished = true
            onFailure(History.tr(root.language, "Timed out waiting for backend"))
        }
        xhr.onreadystatechange = function () {
            if (xhr.readyState !== XMLHttpRequest.DONE || finished) {
                return
            }
            finished = true
            if (xhr.status !== 200) {
                let message = xhr.status === 0
                    ? History.tr(root.language, "Backend does not respond")
                    : History.tr(root.language, "Backend error (HTTP %1)", xhr.status)
                if (xhr.status > 0 && xhr.responseText) {
                    try {
                        const err = JSON.parse(xhr.responseText)
                        if (err && err.error) {
                            message = err.error
                        }
                    } catch (e) {
                        // keep the generic HTTP message
                    }
                }
                onFailure(message)
                return
            }
            let data
            try {
                data = JSON.parse(xhr.responseText)
            } catch (e) {
                onFailure(History.tr(root.language, "Invalid backend response"))
                return
            }
            onSuccess(data)
        }
        xhr.open("GET", base + path)
        xhr.send()
    }

    function updateToday() {
        root.today = History.todayOf(new Date())
    }

    function extractTodayKwh(data) {
        if (!data || data.status !== "ok" || !data.days) {
            return
        }
        if (data.year !== root.today.year || data.month !== root.today.month) {
            return
        }
        const iso = History.isoDate(root.today.year, root.today.month, root.today.day)
        let found = null
        for (let i = 0; i < data.days.length; ++i) {
            if (data.days[i].date === iso && History.isNumber(data.days[i].kwh)) {
                found = data.days[i].kwh
                break
            }
        }
        root.todayKwh = found
    }

    function refreshLive() {
        refreshPowerStats()
        // One shared sample array feeds both the tray icon and the popup
        // live chart, so fetch enough for the wider of the two windows.
        const n = Math.max(Plasmoid.configuration.barCount,
                           History.normalizeLiveBarCount(Plasmoid.configuration.liveBarCount))
        request("/live?n=" + n,
            function (data) {
                root.powerValues = Array.isArray(data.samples)
                    ? data.samples.map(sample => sample.power_w)
                    : []
                root.peakW = History.isNumber(data.peak_w) ? data.peak_w : 0
                root.backendOnline = true
                root.backendError = ""
            },
            function (message) {
                root.backendOnline = false
                root.backendError = message
            })
    }

    function refreshPowerStats() {
        request("/power-stats", function (data) {
                root.powerStats = data
            }, function () {
                // Older backend without the endpoint: header/tooltip simply skip it.
                root.powerStats = null
            })
    }

    function refreshHealth() {
        request("/health",
            function (data) {
                root.health = data
                root.backendOnline = true
                root.backendError = ""
            },
            function () {
                // refreshLive() already reports the missing connection
            })
    }

    function refreshRange() {
        rangeRetry.stop()
        request("/history/range",
            function (data) {
                root.rangeStatus = data.status
                root.firstMonth = data.status === "ok" ? data.first_month : null
                if (data.status === "loading") {
                    rangeRetry.restart()
                }
            },
            function () {
                root.rangeStatus = "error"
                root.firstMonth = null
            })
    }

    function refreshMonth(year, month) {
        monthRetry.stop()
        const reqYear = year
        const reqMonth = month
        if (reqYear === root.selectedYear && reqMonth === root.selectedMonth) {
            if (!root.monthData || root.monthData.year !== reqYear || root.monthData.month !== reqMonth) {
                root.monthStatus = "loading"
                root.monthError = ""
            }
        }
        request("/history/month?year=" + reqYear + "&month=" + reqMonth,
            function (data) {
                root.extractTodayKwh(data)
                // Ignore a late response if the user already switched month.
                if (reqYear !== root.selectedYear || reqMonth !== root.selectedMonth) {
                    return
                }
                root.monthStatus = data.status
                if (data.status === "ok") {
                    root.monthData = data
                    root.monthError = ""
                } else if (data.status === "loading") {
                    root.monthData = null
                    root.monthError = ""
                    monthRetry.restart()
                } else {
                    root.monthData = null
                    root.monthError = data.error || History.tr(root.language, "Unknown cloud error")
                }
            },
            function (message) {
                if (reqYear !== root.selectedYear || reqMonth !== root.selectedMonth) {
                    return
                }
                root.monthStatus = "error"
                root.monthError = message
            })
    }

    function refreshYear(year) {
        yearRetry.stop()
        const reqYear = year
        if (reqYear === root.selectedYear) {
            if (!root.yearData || root.yearData.year !== reqYear) {
                root.yearStatus = "loading"
                root.yearError = ""
            }
        }
        request("/history/year?year=" + reqYear,
            function (data) {
                if (reqYear !== root.selectedYear) {
                    return
                }
                root.yearStatus = data.status
                if (data.status === "ok") {
                    root.yearData = data
                    root.yearError = ""
                } else if (data.status === "loading") {
                    root.yearData = null
                    root.yearError = ""
                    yearRetry.restart()
                } else {
                    root.yearData = null
                    root.yearError = data.error || History.tr(root.language, "Unknown cloud error")
                }
            },
            function (message) {
                if (reqYear !== root.selectedYear) {
                    return
                }
                root.yearStatus = "error"
                root.yearError = message
            })
    }

    function todayIso() {
        return History.isoDate(root.today.year, root.today.month, root.today.day)
    }

    function minDayIso() {
        return root.firstMonth ? History.isoDate(root.firstMonth.year, root.firstMonth.month, 1) : null
    }

    function refreshDay(iso) {
        dayRetry.stop()
        if (!iso || History.shiftDayIso(iso, 0) === null) {
            return
        }
        const reqIso = iso
        if (reqIso === root.selectedDay) {
            if (!root.dayData || root.dayData.date !== reqIso) {
                root.dayStatus = "loading"
                root.dayError = ""
            }
        }
        request("/history/day?date=" + reqIso,
            function (data) {
                // Ignore a late response if the user already switched day.
                if (reqIso !== root.selectedDay) {
                    return
                }
                root.dayStatus = data.status
                if (data.status === "ok") {
                    root.dayData = data
                    root.dayError = ""
                } else if (data.status === "loading") {
                    root.dayData = null
                    root.dayError = ""
                    dayRetry.restart()
                } else {
                    root.dayData = null
                    root.dayError = data.error || History.tr(root.language, "Unknown cloud error")
                }
            },
            function (message) {
                if (reqIso !== root.selectedDay) {
                    return
                }
                root.dayStatus = "error"
                root.dayError = message
            })
    }

    function refreshTodaySummary() {
        updateToday()
        if (root.selectedYear === root.today.year && root.selectedMonth === root.today.month && root.viewMode === "month") {
            refreshMonth(root.today.year, root.today.month)
            return
        }
        request("/history/month?year=" + root.today.year + "&month=" + root.today.month,
            function (data) {
                root.extractTodayKwh(data)
            },
            function () {
                // the tooltip keeps the last known value, or just the power
            })
    }

    function refreshCurrentView() {
        updateToday()
        if (root.viewMode === "year") {
            refreshYear(root.selectedYear)
        } else if (root.viewMode === "day" && root.selectedDay) {
            refreshDay(root.selectedDay)
        } else {
            refreshMonth(root.selectedYear, root.selectedMonth)
        }
    }

    function refreshAll() {
        updateToday()
        refreshLive()
        refreshHealth()
        refreshRange()
        refreshCurrentView()
        if (root.selectedYear !== root.today.year || root.selectedMonth !== root.today.month || root.viewMode !== "month") {
            refreshTodaySummary()
        }
    }

    // ---- navigation ------------------------------------------------------------

    function shiftMonth(delta) {
        const maxMonth = { year: root.today.year, month: root.today.month }
        if (!History.canShiftMonth(root.selectedYear, root.selectedMonth, delta, root.firstMonth, maxMonth)) {
            return
        }
        const target = History.shiftMonth(root.selectedYear, root.selectedMonth, delta)
        root.selectedYear = target.year
        root.selectedMonth = target.month
        root.viewMode = "month"
        refreshMonth(target.year, target.month)
    }

    function shiftYear(delta) {
        const targetYear = root.selectedYear + delta
        if (targetYear > root.today.year) {
            return
        }
        if (root.firstMonth && targetYear < root.firstMonth.year) {
            return
        }
        root.selectedYear = targetYear
        if (root.viewMode === "year") {
            refreshYear(targetYear)
        } else {
            // If the new year puts selectedMonth out of range, clamp it to the boundary.
            if (root.selectedYear === root.today.year && root.selectedMonth > root.today.month) {
                root.selectedMonth = root.today.month
            }
            if (root.firstMonth && root.selectedYear === root.firstMonth.year && root.selectedMonth < root.firstMonth.month) {
                root.selectedMonth = root.firstMonth.month
            }
            refreshMonth(root.selectedYear, root.selectedMonth)
        }
    }

    function openMonth(year, month) {
        if (History.compareMonths({ year: year, month: month }, { year: root.today.year, month: root.today.month }) > 0) {
            return
        }
        if (root.firstMonth && History.compareMonths({ year: year, month: month }, root.firstMonth) < 0) {
            return
        }
        root.selectedYear = year
        root.selectedMonth = month
        root.viewMode = "month"
        refreshMonth(year, month)
    }

    function toggleViewMode() {
        if (root.viewMode === "day") {
            return  // in the day view the title button goes back to the month (backToMonth)
        }
        if (root.viewMode === "month") {
            root.viewMode = "year"
            refreshYear(root.selectedYear)
        } else {
            root.viewMode = "month"
            refreshMonth(root.selectedYear, root.selectedMonth)
        }
    }

    function syncMonthToDay(iso) {
        const parts = iso.split("-")
        root.selectedYear = Number(parts[0])
        root.selectedMonth = Number(parts[1])
    }

    function openDay(iso) {
        if (!iso || !History.canShiftDay(iso, 0, root.minDayIso(), root.todayIso())) {
            return
        }
        root.selectedDay = iso
        root.syncMonthToDay(iso)
        root.viewMode = "day"
        root.refreshDay(iso)
    }

    function backToMonth() {
        root.viewMode = "month"
        dayRetry.stop()
        root.refreshMonth(root.selectedYear, root.selectedMonth)
    }

    function shiftDay(delta) {
        if (root.viewMode !== "day" || !root.selectedDay) {
            return
        }
        if (!History.canShiftDay(root.selectedDay, delta, root.minDayIso(), root.todayIso())) {
            return
        }
        const target = History.shiftDayIso(root.selectedDay, delta)
        root.selectedDay = target
        root.syncMonthToDay(target)
        root.refreshDay(target)
    }

    // ---- timers ---------------------------------------------------------------

    Timer {
        interval: Math.max(1, Plasmoid.configuration.refreshSeconds) * 1000
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: {
            root.refreshLive()
            root.refreshHealth()
        }
    }

    // Every 5 minutes we refresh today's usage from the backend cache (for the tooltip).
    Timer {
        interval: 300000
        running: true
        repeat: true
        triggeredOnStart: false
        onTriggered: root.refreshTodaySummary()
    }

    Timer {
        id: rangeRetry
        interval: 3000
        repeat: false
        onTriggered: root.refreshRange()
    }

    Timer {
        id: monthRetry
        interval: 2000
        repeat: false
        onTriggered: {
            if (root.viewMode === "month") {
                root.refreshMonth(root.selectedYear, root.selectedMonth)
            }
        }
    }

    Timer {
        id: yearRetry
        interval: 2000
        repeat: false
        onTriggered: {
            if (root.viewMode === "year") {
                root.refreshYear(root.selectedYear)
            }
        }
    }

    Timer {
        id: dayRetry
        interval: 2000
        repeat: false
        onTriggered: {
            if (root.viewMode === "day" && root.selectedDay) {
                root.refreshDay(root.selectedDay)
            }
        }
    }

    Component.onCompleted: {
        History.LANGUAGE = root.language
        refreshRange()
        refreshMonth(root.selectedYear, root.selectedMonth)
    }

    // Refresh the range and the current view whenever the window is opened.
    onExpandedChanged: {
        if (root.expanded) {
            refreshAll()
        } else {
            monthRetry.stop()
            yearRetry.stop()
            dayRetry.stop()
            root.historyMode = false
        }
    }

    // Changing the connection settings refreshes immediately.
    // Changing pricePerKwh and currencySymbol needs no backend query.
    Connections {
        target: Plasmoid.configuration

        function onBackendUrlChanged() {
            root.health = null
            root.monthData = null
            root.yearData = null
            root.dayData = null
            root.dayStatus = "unknown"
            root.selectedDay = ""
            if (root.viewMode === "day") {
                root.viewMode = "month"
            }
            root.todayKwh = null
            root.firstMonth = null
            root.rangeStatus = "unknown"
            root.refreshAll()
        }
        function onBarCountChanged() { root.refreshLive() }
        function onLanguageChanged() {
            History.LANGUAGE = root.language
            root.today = History.todayOf(new Date())
            root.refreshAll()
        }
    }
}
