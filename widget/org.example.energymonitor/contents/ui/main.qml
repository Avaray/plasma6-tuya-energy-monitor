/*
    Monitor energii: widget Plasma 6 (PLAN.md, etapy 4-8).

    Odczyty na żywo pobiera z lokalnego backendu (GET /live), stan usługi z
    GET /health, zakres historii z GET /history/range, a dane miesięczne/roczne
    z GET /history/month i GET /history/year.

    Koszty (kWh * cena) są liczone wyłącznie w widgecie (history.js), więc
    zmiana ceny przelicza wszystko natychmiast, bez zapytań do backendu.
*/
import QtQuick

import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.kirigami as Kirigami

import "../code/history.js" as History

PlasmoidItem {
    id: root

    // Moc chwilowa (W) od najstarszej do najnowszej próbki.
    property var powerValues: []
    property bool backendOnline: false
    property string backendError: ""

    // Odpowiedź z GET /health (albo null przed pierwszym udanym odczytem).
    property var health: null

    // Bieżąca data ({year, month, day}), odświeżana przy otwarciu i co cykl historii.
    property var today: History.todayOf(new Date())

    // Pierwszy miesiąc z danymi: {year, month}, albo null, gdy danych jeszcze nie ma.
    // rangeStatus: "unknown", "loading", "ok" albo "error".
    property var firstMonth: null
    property string rangeStatus: "unknown"

    // Stan widoku historii: "month" (lista dni) albo "year" (wybór z 12 miesięcy).
    property string viewMode: "month"
    property int selectedYear: today.year
    property int selectedMonth: today.month

    // Ostatnie pobrane dane miesiąca / roku.
    property var monthData: null
    property string monthStatus: "unknown"
    property string monthError: ""

    property var yearData: null
    property string yearStatus: "unknown"
    property string yearError: ""

    // Zużycie dzisiejsze (kWh albo null) do podpowiedzi w zasobniku.
    property var todayKwh: null

    readonly property bool hasReading: powerValues.length > 0
    readonly property real latestPower: hasReading ? powerValues[powerValues.length - 1] : 0
    readonly property bool deviceOnline: health ? health.device_online === true : backendOnline
    readonly property bool isVertical: Plasmoid.formFactor === PlasmaCore.Types.Vertical

    Plasmoid.icon: "preferences-system-power"
    // Aktywny status: ikona jest widoczna w zasobniku, a nie schowana w ukrytych wpisach.
    Plasmoid.status: PlasmaCore.Types.ActiveStatus

    toolTipMainText: i18n("Monitor energii")
    toolTipSubText: {
        if (!backendOnline) {
            return backendError.length > 0 ? backendError : i18n("Łączenie z backendem…")
        }
        let line1 = hasReading
            ? i18n("Aktualna moc: %1 W", Math.round(latestPower))
            : i18n("Brak odczytów z gniazdka")
        if (health && health.device_online === false) {
            line1 += " " + i18n("(gniazdko offline)")
        }
        if (History.isNumber(todayKwh)) {
            const kwhText = History.formatKwh(todayKwh)
            const cost = History.dayCost(todayKwh, Plasmoid.configuration.pricePerKwh)
            const costText = cost !== null
                ? " (" + History.formatMoney(cost, Plasmoid.configuration.currencySymbol) + ")"
                : ""
            return line1 + "\n" + i18n("Dziś: %1%2", kwhText, costText)
        }
        return line1
    }

    switchWidth: Kirigami.Units.gridUnit * 10
    switchHeight: Kirigami.Units.gridUnit * 10
    preferredRepresentation: Plasmoid.formFactor === PlasmaCore.Types.Planar ? fullRepresentation : null

    compactRepresentation: CompactRepresentation {
        powerValues: root.powerValues
        online: root.backendOnline && root.deviceOnline
        barCount: Plasmoid.configuration.barCount
        maxPower: Plasmoid.configuration.maxPowerW
        vertical: root.isVertical
        onClicked: root.expanded = !root.expanded
    }

    fullRepresentation: FullRepresentation {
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

        onRefreshRequested: root.refreshAll()
        onRetryRequested: root.refreshCurrentView()
        onShiftMonthRequested: delta => root.shiftMonth(delta)
        onShiftYearRequested: delta => root.shiftYear(delta)
        onSelectMonthRequested: (year, month) => root.openMonth(year, month)
        onToggleViewModeRequested: root.toggleViewMode()
    }

    // ---- komunikacja HTTP -----------------------------------------------------

    // GET na backend; onSuccess dostaje sparsowany JSON, onFailure komunikat dla użytkownika.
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
            onFailure(i18n("Przekroczono czas oczekiwania na backend"))
        }
        xhr.onreadystatechange = function () {
            if (xhr.readyState !== XMLHttpRequest.DONE || finished) {
                return
            }
            finished = true
            if (xhr.status !== 200) {
                let message = xhr.status === 0
                    ? i18n("Backend nie odpowiada")
                    : i18n("Błąd backendu (HTTP %1)", xhr.status)
                if (xhr.status > 0 && xhr.responseText) {
                    try {
                        const err = JSON.parse(xhr.responseText)
                        if (err && err.error) {
                            message = err.error
                        }
                    } catch (e) {
                        // zostawiamy ogólny komunikat HTTP
                    }
                }
                onFailure(message)
                return
            }
            let data
            try {
                data = JSON.parse(xhr.responseText)
            } catch (e) {
                onFailure(i18n("Nieprawidłowa odpowiedź backendu"))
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
        request("/live?n=" + Plasmoid.configuration.barCount,
            function (data) {
                root.powerValues = Array.isArray(data.samples)
                    ? data.samples.map(sample => sample.power_w)
                    : []
                root.backendOnline = true
                root.backendError = ""
            },
            function (message) {
                root.backendOnline = false
                root.backendError = message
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
                // brak połączenia raportuje już refreshLive()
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
                // Ignorujemy spóźnioną odpowiedź, jeśli użytkownik zdążył przełączyć miesiąc.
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
                    root.monthError = data.error || i18n("Nieznany błąd chmury")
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
                    root.yearError = data.error || i18n("Nieznany błąd chmury")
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
                // tooltip zostaje przy ostatniej znanej wartości albo samej mocy
            })
    }

    function refreshCurrentView() {
        updateToday()
        if (root.viewMode === "year") {
            refreshYear(root.selectedYear)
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

    // ---- nawigacja ------------------------------------------------------------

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
            // Jeśli nowy rok zawiera selectedMonth poza zakresem, przytnij do granicy.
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
        if (root.viewMode === "month") {
            root.viewMode = "year"
            refreshYear(root.selectedYear)
        } else {
            root.viewMode = "month"
            refreshMonth(root.selectedYear, root.selectedMonth)
        }
    }

    // ---- timery ---------------------------------------------------------------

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

    // Co 5 minut odświeżamy dzisiejsze zużycie z cache backendu (dla tooltipu).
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

    Component.onCompleted: {
        refreshRange()
        refreshMonth(root.selectedYear, root.selectedMonth)
    }

    // Odświeżamy zakres i bieżący widok przy każdym otwarciu okna.
    onExpandedChanged: {
        if (root.expanded) {
            refreshAll()
        } else {
            monthRetry.stop()
            yearRetry.stop()
        }
    }

    // Po zmianie ustawień połączenia odświeżamy od razu.
    // Zmiana pricePerKwh i currencySymbol nie wymaga żadnego zapytania do backendu.
    Connections {
        target: Plasmoid.configuration

        function onBackendUrlChanged() {
            root.health = null
            root.monthData = null
            root.yearData = null
            root.todayKwh = null
            root.firstMonth = null
            root.rangeStatus = "unknown"
            root.refreshAll()
        }
        function onBarCountChanged() { root.refreshLive() }
    }
}
