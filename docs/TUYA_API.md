# Retrieving energy consumption from a LEDVANCE / Tuya smart plug

Research notes behind this project: how to obtain household energy consumption data from the cloud and calculate its cost. The facts below are what the shipped backend in `backend/energy_backend/` is built on; see [PROJECT.md](PROJECT.md) for the full project documentation.

The project uses the **unofficial Tuya mobile API**, the same one used by the LEDVANCE SMART+ app. Thanks to this, historical data (days, months, year, grand total) is retrieved from the Tuya cloud, without the need for continuous local measurement and without a dedicated logger running 24/7.

> Note: this is not the manufacturer's official API. Action names, limits and the login method may change without notice. The code must be treated as an unofficial integration, robust against network errors and query limits.
>
> Some scripts from the early research phase described in older revisions of this document (text reports under `dzis.txt`/`miesiac.txt`/…, a device-discovery helper) were never part of this repository and are no longer shipped in any form — the sections below describe only what exists here today.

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

An important consequence: the cloud rounds results to `0.01 kWh`, i.e. **10 Wh**. With a small load, e.g. 20-40 W, hourly data will jump in coarse steps. That is sufficient for the daily, monthly and yearly views. Exact measurement every few seconds would require a separate local measurement (the live LAN readout, §1).

---

## 2. Which files of the upstream repository are vendored here

The login layer is based on the `pyscript_modules/tuya/` module from [racinmat/ha-ledvance-tuya-resync-localkey](https://github.com/racinmat/ha-ledvance-tuya-resync-localkey) by **FlagX** (MIT). Only that login and request-signing layer was taken over — vendored in this repository as `backend/energy_backend/tuya/` (see `backend/energy_backend/tuya/README.md` for the local adaptations and its `LICENSE`):

```text
backend/energy_backend/tuya/
  __init__.py
  api.py
  const.py
  exceptions.py
  LICENSE
  README.md
```

| File       | What it is for                                                                                          |
| ---------- | ------------------------------------------------------------------------------------------------------- |
| `api.py`   | the main `TuyaAPI` class; login, HMAC request signing, session handling, the `_api()` method            |
| `const.py` | constants: API endpoint, client ID, OEM app secret key, user agent, default country code, app device ID |
| `exceptions.py` | exceptions used by `api.py`, e.g. failed login and expired session                               |
| `__init__.py`   | Python package file (relative imports)                                                            |

### Not part of this repository

The upstream Home Assistant / pyscript integration and the helper scripts from the research phase are **not** in this repo and are not needed to retrieve statistics:

- no Home Assistant integration (`pyscript/sync_tuya_keys.py` upstream) — this project is a plain Python backend plus a Plasma widget;
- no device-discovery script (`print-local-keys.py` upstream) — see §10 for how `devId`/`local_key` are obtained instead;
- no standalone text-report scripts — reporting is the backend HTTP API described in [PROJECT.md](PROJECT.md) (§8 below), plus the `probe-cloud` diagnostic (§11).

### Where the vendored layer sits in this project

```text
backend/energy_backend/
  tuya/          # vendored login/API layer (this section)
  cloud.py       # CloudFetcher: statistics actions of §6, one session per process
  history.py     # HistoryService: cache-first answers, pause/backoff queue (§9)
  store.py       # SQLite cache of days/months
  config.py      # config.toml, keyring password (§4)
  local.py       # live LAN polling (DP 18-20, §1)
  server.py      # HTTP API for the widget
  main.py        # wiring: one long-lived backend process
```

---

## 3. Requirements

- Python ≥ 3.11 (the backend uses `tomllib` from the standard library)
- a LEDVANCE SMART+ / Tuya account with the plug added
- internet access (for the cloud history; live readings use the LAN)

The backend runs from a virtual environment (`backend/.venv`, created by `scripts/install.sh` or `scripts/dev.sh setup`) with the pinned dependencies from `backend/requirements.txt`:

- `requests` and `pycryptodome` — the vendored Tuya login layer (§2, §5);
- `tinytuya` — live LAN polling (§1);
- `keyring` — the cloud password in the Secret Service / KWallet (§4).

Do not install these into the system interpreter (`--break-system-packages`): the installer owns the venv, and the service unit (`systemd/energy-backend.service`, with real paths substituted by `install.sh`) starts the backend from it.

---

## 4. Configuration

### Login credentials

The backend reads the account e-mail from `config.toml` (`[cloud] username`, template: `backend/config.example.toml`); the widget settings can update it later via `POST /config` ([PROJECT.md](PROJECT.md), Configuration). The **password is never stored in that file**. Lookup order (`backend/energy_backend/config.py`):

1. the system keyring (Secret Service; KWallet on KDE), service `energy-monitor`, keyed by the account e-mail — store it with `python -m energy_backend.config set-password`, through the installer's prompt, or from the widget settings (`POST /password`);
2. the `LEDVANCE_PASSWORD` environment variable as a fallback — for the systemd user service, put it in `~/.config/energy-monitor/env` (chmod 600, one `LEDVANCE_PASSWORD=…` line; the unit template already references that file).

> Do not commit a real password, `local_key` or other secrets to the repository.

### Country code

In the original `const.py` there is:

```python
TUYA_COUNTRY_CODE = 43
```

That is the code for Austria. For Poland we use **48**. The backend passes it to the constructor from the `[cloud] country_code` config key (default 48 in `backend/config.example.toml`):

```python
api = TuyaAPI(username, password, country_code=48)
```

Thanks to this there is no need to modify the vendored library just for the country code.

### Time zone

The upstream `api.py` sent `America/Sao_Paulo` as `timeZoneId`. The vendored copy in `backend/energy_backend/tuya/api.py` already sends `Europe/Warsaw` (one of the local adaptations listed in `backend/energy_backend/tuya/README.md`) — no `sed` needed.

In tests, the hours came out consistent with Polish time anyway, probably because the server takes the device/account time zone, but `Europe/Warsaw` is the more correct value for this project.

### Device ID

The backend needs `dev_id`, i.e. the identifier of the plug in the Tuya cloud, in the `[device]` section of `config.toml` (template value: `ENTER_YOUR_DEV_ID`); `scripts/install.sh` asks for it interactively on a fresh template. How to obtain it when you do not know it yet: see §10.

---

## 5. How the library works

The most important class is `TuyaAPI` from the vendored module (§2):

```python
from energy_backend.tuya.api import TuyaAPI
```

In the shipped backend, `cloud.py` never constructs it directly: it receives an `api_factory` (wired in `main.py` from the config — username, a password supplier that re-reads the keyring, and `country_code`), so the whole fetcher is testable on a fake (§11 shows the direct usage).

Creating the object and logging in:

```python
api = TuyaAPI(username, password, country_code=48)
api.login()
```

After logging in, the library stores the session identifier (`sid`) and appends it to subsequent queries. `CloudFetcher` logs in lazily on the first query and reuses that one session for the whole process lifetime; on `USER_SESSION_INVALID`/`USER_PASSWD_WRONG` it drops the session so the next attempt re-reads the password (§4, §9).

To call actions of the mobile API we use the method:

```python
result = api._api({"action": "ACTION_NAME"}, data_as_dict)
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

All of the following actions concern `dpId = 17` and `type = "sum"`. The shipped backend (`backend/energy_backend/cloud.py`) uses all of them: the grand total, month-days, day hours and year-months.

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
- The backend downloads a whole month at a time (first day of the month to the last day, or to today for the current month) and caches it; the widget's month view and its "today" summary are both served from that cache.
- Days with no entry are absent from the cache and rendered by the widget as "no data", never as 0.00 kWh (§7).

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

For the year view the backend downloads the months from January to December of the requested year. A month returned as `"0"` before the `min` month is stored as *no data* (`null` in the HTTP API), not as a measured zero — the `min` field is what tells the two apart.

Confirmed on a real account (`probe-cloud`, 2026-12-21): the `min` field indicates the first month with data (`"202612"`), whereas all earlier months in `result` have the value `"0"`.

---

## 7. How to calculate consumption and cost

The API returns energy in **kWh** as a string. The backend (`cloud.py`) converts it to `float` and validates it (finite, non-negative); conversion to Wh is then just:

```python
wh = kwh * 1000
```

Only kWh is stored/served by the backend. **Costs are calculated in the widget**, not in the backend: `history.js` multiplies by the configured `pricePerKwh` and formats with the configured `currencySymbol`. A month total is the rounded kWh sum × price (not a sum of rounded daily costs), so changing the price in the widget settings re-prices the whole visible history instantly, with no cloud queries.

Example: price `1.30 PLN/kWh`, consumption `0.04 kWh`:

```text
0.04 * 1.30 = 0.052 PLN, after rounding 0.05 PLN
2026-12-20: 0.04 kWh (40 Wh), cost 0.05 PLN   (the widget additionally shows < 0.1 kWh in Wh)
```

### What the widget calculates from the downloaded data

- today's and the current month's consumption and cost (tooltip + month view),
- any browsed month: per-day kWh/cost, month total and cost, daily average (`summarize()` in `history.js`: total ÷ number of days *with data*);
- any browsed year: per-month kWh/cost and the year total;
- the lifetime total is available from `GET /history/total`, but the widget does not display it.

Implemented: the hourly breakdown (the widget's day view, fed by `GET /history/day`). Not implemented (possible future ideas, see [PROJECT.md](PROJECT.md) "Known limitations and ideas"): a monthly-cost forecast from the daily average, and month-to-month comparison. The forecast arithmetic would be:

```python
average_daily_kwh = month_total_kwh / days_with_data
forecast_month_kwh = average_daily_kwh * days_in_month
forecast_cost = forecast_month_kwh * price_per_kwh
```

Care is needed with days without data: a missing day in the API response does not always mean exactly zero in the physical sense; it may also mean that the device had not yet been added to the account or was not reporting data. That is why the cache stores only days with data and `null` means "no data", never zero (`store.py`).

---

## 8. How this project retrieves the data today

There is no standalone reports script and no text-file output anymore. The shipped equivalent of the old research script is the long-lived backend:

1. `energy_backend.main` wires one `CloudFetcher` (one Tuya login per process, §5) into the `HistoryService` fetch queue (§9);
2. the widget asks the backend (`GET /history/month`, `/history/year`, `/history/total`, `/history/range` — see [PROJECT.md](PROJECT.md), HTTP API);
3. on a cache miss the backend fetches that period from the cloud (§6) in the background, stores it in SQLite (`store.py`), and answers `loading` until it is ready;
4. the widget displays kWh and calculates costs locally (§7) — the price lives only in the widget settings, so there is no `--cena` parameter anywhere.

For poking at the raw cloud replies directly (diagnostics, verifying values against the LEDVANCE app), the backend ships a probe instead of a report script:

```bash
scripts/dev.sh probe-cloud   # total + current month days + current year months, raw replies
```

The same values reach the user as the widget's month/year views and tooltip summary; the exact JSON shapes are documented in [PROJECT.md](PROJECT.md) (HTTP API) and enforced by the shared contract validators in `backend/tests/contract.py`, which run against both the real server and `tools/mock_backend.py`.

---

## 9. Query limit: very important

Tuya limits the frequency of logging in. When each period was fetched by a separate one-shot script (a fresh login per run, several logins within a few seconds), the following error appeared:

```text
REQUEST_TOO_FREQUENTLY_PLEASE_TRY_AGAIN_LATER
```

Reason: every run logged in again from scratch. Several logins within a few seconds exceed the limit. This is why the shipped project has **one long-lived backend process** instead of any cron-run reporting script: there is nothing to schedule — the `systemd --user` service stays logged in and serves the widget from its cache.

How the backend enforces the rules (all configurable in `config.toml`):

- one login per backend process (`CloudFetcher`, §5); the session is dropped only on `USER_SESSION_INVALID`/`USER_PASSWD_WRONG`, and the next attempt re-reads the password from the keyring (§4);
- all needed periods are downloaded by that one process, one query at a time, through the `HistoryService` queue;
- a pause of `request_pause_seconds` (default 2 s) between cloud queries;
- after a rate-limit error the whole queue waits `rate_limit_backoff_seconds` (default 60 s) and the query retries by itself — do not restart the backend in a loop to "help" it, each restart is a new login;
- a failed query's error is shown to the widget for 60 s instead of re-querying on every refresh.

For manual diagnostics this also means: `scripts/dev.sh probe-cloud` performs its own login and a handful of queries with the same pauses — run it occasionally, not in a loop.

---

## 10. Discovering devices on the account

Both values are entered once during installation and stored in `config.toml` (`[device] dev_id`, `[device] local_key`). For the IP address and `devId` there is an automatic shortcut: `scripts/dev.sh discover` (or the installer's scan offer, or “Find in network” in the widget settings) listens for the plugs' LAN broadcasts (TinyTuya scanner, UDP 6666/6667) and returns each plug's IP, `dev_id` and protocol version — but **not** the `local_key`, which is not part of the (encrypted) broadcast. Where broadcasts never reach the host (a common router setup: wired host, wireless plug), discovery additionally locates the already-configured plug actively: ARP neighbours from `ip neigh` are probed in parallel with a real TinyTuya connection using the configured `dev_id`/`local_key`, and whichever address answers is the plug. With no credentials known yet (fresh install), the same ARP neighbours are probed for the Tuya local-API port (TCP 6668) and offered as IP-only candidates:

- `devId` — from the LAN scan above, or shown in the LEDVANCE SMART+ / Tuya app device details; the upstream project's `print-local-keys.py` helper (not shipped here, §2) can also list the devices on an account with their ids and local keys.
- `local_key` — needed only for local LAN communication (§1); treat it as a secret and do not publish it. If it leaks, re-pairing the device in the app issues a new one.

For the cloud statistics only the `devId` is needed; the `local_key` is used solely by the live poller (`local.py`).

---

## 11. Minimal API usage example

The example below shows just the idea of downloading the grand total and the days in a range, directly through the vendored layer. Run it from `backend/` with the venv interpreter (`backend/.venv/bin/python`) after `scripts/dev.sh setup`; credentials are read from the environment here only because this is a standalone snippet — the shipped backend takes them from `config.toml`/keyring (§4) and does the same calls in `cloud.py`, with pauses and caching (§8, §9). `_api()` returns the unwrapped `result` payload and raises on API errors (§12).

```python
#!/usr/bin/env python3

import getpass
import os

from energy_backend.tuya.api import TuyaAPI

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

days = api._api(
    {"action": "tuya.m.dp.stat.days.list"},
    {
        "devId": DEV_ID,
        "dpId": 17,
        "type": "sum",
        "startDay": "20261201",
        "endDay": "20261220",
    },
)
print(days)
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
| missing module `requests` / `Crypto`            | backend venv not created or outdated                                       | re-run `scripts/dev.sh setup` (installs the pinned `backend/requirements.txt`) |

---

## 13. Security

- Do not publish the password for the LEDVANCE/Tuya account.
- Do not publish the `local_key`.
- `devId` on its own is less sensitive than the password and `local_key`, but it is still better not to put it into public repositories without need.
- The history cache (`history.sqlite3`) is not a credential, but it reveals household energy consumption patterns — it is stored with 0600 permissions and gitignored, like the config.
- The project's own `.gitignore` already covers the secret-bearing shapes; keep it that way when publishing a fork.

The relevant lines of this repository's `.gitignore`:

```gitignore
.env
config.toml
*.log
*.sqlite3
*.db
__pycache__/
.venv/
```

---

## 14. Summary for the next person

The shortest path to a working setup in this repository (details: [PROJECT.md](PROJECT.md), Installation and Configuration):

1. Run `scripts/install.sh` (or the one-command bootstrap from the README): it creates `backend/.venv` from `backend/requirements.txt`, prepares `~/.config/energy-monitor/config.toml`, and installs the systemd user service and the widget.
2. Fill in the plug's `dev_id` and `local_key` (§10) and the `[cloud] username` in `config.toml` (chmod 600).
3. Store the account password in the keyring — `python -m energy_backend.config set-password` — or set `LEDVANCE_PASSWORD` in `~/.config/energy-monitor/env` (§4). Never put it in `config.toml`.
4. Verify with `scripts/dev.sh check-config` and `scripts/dev.sh probe-cloud`, then enable the service (`systemctl --user enable --now energy-backend.service`).
5. The backend logs in once via the vendored layer (`backend/energy_backend/tuya/`, §2, §5) and downloads statistics with the actions `tuya.m.dp.stat.*` / `tuya.m.dp.rang.stat.*` for `dpId=17`, `type="sum"` (§6).
6. Treat the results as kWh; costs are `kWh × pricePerKwh`, calculated in the widget (§7).
7. Remember the login limit: one long-lived backend session, pauses between queries, no restart loops, no cron (§9).
