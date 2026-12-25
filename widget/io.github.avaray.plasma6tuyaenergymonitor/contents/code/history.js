.pragma library

/*
    History view logic (docs/PROJECT.md, stage 6): month navigation, day rows,
    costs and summaries. Pure functions with no QML or Plasma dependencies, so
    they can be tested outside Plasma (widget/tests/test_history_js.py).

    Rules:
    - the database stores kWh, and the cost is computed here as kWh * price (docs/PROJECT.md §3),
    - missing data (null) is not zero: a day without an entry has kwh = null and cost = null,
    - the month cost is the sum of kWh * price, not the sum of rounded day costs,
    - the caller passes "today" as {year, month, day}, so the result does
      not depend on the clock.
*/

// Widget language: "en" (default) or "pl", set from the cfg `language`
// setting by the QML roots. Functions take an explicit lang argument where
// QML binding reactivity matters, and fall back to this global otherwise.
var LANGUAGE = "en";
var MONTH_NAMES_EN = ["January", "February", "March", "April", "May", "June",
                      "July", "August", "September", "October", "November", "December"];
var MONTH_NAMES_PL = ["styczeń", "luty", "marzec", "kwiecień", "maj", "czerwiec",
                      "lipiec", "sierpień", "wrzesień", "październik", "listopad", "grudzień"];
var MONTH_NAMES = MONTH_NAMES_EN;
var WEEKDAY_NAMES_EN = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];
var WEEKDAY_NAMES_PL = ["nd", "pn", "wt", "śr", "cz", "pt", "sb"];
var WEEKDAY_NAMES = WEEKDAY_NAMES_EN;

// Currency symbols for the settings dropdown (in the user's source list
// order). The ComboBox in configGeneral.qml uses this array.
var CURRENCIES = ["€", "$", "£", "CHF", "kr.", "Kč", "Ft.", "zł",
                  "₺", "₴", "₸", "Rbl", "лв."];

// Bar counts offered for the popup live chart. The backend buffer holds
// about 15 minutes of samples (180 at the default 5 s poll), so even 128
// bars are real samples, just densely packed.
var LIVE_BAR_COUNTS = [4, 8, 12, 24, 48, 64, 128];

function normalizeLiveBarCount(count) {
    var n = Number(count);
    return LIVE_BAR_COUNTS.indexOf(n) >= 0 ? n : 64;
}

function effectiveMaxPower(maxPowerW, usePeak, peakW) {
    // Historical-peak scale wins over the fixed one; 0 = auto (window max).
    if (usePeak && peakW > 0) {
        return peakW;
    }
    return maxPowerW > 0 ? maxPowerW : 0;
}
var NBSP = "\u00a0";

// Polish translations keyed by the English source string (the same strings
// the QML layer passes to tr()). Placeholders %1, %2, ... keep their numbers.
var STRINGS_PL = {
    "%1 %2/kWh": "%1 %2/kWh",
    "Also save the password in the widget (not recommended)": "Zapisz hasło także w widgecie (niezalecane)",
    "Avg/day": "Śr./dzień",
    "Avg/hour": "Śr./godzinę",
    "Avg/month": "Śr./miesiąc",
    "Max: %1 (%2)": "Maks.: %1 (%2)",
    "(avg %1 W · max %2 W)": "(śr. %1 W · maks. %2 W)",
    "Today avg power: %1 W · max: %2 W (%3)": "Śr. moc dziś: %1 W · maks.: %2 W (%3)",
    "Backend address:": "Adres backendu:",
    "Backend does not respond": "Backend nie odpowiada",
    "Backend error (HTTP %1)": "Błąd backendu (HTTP %1)",
    "Backend is restarting… wait a few seconds and refresh the widget.": "Backend jest restartowany… poczekaj kilka sekund i odśwież widget.",
    "Backend offline": "Backend offline",
    "Back to month view": "Wróć do widoku miesiąca",
    "Browse history": "Przeglądaj historię",
    "Changing the address, login or password in the fields above sends nothing — click “Save to backend”.": "Zmiana adresu, loginu lub hasła w polach powyżej nic nie wysyła — kliknij „Zapisz w backendzie”.",
    "Chart 100% scale (watts, 0 = auto):": "Skala 100% wykresu (w watach, 0 = auto):",
    "Use highest recorded power as the 100% scale:": "Używaj najwyższej odczytanej mocy jako skali 100%:",
    "Reset highest recorded power": "Resetuj najwyższą odczytaną moc",
    "Highest recorded power:": "Najwyższa odczytana moc:",
    "Bar coloring:": "Kolorowanie słupków:",
    "Bars:": "Słupki:",
    "Off": "Wyłączone",
    "Popup window only": "Tylko w oknie historii",
    "System tray and popup window": "W system tray oraz w oknie historii",
    "System tray only": "Tylko w system tray",
    "Number of bars in the popup live chart:": "Liczba słupków na wykresie na żywo w oknie:",
    "Plug": "Gniazdko",
    "Tuya account": "Konto Tuya",
    "Backend": "Backend",
    "Live chart": "Wykres na żywo",
    "Costs": "Koszty",
    "Checking status…": "Sprawdzanie stanu…",
    "Connecting to backend…": "Łączenie z backendem…",
    "Currency symbol:": "Symbol waluty:",
    "Current power: %1 W": "Aktualna moc: %1 W",
    "Data available from: %1": "Dane dostępne od: %1",
    "Data from: %1": "Dane od: %1",
    "Determining range…": "Ustalanie zakresu…",
    "e.g. me@example.com": "np. ja@example.com",
    "Energy Monitor": "Monitor energii",
    "Failed to determine the range": "Nie udało się ustalić zakresu",
    "Failed to fetch data": "Nie udało się pobrać danych",
    "fetched: %1": "pobrano: %1",
    "Fetching data from the cloud…": "Pobieranie danych z chmury…",
    "Fill in the socket address, login or password.": "Uzupełnij adres gniazdka, login lub hasło.",
    "from the app / network scan": "z aplikacji / skanowania sieci",
    "leave empty to keep the saved one": "pozostaw puste, aby zachować zapisany",
    "Find in network": "Znajdź w sieci",
    "Found %1 plug(s) in the network — choose one below.": "Znaleziono w sieci gniazdka (%1) — wybierz jedno poniżej.",
    "Found in the network:": "Znalezione w sieci:",
    "General": "Ogólne",
    "Hourly usage": "Zużycie godzinowe",
    "Invalid backend response": "Nieprawidłowa odpowiedź backendu",
    "Language:": "Język:",
    "live: %1 · cloud: %2": "live: %1 · chmura: %2",
    "Login (e-mail):": "Login (e-mail):",
    "missing: %1": "brak: %1",
    "Next day": "Następny dzień",
    "Next month": "Następny miesiąc",
    "Next year": "Następny rok",
    "No connection to backend": "Brak połączenia z backendem",
    "No hourly data for this day": "Brak danych godzinowych dla tego dnia",
    "No plugs found in the network (is the socket powered and on the same LAN?)": "Nie znaleziono gniazdek w sieci (czy gniazdko jest włączone i w tej samej sieci LAN?)",
    "No data for this month": "Brak danych dla tego miesiąca",
    "no data": "brak danych",
    "none": "brak",
    "No readings from the socket": "Brak odczytów z gniazdka",
    "No readings in this period": "Brak odczytów w tym okresie",
    "No saved data": "Brak zapisanych danych",
    "Number of bars in the icon:": "Liczba słupków w ikonie:",
    "Open settings": "Otwórz ustawienia",
    "Password:": "Hasło:",
    "Plug found: %1": "Znaleziono gniazdko: %1",
    "Previous day": "Poprzedni dzień",
    "Previous month": "Poprzedni miesiąc",
    "Previous year": "Poprzedni rok",
    "Price per 1 kWh:": "Cena za 1 kWh:",
    "Reading refresh (s):": "Odświeżanie odczytów (s):",
    "Refresh data": "Odśwież dane",
    "Restart backend": "Uruchom ponownie backend",
    "Restart backend after saving": "Restartuj backend po zapisie",
    "Saved to the backend. The address and login take effect after a backend restart.": "Zapisano w backendzie. Adres i login zadziałają po restarcie backendu.",
    "Set the plug address, device id, login and password in the settings to start measuring energy consumption.": "Ustaw adres gniazdka, identyfikator urządzenia, login i hasło w ustawieniach, aby zacząć mierzyć zużycie energii.",
    "Searching the network…": "Skanowanie sieci…",
    "Save to backend": "Zapisz w backendzie",
    "Show all months in the year": "Pokaż wszystkie miesiące w roku",
    "Show hourly breakdown": "Pokaż podział na godziny",
    "Socket address (IP):": "Adres gniazdka (IP):",
    "Socket device ID:": "Identyfikator gniazdka (dev ID):",
    "Socket local key:": "Klucz lokalny gniazdka:",
    "(socket offline)": "(gniazdko offline)",
    "Socket offline": "Gniazdko offline",
    "Socket online": "Gniazdko online",
    "Timed out waiting for backend": "Przekroczono czas oczekiwania na backend",
    "Today: %1%2": "Dziś: %1%2",
    "Total: %1": "Suma: %1",
    "Total: no data": "Suma: brak danych",
    "Try again": "Spróbuj ponownie",
    "Unknown cloud error": "Nieznany błąd chmury",
    "Warning: the checked password will be saved in the widget configuration as plain text. Any local process and any backup of the user profile will be able to read it. Without the check, the password goes only to the backend KWallet and the field will be cleared.": "Uwaga: zaznaczone hasło zostanie zapisane w konfiguracji widgetu jako tekst jawny. Każdy lokalny proces oraz kopia zapasowa profilu użytkownika będą mogły je odczytać. Bez zaznaczenia hasło trafia wyłącznie do KWallet backendu i pole zostanie wyczyszczone.",
    "Widget not configured yet": "Widget nie jest jeszcze skonfigurowany"
};

function _lang(lang) {
    return lang || LANGUAGE;
}

// Translates an English source string for lang ("pl" uses STRINGS_PL, anything
// else stays English) and substitutes %1, %2, ... placeholders.
function tr(lang, text) {
    var result = text;
    if (_lang(lang) === "pl" && STRINGS_PL[text]) {
        result = STRINGS_PL[text];
    }
    for (var i = 2; i < arguments.length; ++i) {
        result = result.replace("%" + (i - 1), arguments[i]);
    }
    return result;
}

// ---- dates ------------------------------------------------------------------

function round2(value) {
    return Math.round((value + Number.EPSILON) * 100) / 100;
}

function pad2(n) {
    return (n < 10 ? "0" : "") + n;
}

function todayOf(date) {
    return { year: date.getFullYear(), month: date.getMonth() + 1, day: date.getDate() };
}

function daysInMonth(year, month) {
    return new Date(Date.UTC(year, month, 0)).getUTCDate();
}

function isoDate(year, month, day) {
    return year + "-" + pad2(month) + "-" + pad2(day);
}

function weekdayName(year, month, day, lang) {
    var names = _lang(lang) === "pl" ? WEEKDAY_NAMES_PL : WEEKDAY_NAMES_EN;
    return names[new Date(Date.UTC(year, month - 1, day)).getUTCDay()];
}

function monthName(month, lang) {
    var names = _lang(lang) === "pl" ? MONTH_NAMES_PL : MONTH_NAMES_EN;
    return names[month - 1];
}

function monthTitle(year, month, lang) {
    return monthName(month, lang) + " " + year;
}

// ---- navigation -------------------------------------------------------------

function monthIndex(year, month) {
    return year * 12 + (month - 1);
}

function shiftMonth(year, month, delta) {
    var index = monthIndex(year, month) + delta;
    return { year: Math.floor(index / 12), month: index % 12 + 1 };
}

function compareMonths(a, b) {
    return monthIndex(a.year, a.month) - monthIndex(b.year, b.month);
}

// Shifts a "YYYY-MM-DD" date by delta days (UTC arithmetic, so DST cannot
// skew the result). Returns null for malformed or non-existent dates.
function shiftDayIso(iso, delta) {
    var match = typeof iso === "string" ? /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso) : null;
    if (!match) {
        return null;
    }
    var time = Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
    var base = new Date(time);
    // Round-trip check rejects overflow dates such as 2026-02-30.
    if (base.getUTCFullYear() !== Number(match[1])
        || base.getUTCMonth() !== Number(match[2]) - 1
        || base.getUTCDate() !== Number(match[3])) {
        return null;
    }
    var shifted = new Date(time + delta * 86400000);
    return isoDate(shifted.getUTCFullYear(), shifted.getUTCMonth() + 1, shifted.getUTCDate());
}

// minIso and maxIso are "YYYY-MM-DD" strings or null (no limit); ISO dates
// compare chronologically as plain strings.
function canShiftDay(iso, delta, minIso, maxIso) {
    var target = shiftDayIso(iso, delta);
    if (target === null) {
        return false;
    }
    if (minIso && target < minIso) {
        return false;
    }
    if (maxIso && target > maxIso) {
        return false;
    }
    return true;
}

// min and max are {year, month} or null (no limit). Shifting by a year: delta = +-12.
function canShiftMonth(year, month, delta, min, max) {
    var target = shiftMonth(year, month, delta);
    if (min && compareMonths(target, min) < 0) {
        return false;
    }
    if (max && compareMonths(target, max) > 0) {
        return false;
    }
    return true;
}

// ---- formatting ----------------------------------------------------------

function groupThousands(digits) {
    return digits.replace(/\B(?=(\d{3})+(?!\d))/g, NBSP);
}

function formatNumber(value, decimals, lang) {
    var fixed = Math.abs(value).toFixed(decimals);
    var parts = fixed.split(".");
    var separator = _lang(lang) === "pl" ? "," : ".";
    var text = groupThousands(parts[0]) + (parts.length > 1 ? separator + parts[1] : "");
    return (value < 0 && Number(fixed) !== 0 ? "-" : "") + text;
}

function isNumber(value) {
    return typeof value === "number" && isFinite(value);
}

// Epoch seconds -> local "HH:MM" (used for the time of today's max power).
function formatHhMm(epochSeconds) {
    if (!isNumber(epochSeconds)) {
        return "--:--";
    }
    var date = new Date(epochSeconds * 1000);
    return pad2(date.getHours()) + ":" + pad2(date.getMinutes());
}

function formatKwh(kwh, lang) {
    if (!isNumber(kwh)) {
        return tr(lang, "no data");
    }
    var text = formatNumber(round2(kwh), 2, lang) + NBSP + "kWh";
    if (kwh > 0 && kwh < 0.1) {
        // for small values, show Wh as well (the cloud reports energy in 10 Wh steps)
        text += " (" + Math.round(kwh * 1000) + NBSP + "Wh)";
    }
    return text;
}

function formatMoney(value, symbol, lang) {
    if (!isNumber(value)) {
        return "—";
    }
    return formatNumber(round2(value), 2, lang) + (symbol ? NBSP + symbol : "");
}

// ---- costs ----------------------------------------------------------------

function isValidPrice(price) {
    return isNumber(price) && price >= 0;
}

function dayCost(kwh, price) {
    if (!isNumber(kwh) || !isValidPrice(price)) {
        return null;
    }
    return round2(kwh * price);
}

// ---- rows and summaries --------------------------------------------------

// days: [{date: "YYYY-MM-DD", kwh}] from /history/month. Returns a row for every day
// of the month up to and including today (future days are skipped), ascending.
function buildRows(year, month, days, price, today, lang) {
    var byDate = {};
    for (var i = 0; i < days.length; ++i) {
        if (isNumber(days[i].kwh)) {
            byDate[days[i].date] = days[i].kwh;
        }
    }
    var relation = compareMonths({ year: year, month: month }, { year: today.year, month: today.month });
    var last = daysInMonth(year, month);
    if (relation > 0) {
        last = 0;
    } else if (relation === 0) {
        last = Math.min(last, today.day);
    }
    var rows = [];
    for (var day = 1; day <= last; ++day) {
        var iso = isoDate(year, month, day);
        var has = byDate.hasOwnProperty(iso);
        var kwh = has ? byDate[iso] : null;
        rows.push({
            date: iso,
            day: day,
            weekday: weekdayName(year, month, day, lang),
            kwh: kwh,
            cost: dayCost(kwh, price),
            hasData: has,
            isToday: relation === 0 && day === today.day
        });
    }
    return rows;
}

// months: [{month, kwh}] from /history/year. Always 12 rows; future months have isFuture.
function buildYearRows(year, months, price, today, lang) {
    var byMonth = {};
    for (var i = 0; i < months.length; ++i) {
        if (isNumber(months[i].kwh)) {
            byMonth[months[i].month] = months[i].kwh;
        }
    }
    var rows = [];
    for (var month = 1; month <= 12; ++month) {
        var relation = compareMonths({ year: year, month: month }, { year: today.year, month: today.month });
        var has = byMonth.hasOwnProperty(month);
        var kwh = has ? byMonth[month] : null;
        rows.push({
            month: month,
            name: monthName(month, lang),
            kwh: kwh,
            cost: dayCost(kwh, price),
            hasData: has,
            isCurrent: relation === 0,
            isFuture: relation > 0
        });
    }
    return rows;
}

// hours: [{hour, kwh}] from /history/day. Always 24 rows (0-23); an hour
// without a numeric kWh is "no data" (hasData false), never a measured zero.
function buildHourRows(hours, price) {
    var byHour = {};
    if (Array.isArray(hours)) {
        for (var i = 0; i < hours.length; ++i) {
            var entry = hours[i];
            if (entry && isNumber(entry.hour) && Math.floor(entry.hour) === entry.hour
                && entry.hour >= 0 && entry.hour <= 23 && isNumber(entry.kwh)) {
                byHour[entry.hour] = entry.kwh;
            }
        }
    }
    var rows = [];
    for (var hour = 0; hour < 24; ++hour) {
        var has = byHour.hasOwnProperty(hour);
        var kwh = has ? byHour[hour] : null;
        rows.push({
            hour: hour,
            label: pad2(hour) + ":00",
            kwh: kwh,
            cost: dayCost(kwh, price),
            hasData: has,
            isFuture: false
        });
    }
    return rows;
}

// Summary of day or month rows. We sum in hundredths of kWh to avoid floating-point
// errors (0.1 + 0.2 = 0.3). With no data at all the totals are null, not zero.
function summarize(rows, price) {
    var hundredths = 0;
    var count = 0;
    var missing = 0;
    var peak = null;
    for (var i = 0; i < rows.length; ++i) {
        var row = rows[i];
        if (row.hasData) {
            hundredths += Math.round(row.kwh * 100);
            count += 1;
            // ">=" so ties resolve to the most recent row: for today the
            // cloud reports coarse 0.01 kWh steps, and the peak hour is
            // more useful as the latest hour that reached the maximum.
            if (peak === null || row.kwh >= peak.kwh) {
                peak = row;
            }
        } else if (!row.isFuture) {
            missing += 1;
        }
    }
    var total = count > 0 ? hundredths / 100 : null;
    return {
        totalKwh: total,
        totalCost: total !== null && isValidPrice(price) ? round2(total * price) : null,
        count: count,
        missing: missing,
        averageKwh: count > 0 ? round2(total / count) : null,
        peak: peak
    };
}
