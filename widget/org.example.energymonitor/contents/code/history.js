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

var MONTH_NAMES = ["January", "February", "March", "April", "May", "June",
                   "July", "August", "September", "October", "November", "December"];
// Currency symbols for the settings dropdown (in the user's source list
// order). The ComboBox in configGeneral.qml uses this array.
var CURRENCIES = ["€", "$", "£", "CHF", "kr.", "Kč", "Ft.", "zł",
                  "₺", "₴", "₸", "Rbl", "лв."];
var WEEKDAY_NAMES = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];
var NBSP = "\u00a0";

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

function weekdayName(year, month, day) {
    return WEEKDAY_NAMES[new Date(Date.UTC(year, month - 1, day)).getUTCDay()];
}

function monthName(month) {
    return MONTH_NAMES[month - 1];
}

function monthTitle(year, month) {
    return monthName(month) + " " + year;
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

function formatNumber(value, decimals) {
    var fixed = Math.abs(value).toFixed(decimals);
    var parts = fixed.split(".");
    var text = groupThousands(parts[0]) + (parts.length > 1 ? "." + parts[1] : "");
    return (value < 0 && Number(fixed) !== 0 ? "-" : "") + text;
}

function isNumber(value) {
    return typeof value === "number" && isFinite(value);
}

function formatKwh(kwh) {
    if (!isNumber(kwh)) {
        return "no data";
    }
    var text = formatNumber(round2(kwh), 2) + NBSP + "kWh";
    if (kwh > 0 && kwh < 0.1) {
        // for small values, show Wh as well (the cloud reports energy in 10 Wh steps)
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

// months: [{month, kwh}] from /history/year. Always 12 rows; future months have isFuture.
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
