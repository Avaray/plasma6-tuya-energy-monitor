.pragma library

/*
    Logika widoku historii (PLAN.md, etap 6): nawigacja po miesiącach, wiersze dni,
    koszty i podsumowania. Czyste funkcje bez zależności od QML i Plasmy, dzięki
    czemu da się je testować poza Plasmą (widget/tests/test_history_js.py).

    Zasady:
    - w bazie trzymamy kWh, a koszt liczymy tutaj jako kWh * cena (PLAN.md §3),
    - brak danych (null) to nie zero: dzień bez wpisu ma kwh = null i cost = null,
    - koszt miesiąca to suma kWh * cena, a nie suma zaokrąglonych kosztów dni,
    - "dzisiaj" przekazuje wywołujący jako {year, month, day}, więc wynik nie
      zależy od zegara.
*/

var MONTH_NAMES = ["styczeń", "luty", "marzec", "kwiecień", "maj", "czerwiec",
                   "lipiec", "sierpień", "wrzesień", "październik", "listopad", "grudzień"];
var WEEKDAY_NAMES = ["nd", "pn", "wt", "śr", "cz", "pt", "sb"];
var NBSP = "\u00a0";

// ---- daty ------------------------------------------------------------------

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

function weekdayName(year, month, day) {
    return WEEKDAY_NAMES[new Date(Date.UTC(year, month - 1, day)).getUTCDay()];
}

function monthName(month) {
    return MONTH_NAMES[month - 1];
}

function monthTitle(year, month) {
    return monthName(month) + " " + year;
}

// ---- nawigacja -------------------------------------------------------------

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

// min i max to {year, month} albo null (brak ograniczenia). Przesunięcie o rok: delta = +-12.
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

// ---- formatowanie ----------------------------------------------------------

function groupThousands(digits) {
    return digits.replace(/\B(?=(\d{3})+(?!\d))/g, NBSP);
}

function formatNumber(value, decimals) {
    var fixed = Math.abs(value).toFixed(decimals);
    var parts = fixed.split(".");
    var text = groupThousands(parts[0]) + (parts.length > 1 ? "," + parts[1] : "");
    return (value < 0 && Number(fixed) !== 0 ? "-" : "") + text;
}

function isNumber(value) {
    return typeof value === "number" && isFinite(value);
}

function formatKwh(kwh) {
    if (!isNumber(kwh)) {
        return "brak danych";
    }
    var text = formatNumber(round2(kwh), 2) + NBSP + "kWh";
    if (kwh > 0 && kwh < 0.1) {
        // przy małych wartościach dokładniej w Wh (chmura podaje energię co 10 Wh)
        text += " (" + Math.round(kwh * 1000) + NBSP + "Wh)";
    }
    return text;
}

function formatMoney(value, symbol) {
    if (!isNumber(value)) {
        return "—";
    }
    return formatNumber(round2(value), 2) + (symbol ? NBSP + symbol : "");
}

// ---- koszty ----------------------------------------------------------------

function isValidPrice(price) {
    return isNumber(price) && price >= 0;
}

function dayCost(kwh, price) {
    if (!isNumber(kwh) || !isValidPrice(price)) {
        return null;
    }
    return round2(kwh * price);
}

// ---- wiersze i podsumowania --------------------------------------------------

// days: [{date: "YYYY-MM-DD", kwh}] z /history/month. Zwraca wiersz dla każdego dnia
// miesiąca do dzisiaj włącznie (dni z przyszłości pomijamy), rosnąco.
function buildRows(year, month, days, price, today) {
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
            weekday: weekdayName(year, month, day),
            kwh: kwh,
            cost: dayCost(kwh, price),
            hasData: has,
            isToday: relation === 0 && day === today.day
        });
    }
    return rows;
}

// months: [{month, kwh}] z /history/year. Zawsze 12 wierszy; przyszłe miesiące mają isFuture.
function buildYearRows(year, months, price, today) {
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
            name: monthName(month),
            kwh: kwh,
            cost: dayCost(kwh, price),
            hasData: has,
            isCurrent: relation === 0,
            isFuture: relation > 0
        });
    }
    return rows;
}

// Podsumowanie wierszy dni albo miesięcy. Sumujemy w setnych kWh, żeby uniknąć błędów
// zmiennoprzecinkowych (0,1 + 0,2 = 0,3). Bez żadnych danych sumy to null, nie zero.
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
