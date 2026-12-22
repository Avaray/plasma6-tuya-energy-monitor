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
var NBSP = "\u00a0";

// Polish translations keyed by the English source string (the same strings
// the QML layer passes to tr()). Placeholders %1, %2, ... keep their numbers.
var STRINGS_PL = {
    "%1 %2/kWh": "%1 %2/kWh",
    "Also save the password in the widget (not recommended)": "Zapisz hasło także w widgecie (niezalecane)",
    "Avg/day": "Śr./dzień",
    "Avg/month": "Śr./miesiąc",
    "Backend address:": "Adres backendu:",
    "Backend does not respond": "Backend nie odpowiada",
    "Backend error (HTTP %1)": "Błąd backendu (HTTP %1)",
    "Backend is restarting… wait a few seconds and refresh the widget.": "Backend jest restartowany… poczekaj kilka sekund i odśwież widget.",
    "Backend offline": "Backend offline",
    "Back to month view": "Wróć do widoku miesiąca",
    "Changing the address, login or password in the fields above sends nothing — click “Save to backend”.": "Zmiana adresu, loginu lub hasła w polach powyżej nic nie wysyła — kliknij „Zapisz w backendzie”.",
    "Chart 100% scale (W, 0 = auto):": "Skala 100% wykresu (W, 0 = auto):",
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
    "General": "Ogólne",
    "History window height (px):": "Wysokość okna historii (px):",
    "History window width (px):": "Szerokość okna historii (px):",
    "Invalid backend response": "Nieprawidłowa odpowiedź backendu",
    "Language:": "Język:",
    "live: %1 · cloud: %2": "live: %1 · chmura: %2",
    "Login (e-mail):": "Login (e-mail):",
    "missing: %1": "brak: %1",
    "Next month": "Następny miesiąc",
    "Next year": "Następny rok",
    "No connection to backend": "Brak połączenia z backendem",
    "No data for this month": "Brak danych dla tego miesiąca",
    "no data": "brak danych",
    "none": "brak",
    "No readings from the socket": "Brak odczytów z gniazdka",
    "No readings in this period": "Brak odczytów w tym okresie",
    "No saved data": "Brak zapisanych danych",
    "Number of bars in the icon:": "Liczba słupków w ikonie:",
    "Password:": "Hasło:",
    "Previous month": "Poprzedni miesiąc",
    "Previous year": "Poprzedni rok",
    "Price per 1 kWh:": "Cena za 1 kWh:",
    "Reading refresh (s):": "Odświeżanie odczytów (s):",
    "Refresh data": "Odśwież dane",
    "Restart backend": "Uruchom ponownie backend",
    "Restart backend after saving": "Restartuj backend po zapisie",
    "Saved to the backend. The address and login take effect after a backend restart.": "Zapisano w backendzie. Adres i login zadziałają po restarcie backendu.",
    "Save to backend": "Zapisz w backendzie",
    "Show all months in the year": "Pokaż wszystkie miesiące w roku",
    "Socket address (IP):": "Adres gniazdka (IP):",
    "(socket offline)": "(gniazdko offline)",
    "Socket offline": "Gniazdko offline",
    "Socket online": "Gniazdko online",
    "Timed out waiting for backend": "Przekroczono czas oczekiwania na backend",
    "Today: %1%2": "Dziś: %1%2",
    "Total: %1": "Suma: %1",
    "Total: no data": "Suma: brak danych",
    "Try again": "Spróbuj ponownie",
    "Unknown cloud error": "Nieznany błąd chmury",
    "Warning: the checked password will be saved in the widget configuration as plain text. Any local process and any backup of the user profile will be able to read it. Without the check, the password goes only to the backend KWallet and the field will be cleared.": "Uwaga: zaznaczone hasło zostanie zapisane w konfiguracji widgetu jako tekst jawny. Każdy lokalny proces oraz kopia zapasowa profilu użytkownika będą mogły je odczytać. Bez zaznaczenia hasło trafia wyłącznie do KWallet backendu i pole zostanie wyczyszczone."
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
            if (peak === null || row.kwh > peak.kwh) {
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
