# Retrieving energy consumption from a LEDVANCE / Tuya smart plug

Documentation for a person developing a project to obtain household energy consumption data and calculate its cost.

The project uses the **unofficial Tuya mobile API**, the same one used by the LEDVANCE SMART+ app. Thanks to this, historical data (hours, days, months, year, grand total) is retrieved from the Tuya cloud, without the need for continuous local measurement and without a dedicated logger running 24/7.

> Note: this is not the manufacturer's official API. Action names, limits and the login method may change without notice. The code must be treated as an unofficial integration, robust against network errors and query limits.

---

## 1. What has been established

### The device

- Tested device: **LEDVANCE AC28208** (smart plug with energy metering).
- The device is paired with the LEDVANCE SMART+ app and operates on the home network.
- Retrieving statistics from the cloud mainly requires the device's `devId`.
- The IP address on the local network and the `local_key` are only needed for local communication (e.g. TinyTuya); they are **not needed** to retrieve statistics from the cloud.

### Where the historical data lives

- Consumption history **is not stored in the plug itself**.
- The plug reports energy increments to the Tuya cloud.
- The mobile app downloads charts and totals from the cloud via the mobile API.
- Therefore, after logging in to a LEDVANCE/Tuya account, we can retrieve the same statistics programmatically.

### The most important parameter: DP 17

In a Tuya device, data is described as so-called Data Points (DPs).

For this plug:

|  DP | Meaning   | Notes                                                                                                                                            |
| --: | --------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
|   1 | on / off  | relay state                                                                                                                                      |
|  17 | `add_ele` | energy increment reported to the cloud; this is the DP used in the statistics                                                                    |
|  18 | current   | local read-out; confirmed scale `mA` (`/ 1000`, e.g. `146` → `0.146 A`)                                                                          |
|  19 | power     | local read-out; confirmed scale `0.1 W` (`/ 10`, e.g. `265` → `26.5 W`)                                                                          |
|  20 | voltage   | local read-out; confirmed scale `0.1 V` (`/ 10`, e.g. `2428` → `242.8 V`); the plug can send a partial response without DP 20 (only changed DPs) |

In the cloud statistics we use:

```python
"dpId": 17
"type": "sum"
```

Statistics results are returned in **kWh**, as strings, e.g. `"0.04"`, i.e. 0.04 kWh = 40 Wh.

An important consequence: the cloud rounds results to `0.01 kWh`, i.e. **10 Wh**. With a small load, e.g. 20-40 W, hourly data will jump in coarse steps. That is sufficient for daily, weekly and monthly reports. Exact measurement every few seconds would require a separate local measurement.

---

## 2. Which repository files are needed

The basis is the repository:

```text
https://github.com/FlagX/ha-ledvance-tuya-resync-localkey
```

We do not need the entire repository just to retrieve statistics. Only the login and request-signing layer for the Tuya mobile API is needed.

### Required files

```text
pyscript_modules/
  tuya/
    __init__.py
    api.py
    const.py
    exceptions.py
```

Purpose of the files:

| File                                  | What it is for                                                                                  |
| ------------------------------------- | ----------------------------------------------------------------------------------------------- |
| `pyscript_modules/tuya/api.py`        | the main `TuyaAPI` class; login, HMAC request signing, session handling, the `_api()` method    |
| `pyscript_modules/tuya/const.py`      | constants: API endpoint, client ID, OEM app secret key, user agent, country code, app device ID |
| `pyscript_modules/tuya/exceptions.py` | exceptions used by `api.py`, e.g. failed login and expired session                              |
| `pyscript_modules/tuya/__init__.py`   | Python package file; leave it in place even if empty                                            |

### Optional / helper files

| File                  | Whether needed                                                                                                            |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| `print-local-keys.py` | optional; useful for discovering devices on the account, their `devId` and `local_key`                                    |
| `energia_wszystko.py` | our reporting script; generates the files `dzis.txt`, `wczoraj.txt`, `tydzien.txt`, `miesiac.txt`, `rok.txt`, `total.txt` |
| `statystyki.py`       | test script for checking individual API actions                                                                           |
| `energia.py`          | earlier version of the report for a single period; when run frequently it may trigger the login limit                     |

### Files not needed for statistics

| File / directory                            | Why not                                                                                  |
| ------------------------------------------- | ---------------------------------------------------------------------------------------- |
| `pyscript/sync_tuya_keys.py`                | this is an integration for Home Assistant / pyscript; not needed for a standalone script |
| files related exclusively to Home Assistant | the reports project runs as a plain Python script                                        |
| local CSV logger                            | unnecessary if the cloud statistics are sufficient                                       |

### Minimal project structure

```text
projekt-energii/
  README.md
  energia_wszystko.py
  pyscript_modules/
    tuya/
      __init__.py
      api.py
      const.py
      exceptions.py
```

Optionally, for initial device discovery:

```text
  print-local-keys.py
```

---

## 3. Requirements

- Python 3
- a LEDVANCE SMART+ / Tuya account with the plug added
- internet access
- Python libraries:
  - `requests`
  - `pycryptodome`

Installation without a venv, as was done in the project:

```bash
pip3 install --break-system-packages requests pycryptodome
```

If the project is to be developed further by other people, it is worth considering a proper virtual environment, but the current way of working does not require one.

---

## 4. Configuration

### Login credentials

The script reads login credentials from environment variables:

```bash
export LEDVANCE_USERNAME="your@email"
export LEDVANCE_PASSWORD="your-password"
```

They can be appended to `~/.bashrc`, and then reload that file:

```bash
. ~/.bashrc
```

If the variables are not set, the script will ask for the email and password interactively.

> Do not commit a real password, `local_key` or other secrets to the repository.

### Country code

In the original `const.py` there is:

```python
TUYA_COUNTRY_CODE = 43
```

That is the code for Austria. For Poland we use **48**. In our scripts we pass it directly to the constructor:

```python
api = TuyaAPI(username, password, country_code=48)
```

Thanks to this there is no need to modify the library just for the country code.

### Time zone

In the original `api.py` there is the following time zone:

```text
America/Sao_Paulo
```

We changed it to:

```bash
sed -i 's#America/Sao_Paulo#Europe/Warsaw#' pyscript_modules/tuya/api.py
```

In tests, the hours came out consistent with Polish time anyway, probably because the server takes the device/account time zone, but `Europe/Warsaw` is the more correct value for this project.

### Device ID

In the scripts you need to set `DEV_ID`, i.e. the identifier of the plug in the Tuya cloud:

```python
DEV_ID = "ENTER_YOUR_PLUG_DEV_ID_HERE"
```

`devId` can be found, among other ways, with `print-local-keys.py`, which after logging in lists the devices on the account.

---

## 5. How the library works

The most important class is `TuyaAPI` from the file:

```python
from pyscript_modules.tuya.api import TuyaAPI
```

Creating the object and logging in:

```python
api = TuyaAPI(username, password, country_code=48)
api.login()
```

After logging in, the library stores the session identifier (`sid`) and appends it to subsequent queries.

To call actions of the mobile API we use the method:

```python
wynik = api._api({"action": "NAZWA_AKCJI"}, dane_jako_slownik)
```

The `_api()` method:

1. converts `action` to the parameter `a`,
2. selects the API version for the action or uses the default version,
3. appends the mobile app parameters, e.g. `clientId`, `deviceId`, `appVersion`, `timeZoneId`,
4. appends `sid` if the query requires logging in,
5. signs the query,
6. sends a `POST` to the endpoint:

```text
https://a1.tuyaeu.com/api.json
```

7. if the session has expired, it tries to log in again.

The `a1.tuyaeu.com` endpoint is the European one. For other regions Tuya uses other hosts, but this project works on a European account.

---

## 6. API actions for energy statistics

All of the following actions concern `dpId = 17` and `type = "sum"`.

### Grand total

Action:

```text
tuya.m.dp.stat.total
```

Parameters:

```python
{
    "devId": DEV_ID,
    "dpId": 17,
    "type": "sum",
}
```

Example response:

```json
{
  "time": 1707841280,
  "total": "0.04"
}
```

Interpretation: `0.04 kWh` has been collected since the beginning.

### Days in a date range

Action:

```text
tuya.m.dp.stat.days.list
```

Parameters:

```python
{
    "devId": DEV_ID,
    "dpId": 17,
    "type": "sum",
    "startDay": "20261201",
    "endDay": "20261220",
}
```

Date format: `YYYYMMDD`.

Example response:

```json
{
  "days": ["12-20"],
  "total": "0.04",
  "values": ["0.04"]
}
```

Notes:

- `days` and `values` are lists of the same length.
- Days with no data may not appear in the response.
- If the device was added today, earlier days may be empty or absent.
- For the weekly report we download the last 7 days as a date range.
- For the monthly report we download the range from the first day of the month to today.

### Hours for a single day

Action:

```text
tuya.m.dp.rang.stat.hour.list
```

Parameters:

```python
{
    "devId": DEV_ID,
    "dpId": 17,
    "type": "sum",
    "date": "20261220",
    "auto": 1,
}
```

Example response:

```json
{
  "2026122014": "0.02",
  "2026122015": "0.03"
}
```

Interpretation of the keys:

```text
2026122014 = 2026-12-20, hour 14:00
2026122015 = 2026-12-20, hour 15:00
```

Note on rounding: the sum of the hours may differ slightly from the daily sum, e.g. hours `0.02 + 0.03 = 0.05`, while the day is `0.04`. This is the effect of rounding each value to `0.01 kWh`.

### Months in a range

Action:

```text
tuya.m.dp.rang.stat.month.list
```

Parameters:

```python
{
    "devId": DEV_ID,
    "dpId": 17,
    "type": "sum",
    "startMonth": "202601",
    "endMonth": "202612",
    "auto": 1,
}
```

Month format: `YYYYMM`.

Example response:

```json
{
  "min": "202612",
  "result": {
    "202601": "0",
    "202602": "0",
    "202612": "0.04"
  }
}
```

For the yearly report we download the months from January to December of the current year and skip zero months in the printout, but include them in the sum.

Confirmed on a real account (`probe-cloud`, 2026-12-21): the `min` field indicates the first month with data (`"202612"`), whereas all earlier months in `result` have the value `"0"`.

---

## 7. How to calculate consumption and cost

The API returns energy in **kWh** as a string. First convert it to `float`:

```python
kwh = float(wartosc_z_api)
```

Conversion to Wh:

```python
wh = kwh * 1000
```

Cost:

```python
koszt_pln = kwh * cena_za_kwh
```

Example: price `1.30 PLN/kWh`, consumption `0.04 kWh`:

```text
0.04 * 1.30 = 0.052 PLN, after rounding 0.05 PLN
```

Formatting used in the reports:

```python
f"{etykieta}: {kwh:.2f} kWh ({kwh * 1000:.0f} Wh), cost {kwh * cena:.2f} PLN"
```

Example line:

```text
2026-12-20: 0.04 kWh (40 Wh), cost 0.05 PLN
```

### What can be calculated

Based on the downloaded data you can calculate, among other things:

- consumption today,
- consumption yesterday,
- consumption over the last 7 days,
- consumption in the current month,
- consumption in the current year,
- consumption since the device started operating,
- the cost for each of the above periods,
- today's consumption broken down by hours,
- average daily consumption in the week/month,
- a forecast of the monthly cost based on the daily average,
- a comparison of months in the year.

Example of an average and a forecast:

```python
srednia_dzienna_kwh = suma_miesiaca_kwh / liczba_dni_z_danymi
prognoza_miesiaca_kwh = srednia_dzienna_kwh * liczba_dni_w_miesiacu
prognoza_kosztu = prognoza_miesiaca_kwh * cena_za_kwh
```

Care is needed with days without data: a missing day in the API response does not always mean exactly zero in the physical sense; it may also mean that the device had not yet been added to the account or was not reporting data.

---

## 8. The finished reports script

The project's main script is:

```bash
python3 energia_wszystko.py --cena 1.30
```

It works as follows:

1. it logs in once,
2. it downloads the data for today and the hours,
3. it downloads yesterday,
4. it downloads the last 7 days,
5. it downloads the current month,
6. it downloads the current year,
7. it downloads the grand total,
8. it saves the results to text files.

Output files:

```text
dzis.txt
wczoraj.txt
tydzien.txt
miesiac.txt
rok.txt
total.txt
```

Example result:

```text
--- dzis.txt
2026-12-20: 0.04 kWh (40 Wh), cost 0.05 PLN
  14:00  0.02 kWh
  15:00  0.03 kWh
--- wczoraj.txt
2026-12-19: 0.00 kWh (0 Wh), cost 0.00 PLN
--- tydzien.txt
12-20: 0.04 kWh (40 Wh), cost 0.05 PLN
7-day total: 0.04 kWh (40 Wh), cost 0.05 PLN
--- miesiac.txt
12-20: 0.04 kWh (40 Wh), cost 0.05 PLN
Month total: 0.04 kWh (40 Wh), cost 0.05 PLN
--- rok.txt
2026-12: 0.04 kWh (40 Wh), cost 0.05 PLN
Year total: 0.04 kWh (40 Wh), cost 0.05 PLN
--- total.txt
From the beginning: 0.04 kWh (40 Wh), cost 0.05 PLN
```

The price is the `--cena` parameter. If it is not supplied, the report will show only kWh and Wh.

---

## 9. Query limit: very important

Tuya limits the frequency of logging in. When running a separate script for each period, e.g. in a loop:

```bash
for okres in dzis wczoraj tydzien miesiac rok total; do
    python3 energia.py "$okres" --cena 1.10 | tee "$okres.txt"
done
```

the following error appeared:

```text
REQUEST_TOO_FREQUENTLY_PLEASE_TRY_AGAIN_LATER
```

Reason: each run logged in again from scratch. Several logins within a few seconds exceed the limit.

Rules for further development:

- log in once per program run,
- download all the needed periods in one process,
- take short pauses between queries; in our script `PAUZA = 2` seconds,
- do not run the report every minute,
- cron once an hour or once a day is safe,
- after a limit error, wait at least a minute.

Example of an hourly cron job:

```cron
0 * * * * cd /home/dav/PROJECTS/gniazdo/ha-ledvance-tuya-resync-localkey && LEDVANCE_USERNAME="your@email" LEDVANCE_PASSWORD="your-password" /usr/bin/python3 energia_wszystko.py --cena 1.30 >> energia.log 2>&1
```

The path and the login credentials must be adapted to your own environment.

---

## 10. Discovering devices on the account

If we do not know the `devId`, we can use the script from the repository:

```bash
python3 print-local-keys.py
```

The script:

1. asks for the email and password or reads the environment variables,
2. logs in to the mobile API,
3. downloads the groups/locations,
4. lists the devices,
5. prints the name, `device id` and `local key`.

For the statistics we need the `device id`. The `local key` is a secret for local communication and must not be published. If the `local_key` leaks, it can be changed by re-pairing the device.

Note: `print-local-keys.py` in its original version may use the country code from `const.py`. If logging in does not work for Poland, set the country code to `48` or pass it analogously as in our scripts.

---

## 11. Minimal API usage example

The example below shows just the idea of downloading the grand total and the days in a range:

```python
#!/usr/bin/env python3

import getpass
import os

from pyscript_modules.tuya.api import TuyaAPI

DEV_ID = "ENTER_YOUR_PLUG_DEV_ID_HERE"

username = os.getenv("LEDVANCE_USERNAME") or input("LEDVANCE email: ")
password = os.getenv("LEDVANCE_PASSWORD") or getpass.getpass("LEDVANCE password: ")

api = TuyaAPI(username, password, country_code=48)
api.login()

total = api._api(
    {"action": "tuya.m.dp.stat.total"},
    {"devId": DEV_ID, "dpId": 17, "type": "sum"},
)
print("Total kWh:", float(total["total"]))

dni = api._api(
    {"action": "tuya.m.dp.stat.days.list"},
    {
        "devId": DEV_ID,
        "dpId": 17,
        "type": "sum",
        "startDay": "20261201",
        "endDay": "20261220",
    },
)
print(dni)
```

---

## 12. Possible errors and their interpretation

| Symptom                                         | Probable cause                                                             | What to do                                                                    |
| ----------------------------------------------- | -------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| `REQUEST_TOO_FREQUENTLY_PLEASE_TRY_AGAIN_LATER` | logging in too frequently                                                  | wait, log in once, add pauses, run less frequently                            |
| login error                                     | wrong email/password or wrong country code                                 | check the credentials; for Poland use `country_code=48`                       |
| empty list of days                              | no data in the range, or the device was only just added                    | check the date range and the date the device was added                        |
| all zeros                                       | the device consumed no energy, or the statistic has not been collected yet | wait, check the load and the app                                              |
| the sum of the hours differs from the day       | rounding to 0.01 kWh                                                       | normal for small values                                                       |
| `API_NOT_FOUND` / `ILLEGAL_ACCESS`              | the action is unavailable for the OEM account, or the API has changed      | check other actions, compare with the app, possibly analyse the app's traffic |
| missing module `requests` / `Crypto`            | missing libraries                                                          | install `requests` and `pycryptodome`                                         |

---

## 13. Security

- Do not publish the password for the LEDVANCE/Tuya account.
- Do not publish the `local_key`.
- `devId` on its own is less sensitive than the password and `local_key`, but it is still better not to put it into public repositories without need.
- The output files `*.txt` with reports are usually not secrets, but they reveal household energy consumption patterns.
- If the project goes into git, add at least the files with secrets and logs to `.gitignore`, e.g. `.env`, `*.log`, and possibly the report files `*.txt` if they are not to be versioned.

Example `.gitignore`:

```gitignore
.env
*.log
__pycache__/
dzis.txt
wczoraj.txt
tydzien.txt
miesiac.txt
rok.txt
total.txt
```

---

## 14. Summary for the next person

The shortest path to a working setup:

1. Keep from the repository only the `pyscript_modules/tuya/` directory with the files `api.py`, `const.py`, `exceptions.py`, `__init__.py`.
2. Add your own script, e.g. `energia_wszystko.py`.
3. Set the plug's `DEV_ID`.
4. Set the variables `LEDVANCE_USERNAME` and `LEDVANCE_PASSWORD`.
5. Log in via `TuyaAPI(username, password, country_code=48)`.
6. Download statistics with the actions `tuya.m.dp.stat.*` and `tuya.m.dp.rang.stat.*` for `dpId=17`, `type="sum"`.
7. Treat the results as kWh, calculate the cost as `kWh * cena_za_kWh`.
8. Remember the login limit: one login, pauses between queries, no frequent runs.
