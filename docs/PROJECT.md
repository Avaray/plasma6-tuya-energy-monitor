# Energy Monitor — project documentation

Complete reference for the Energy Monitor project: a KDE Plasma 6 widget plus a local Python backend that monitor electricity consumption through a LEDVANCE AC28208 smart plug (Tuya platform).

For a short introduction and installation instructions see the [README](../README.md). For researched facts about the plug and the Tuya APIs see [TUYA_API.md](TUYA_API.md).

## Table of contents

- [What it does](#what-it-does)
- [Architecture](#architecture)
- [Repository layout](#repository-layout)
- [Backend](#backend)
- [HTTP API](#http-api)
- [Configuration](#configuration)
- [Widget](#widget)
- [Installation](#installation)
- [Checking whether your plug works](#checking-whether-your-plug-works)
- [Publishing and forking on GitHub](#publishing-and-forking-on-github)
- [Development](#development)
- [Security model](#security-model)
- [Troubleshooting](#troubleshooting)
- [Known limitations and ideas](#known-limitations-and-ideas)

## What it does

- **Live readout** (LAN, TinyTuya, datapoints 18–20): instant power, voltage and current refreshed every few seconds, shown as a bright-green bar chart next to the clock.
- **History** (Tuya cloud, SQLite cache): calendar-like browsing of days and months with kWh totals, daily/monthly averages, peaks, and cost calculation (`kWh × price`) — without repeating cloud queries. Clicking a day with data opens its **hourly breakdown**: 24 bars plus per-hour kWh/cost.
- **Plug discovery**: the installer (and the widget settings, via the backend) can scan the LAN for Tuya plugs and fill in the plug's IP address and device id automatically; only the `local_key` may still need entering manually.
- **One login session**: the backend runs as a `systemd --user` service and exposes a local HTTP API on `127.0.0.1:8787`. The widget never talks to Tuya and never logs in; a single long-lived backend session also avoids Tuya's login rate limits.
- **Missing data is not zero**: a day without data is rendered as “no data”, distinct from a measured 0.00 kWh.

Out of scope for the current version: time-of-use tariffs and price history (one global price), notifications, multiple plugs, Plasma 5.

## Architecture

```text
 ┌──────────────┐   LAN, Tuya local protocol   ┌─────────────────────────┐
 │  LEDVANCE    │ ◄────────────────────────► │  Backend (Python)       │
 │  smart plug  │        (TinyTuya, DP 18–20)│  systemd --user service │
 └──────┬───────┘                            │  • live polling         │
        │ energy increments                  │  • history queue        │
        ▼                                    │  • SQLite cache         │
 ┌──────────────┐   HTTPS (mobile API)       │  • HTTP server          │
 │ Tuya cloud   │ ◄────────────────────────► │    127.0.0.1:8787       │
 └──────────────┘                            └────────────┬────────────┘
                                                          │ JSON over HTTP,
                                                          │ localhost only
                                             ┌────────────▼────────────┐
                                             │  Plasma 6 widget (QML)  │
                                             │  • tray bar chart       │
                                             │  • history popup        │
                                             │  • settings + costs     │
                                             └─────────────────────────┘
```

Responsibility split:

| Layer                 | Does                                                                            | Does not                                           |
| --------------------- | ------------------------------------------------------------------------------- | -------------------------------------------------- |
| **Backend** (Python)  | Logs in to Tuya once, fetches cloud and plug data, holds the cache, serves JSON | Knows nothing about prices; never calculates costs |
| **Widget** (QML + JS) | Presentation, navigation, settings, **cost calculation** (kWh × price)          | Knows nothing about Tuya; never logs in            |

Key decisions:

- **Separate backend**, because the Tuya library is Python and the widget must not log in on every refresh. One long-lived session solves both.
- **HTTP on localhost**, because QML has `XMLHttpRequest` built in while local file reads are blocked by default in Qt 6.
- **SQLite cache** (standard library), because finished months never change — fetch them once.
- **Costs calculated in the widget**, only kWh stored in the backend. Changing the price re-prices everything immediately, with no API calls.
- **Lazy history fetching**: the backend always answers immediately from cache. If data is missing it returns `loading`, schedules a background fetch (queue with pauses, see TUYA_API.md §9), and the widget polls again shortly.

## Repository layout

```text
README.md                       # short user-facing readme
LICENSE                         # MIT license (Dawid Wasowski)
docs/PROJECT.md                 # this file
docs/TUYA_API.md                # researched facts: plug DPs, Tuya actions, limits
docs/images/screenshot.png      # screenshot shown at the top of README.md
backend/
  energy_backend/
    main.py                     # entry point: wiring, signals, shutdown
    server.py                   # HTTP routing (GET + POST settings endpoints)
    config.py                   # config.toml parsing/validation, keyring, updates
    local.py                    # live polling over LAN (TinyTuya)
    livebuffer.py               # in-memory ring buffer of recent samples
    cloud.py                    # cloud history fetcher (one session)
    history.py                  # cache-first service + fetch queue/throttling
    store.py                    # SQLite cache + freshness rules
    discovery.py                # LAN plug discovery: passive UDP broadcasts + active ARP/credential probe (CLI + POST /discover)
    tuya/                       # vendored login/API layer (MIT, see tuya/LICENSE)
  tests/                        # backend test suite (fakes for Tuya cloud + plug)
  config.example.toml           # template for ~/.config/energy-monitor/config.toml
  requirements.txt              # runtime dependencies (pinned)
  requirements-dev.txt          # pytest + ruff
  pytest.ini
widget/
  io.github.avaray.plasma6tuyaenergymonitor/    # the plasmoid package (metadata.json + contents/)
  tests/                        # headless QML/JS tests (PySide6, offscreen)
  requirements-dev.txt
tools/mock_backend.py           # fake backend for widget work without hardware
scripts/dev.sh                  # developer helper: setup/test/lint/mock/widget-*
scripts/install.sh              # installer (venv, config, systemd unit, widget)
scripts/bootstrap.sh            # one-command GitHub installer (curl | bash)
scripts/uninstall.sh            # reverses the installation (unit, widget, data on request)
systemd/energy-backend.service  # user service template (paths set by install.sh)
ruff.toml                       # lint configuration (vendored tuya/ excluded)
```

## Backend

### Module map

| Module          | Role                                                                                                                                                                                                           |
| --------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `main.py`       | `build_app()` wiring (config → poller, history service, HTTP API), signal-aware shutdown, backend restart hook                                                                                                 |
| `server.py`     | `Api` routing independent of HTTP, `ThreadingHTTPServer` on loopback only, `Host` header check against DNS rebinding, JSON body parsing for POST                                                               |
| `config.py`     | Strict TOML validation (unknown sections/keys rejected), permission check (0600), password lookup (keyring first, env fallback), partial file updates that preserve comments                                   |
| `local.py`      | `LocalPoller` thread: persistent TinyTuya connection, DP merging for partial replies, exponential backoff, `probe` CLI for raw replies                                                                         |
| `livebuffer.py` | Thread-safe ring buffer sized for the configured time window                                                                                                                                                   |
| `cloud.py`      | `CloudFetcher`: translation of month-days / day-hours / year-months / total queries into mobile-API actions, error classification (rate limit vs. bad password vs. changed API), session reset on invalid session/password |
| `history.py`    | `HistoryService`: cache-first answers, single-worker fetch queue, 2 s pause between requests, 60 s backoff after rate limiting, 60 s error-retry suppression, data-range discovery walking years backwards     |
| `store.py`      | SQLite schema and freshness policy (below)                                                                                                                                                                     |
| `discovery.py`  | `discover_plugs()`: passive LAN scan via TinyTuya's UDP broadcast listener (IP + device id from the broadcast; `local_key` only if TinyTuya already knows it) **plus** active location of the configured plug — ARP neighbours (`ip neigh`) probed concurrently with its `dev_id`/`local_key` from `config.toml`, which works even when the router blocks broadcasts between the wired and wireless sides. When nothing is identified (fresh install, no credentials yet), the CLI/installer additionally offer ARP neighbours with the Tuya local-API port (6668) open as IP-only candidates; CLI with an interactive picker (`--interactive`) and `--config` |
| `tuya/`         | Vendored `TuyaAPI` login layer (RSA password encryption, request signing) from FlagX's upstream MIT project ([racinmat/ha-ledvance-tuya-resync-localkey](https://github.com/racinmat/ha-ledvance-tuya-resync-localkey)); treat as third-party code — lint-excluded, mostly covered by fake-API tests                           |

All external dependencies (plug device, Tuya API, keyring) are injected through factories, which is what makes the whole backend testable offline.

### Live polling

The poller connects to the plug over LAN (TinyTuya, protocol from config, default `3.3`) and reads datapoints every `poll_interval_seconds` (default 5):

| DP  | Meaning | Raw scale (confirmed with `probe-local`) |
| --- | ------- | ---------------------------------------- |
| 18  | current | mA, divide by 1000 → A                   |
| 19  | power   | 0.1 W, divide by 10 → W                  |
| 20  | voltage | 0.1 V, divide by 10 → V                  |

The plug sometimes sends partial answers containing only changed DPs (e.g. 18+19 without 20); the poller merges them into the last known raw values. On any error the connection is closed and rebuilt with growing backoff (10 s, 20 s, 40 s … capped at 60 s), and `/health` reports the device offline with the last error message. Individual live samples are **not persisted** — only the in-memory buffer (default 15 minutes) exists, so `/live` after a backend restart starts empty and fills up. Daily aggregates are the exception: every reading also updates the `power_stats` table (sample count, sum and maximum per local day), which backs `GET /power-stats` (today's average/maximum power) and survives restarts.

### Cloud history

History comes from the Tuya mobile API actions documented in TUYA_API.md §6 (total `tuya.m.dp.stat.total`, month days `tuya.m.dp.stat.days.list`, hours of a day `tuya.m.dp.rang.stat.hour.list`, year months `tuya.m.dp.rang.stat.month.list`, datapoint 17 `add_ele`). The fetcher logs in once per process; on `USER_SESSION_INVALID`/`USER_PASSWD_WRONG` the session is dropped so the next attempt re-reads the password from the keyring.

Freshness rules (`store.py`):

- A period still in progress is refreshed when its data is older than `refresh_current_month_minutes` (default 45 min).
- A finished period stays “open” for a grace margin (default 24 h) for late cloud data; a fetch performed after the margin makes it final forever.
- A future period is trivially fresh (nothing to fetch).
- Stale data is served immediately and refreshed in the background; a failed fetch suppresses retries for 60 s; a rate-limit error parks the whole queue for `rate_limit_backoff_seconds` (default 60 s) and the query retries itself.

Storage: `~/.local/share/energy-monitor/history.sqlite3` (override with `ENERGY_MONITOR_CACHE`), WAL journal, file permissions 0600. Tables: `days` (date → kWh; only days with data — absence means “no data”, never zero), `months` (monthly sums used by the year view), `month_sync`, `year_sync`, `total` (fetch timestamps), `hours` + `day_sync` (per-hour sums for the day view, same freshness rules and the same no-data-is-not-zero rule per hour). The schema is additive: an existing database gains the `hours` tables in place (`PRAGMA user_version` 1 → 2), old data untouched.

## HTTP API

Base URL: `http://127.0.0.1:8787` (configurable host/port, loopback only). Times are Unix seconds (numbers), dates are `YYYY-MM-DD`, energy is kWh rounded to 0.01 (the cloud itself reports in 0.01 kWh steps), and `null` means **no data**, never zero. History responses carry `status`: `ok` / `loading` / `error` (then also an `error` message). Bad requests end with HTTP 400/404 and `{"error": "..."}`; unavailable settings endpoints return 503. Successful responses use `Cache-Control: no-store`.

| Endpoint                          | Returns                                                                                                | Notes                                                                           |
| --------------------------------- | ------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------- |
| `GET /health`                     | plug online/offline, `configured` (setup complete?), last live-read time, last cloud sync, last error   | Status indicator and first-run state in the widget                              |
| `GET /power-stats?date=`          | Local day's live-power aggregates: `samples`, `avg_w`, `max_w`, `max_at` (all null/0 when nothing recorded) | Defaults to today; header + tooltip in the widget |
| `GET /live?n=24`                  | Last `n` samples (oldest → newest): time, `power_w`, `voltage_v`, `current_a`, plus `interval_seconds` | In-memory buffer                                                                |
| `GET /history/month?year=&month=` | Days with data, `total_kwh` (sum of days, or `null`)                                                   | Days without data are omitted, not zeroed                                       |
| `GET /history/day?date=`          | Always 24 hours (`null` = no data), `total_kwh` (sum of the hours, or `null`)                         | Day view in the widget; hours may not add up exactly to the month's daily total (cloud rounding) |
| `GET /history/year?year=`         | Always 12 months (`null` = no data), `total_kwh`                                                       | Year view                                                                       |
| `GET /history/total`              | Lifetime total from the cloud                                                                          | Optional; the widget does not use it                                            |
| `GET /history/range`              | `first_month` = first month with data or `null`                                                        | Bounds widget navigation; discovered from year views, usually 1–2 cloud queries |
| `GET /config`                     | Plug IPv4 address and account login (no secrets)                                                       | Prefills widget settings                                                        |
| `POST /config`                    | `{ip?, username?, dev_id?, local_key?}` → writes `config.toml`, answers `restart_required: true` (`local_key` is saved but never echoed) | Widget settings; takes effect after backend restart                             |
| `POST /password`                  | `{username?, password}` → password into the backend keyring; never echoed                              | Widget settings (see Security)                                                  |
| `POST /restart`                   | `{"status": "restarting"}`; the backend restarts itself via `systemctl --user restart` after answering | Widget settings button                                                          |
| `POST /discover`                  | `{timeout_seconds?}` (1–30, default 8) → `devices`: plugs found on the LAN with `ip`, `dev_id`, `version`, `name` | Widget settings “Find in network”; the `local_key` is never returned            |

Example payloads:

```text
GET /health
{"status": "ok", "device_online": true, "last_live_at": 1766241000.0,
 "last_cloud_sync_at": 1766240000.0, "last_error": null}

GET /live?n=24
{"interval_seconds": 5, "samples": [
  {"time": 1766241000.0, "power_w": 312.4, "voltage_v": 230.8, "current_a": 1.354}]}

GET /history/month?year=2026&month=12
{"year": 2026, "month": 12, "status": "ok", "fetched_at": 1766240000.0,
 "days": [{"date": "2026-12-19", "kwh": 3.12}, {"date": "2026-12-20", "kwh": 1.07}],
 "total_kwh": 4.19}

GET /history/year?year=2026
{"year": 2026, "status": "ok", "fetched_at": 1766240000.0,
 "months": [{"month": 1, "kwh": null}, {"month": 2, "kwh": 61.4}, "..."],
 "total_kwh": 480.2}
```

When `status` is `loading`, `fetched_at`/`total_kwh` are `null` and `days`/`months`/`hours` are empty (for `/history/range`, `first_month` is `null`). A month with no data at all (before the device was added, or in the future) has empty `days` and `total_kwh: null`; a day in the future answers `ok` immediately with 24 `null` hours, because there is nothing to fetch yet (same rule as future months/years).

The contract is shared with the mock backend: `backend/tests/contract.py` validators run against both `tools/mock_backend.py` and the real server, so the two cannot drift apart.

## Configuration

File: `~/.config/energy-monitor/config.toml` (permissions 0600, enforced at startup), template in `backend/config.example.toml`. Override the path with `ENERGY_MONITOR_CONFIG`; the history cache path with `ENERGY_MONITOR_CACHE` (default `~/.local/share/energy-monitor/history.sqlite3`). Python ≥ 3.11 is required (`tomllib`).

```toml
[device]
dev_id = "…"                 # plug device id (TUYA_API.md §4, §10)
ip = "192.168.0.50"          # fixed LAN address; reserve it in the router
local_key = "…"              # SECRET — never publish (TUYA_API.md §13)
protocol_version = "3.3"

[cloud]
username = "you@example.com"
country_code = 48            # Poland; adjust to your account
request_pause_seconds = 2
rate_limit_backoff_seconds = 60
refresh_current_month_minutes = 45

[live]
poll_interval_seconds = 5
buffer_minutes = 15

[server]
host = "127.0.0.1"           # loopback only — enforced
port = 8787
```

Validation is strict: unknown sections/keys, placeholder values (`ENTER_YOUR…`, `your@email`), non-local server hosts and out-of-range numbers are rejected with a user-facing `ConfigError`. `protocol_version` must parse as a positive number. Section `[server] host` accepts only `127.0.0.1`, `::1`, `localhost`.

Secrets:

- The cloud **password is never stored in the file**. Lookup order: keyring (Secret Service; KWallet on KDE) under service `energy-monitor`, then the `LEDVANCE_PASSWORD` environment variable. Store it with `python -m energy_backend.config set-password`.
- `local_key` lives only in the 0600 config file and is excluded from `repr()` so it cannot leak into logs.
- `scripts/dev.sh check-config` prints a safe summary (including the password source: `keyring` / environment variable / missing).

The widget can update `device.ip`, `device.dev_id`, `device.local_key` and `cloud.username` later via `POST /config` (the patcher preserves comments and file permissions), and the password via `POST /password` into the keyring. Address/login changes take effect after a backend restart. The settings page also has a “Find in network” button next to the socket address: it asks the backend to scan the LAN (`POST /discover`) and fills the address with the found plug (with several plugs, pick one from the combo box that appears).

**First run (nothing configured yet).** When the config file exists but is still the template (or otherwise incomplete: missing `local_key`, …), the backend does not exit — it starts in a degraded mode reporting `"configured": false` in `/health`, serving the settings endpoints and any already-cached history, until the setup is completed and the service restarted. (A *missing* config file remains a hard startup error, as before.) In that state the popup shows a “Widget not configured yet” screen with an **Open settings** button instead of a connection error; after saving in the settings, restart the backend to switch to full operation. In both that state and the plain offline state, a **Browse history** button (shown whenever the cache holds any period) opens the cached history without needing the plug.

## Widget

Package `io.github.avaray.plasma6tuyaenergymonitor` (Plasma 6, `metadata.json`):

| File                                    | Role                                                                                                                                                                   |
| --------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `contents/ui/main.qml`                  | Data layer: `/live` + `/health` polling, history/range fetching with retry timers, navigation state, tooltip                                                           |
| `contents/ui/CompactRepresentation.qml` | Tray/panel icon: live bar chart, dimmed when offline                                                                                                                   |
| `contents/ui/BarChart.qml`              | Pure-QtQuick bar chart (no Plasma deps → headless-testable)                                                                                                            |
| `contents/ui/FullRepresentation.qml`    | Popup: health status, live chart, month/year/day navigation bounded by `[firstMonth, today]`, day/month rows with proportional bars, hourly bar chart + hour list in the day view, summaries, loading/error/empty states |
| `contents/ui/configGeneral.qml`         | Settings page (see below)                                                                                                                                              |
| `contents/code/history.js`              | Pure JS logic: dates, navigation, rows, cost calculation, formatting, currency list — tested without Plasma                                                            |
| `contents/config/main.xml`              | `cfg_*` schema and defaults                                                                                                                                            |

Behaviour notes:

- Live bars show the last samples of the window: the tray icon uses `barCount`, the popup live chart uses `liveBarCount` (settings only: 4, 8, 12, 24, 48, 64 or 128; the backend buffer holds ~15 minutes of samples, so even 128 are real readings). The widget fetches enough samples for the wider of the two. The scale is the window maximum or a fixed `maxPowerW` if set. Zero/missing samples render as empty space.
- Costs are `kWh × pricePerKwh` computed in `history.js`; a month total is the rounded kWh sum × price (not a sum of rounded daily costs). Changing the price in settings re-prices everything instantly, with no API calls.
- Small values (< 0.1 kWh) are additionally shown in Wh, because the cloud reports energy in 10 Wh steps.
- Late responses are ignored when the user has already switched month/year/day; the “today” tooltip summary refreshes every 5 minutes.
- Clicking a day with data in the month view opens the day view (24 hourly bars reusing `BarChart.qml`, plus the per-hour list); the chevron buttons step day by day within `[firstMonth, today]`, and clicking the date title goes back to the month view. Hours are fetched lazily from `GET /history/day` and cached by the backend like everything else, so revisiting a day costs no cloud query.
- Settings fields deliberately avoid fixed minimum widths: content wider than the dialog makes the KCM container scroll horizontally to the focused field, which looks like the whole window sliding in from the right.

Settings (`cfg_*` keys): `language` (`en` default or `pl`; the widget ships its own EN/PL string table in `history.js`, applied immediately), `backendUrl` (default `http://127.0.0.1:8787`), `deviceIp`, `cloudUsername` (mirrors of backend values, prefilled from `GET /config`), `cloudPassword` + `savePasswordInWidget` (see Security), `pricePerKwh` (default 1.30), `currencySymbol` (dropdown of common symbols from `history.js` `CURRENCIES`, editable for custom values; default `zł`), `refreshSeconds` (1–60), `barCount` (default 4, 4–48, tray icon), `liveBarCount` (popup live chart; 4/8/12/24/48/64/128), `barColoring` (`off` default, `both`/`tray`/`popup`; colors live bars yellow at ≥75% and red at ≥90% of the fixed `maxPowerW` scale, only when that scale is set), `maxPowerW` (0 = auto). The popup
size is not configurable: resize the popup manually and Plasma remembers it.

## Installation

Prerequisites: KDE Plasma 6, Python ≥ 3.11, `git`, network access.

**One command (from GitHub):**

```bash
curl -fsSL https://raw.githubusercontent.com/Avaray/plasma6-tuya-energy-monitor/main/scripts/bootstrap.sh | bash
```

`bootstrap.sh` clones (or fast-forward updates) the repo into `~/PROJECTS/plasma6-tuya-energy-monitor` (override with `ENERGY_MONITOR_HOME` or `ENERGY_MONITOR_REPO_URL`) and runs `scripts/install.sh`, which in order:

1. verifies Python ≥ 3.11, creates `backend/.venv`, installs pinned dependencies from `backend/requirements.txt`;
2. prepares `~/.config/energy-monitor/config.toml` (chmod 600) — and, when it is still the template and a terminal is available, first offers to scan the LAN for Tuya plugs (`discovery.py --interactive`: pick from the list). Whatever the scan found (IP, `dev_id`, protocol version, and the `local_key` only when TinyTuya already knows it) is taken over directly with a “(from scan)” note instead of being asked again; only the missing values are then prompted for (plug IP/`dev_id`/`local_key` as applicable), followed by account e-mail, password (into the keyring only) and country code;
3. installs the `systemd --user` unit with real repository paths substituted for the template placeholders — the template at `systemd/energy-backend.service` must never be copied verbatim, its `%h/projekt-energii` paths are placeholders;
4. installs/upgrades the widget with `kpackagetool6`;
5. when the user answered the prompts (or with `--enable-service`), enables and starts the backend and verifies `GET /health`.

`install.sh` flags: `--skip-widget`, `--skip-systemd`, `--enable-service`, `--non-interactive` (also `ENERGY_MONITOR_NONINTERACTIVE=1`). Without a terminal the config template is left for manual editing; then run `scripts/dev.sh check-config`, set the password with `python -m energy_backend.config set-password`, verify with `scripts/dev.sh probe-cloud` / `probe-local`, and enable the service manually.

Update: re-run the bootstrap command (fast-forward pull + reinstall).
Uninstall: remove the widget from the panel, then run `scripts/uninstall.sh`
from the clone. It stops/disables and deletes the systemd unit, removes the
widget package and its icon, and — after asking (or with `--yes`) — also
removes the keyring password entry, `~/.config/energy-monitor/`, the history
cache in `~/.local/share/energy-monitor/` and the clone itself
(`--keep-data` / `--keep-clone` to retain parts). Nothing else is left behind
except the journal logs.

## Checking whether your plug works

The app was developed and verified against one device (LEDVANCE AC28208), but it is built on the generic Tuya mechanisms described in TUYA_API.md §1 and §6 — so other plugs can work too. A device is supported when **both** of these hold:

- **Cloud statistics:** it reports energy increments on datapoint 17 (`add_ele`, type `sum`) to the Tuya cloud (this feeds the history views), under an account in the **LEDVANCE SMART+ app** (the vendored login uses that app's identifiers and the EU endpoint — a plug that exists only in another Tuya app, or in a non-EU region, will not be reachable this way);
- **Live LAN readings:** it answers local queries with datapoints **18** (current, mA), **19** (power, 0.1 W) and **20** (voltage, 0.1 V) — the scales are confirmed on the AC28208 and assumed for everything else.

To check a candidate plug, run through this once (the venv from Installation is assumed):

1. **Find it on the LAN:**
   ```bash
   scripts/dev.sh discover --timeout 20   # add --json for machine-readable output
   ```
   A found entry gives you the IP address, `dev_id` and protocol version for free. Not finding anything does not prove incompatibility (plug off, AP/client isolation, another VLAN) — you can still go manual with the IP from your router/app. Either way, you still need the `local_key` from the app (TUYA_API.md §10); the scan cannot provide it. (Once a first config exists, `--config ~/.config/energy-monitor/config.toml` additionally locates that plug actively via ARP + a credential probe — the method the widget's “Find in network” button uses, immune to blocked broadcasts.)
2. **Put it in the config:** fill `[device] ip`, `dev_id`, `local_key` (and `protocol_version` if discovery reported something other than `3.3`) and `[cloud] username` in `~/.config/energy-monitor/config.toml`, then store the account password:
   ```bash
   scripts/dev.sh check-config                                   # config shape, permissions, password source
   (cd backend && .venv/bin/python -m energy_backend.config set-password)
   ```
3. **Live path:** `scripts/dev.sh probe-local` — look for raw replies whose `dps` contain `18`, `19` and `20` (partial replies with only the changed DPs are normal; the poller merges them) and interpreted values that make sense (around 230 V, power matching the attached load). Errors, missing DPs or wildly off scales (e.g. voltage shown as 23.0 or 2300) mean this device's local protocol differs — live readings will not work.
4. **Cloud path:** `scripts/dev.sh probe-cloud` — look for a successful login and numeric results for the grand total, the current month's days and the year's months. `USER_PASSWD_WRONG` means the stored password is wrong; `API_NOT_FOUND`/`ILLEGAL_ACCESS` means the statistics actions are unavailable for this device/account; `REQUEST_TOO_FREQUENTLY…` means you hit the login limit — wait a minute and do not loop the probe (TUYA_API.md §9, §12).

Reading the results:

| `probe-local` | `probe-cloud` | What you get |
| ------------- | ------------- | ------------ |
| ok            | ok            | Full support: live chart and history, as with the AC28208 |
| ok            | fails         | Live chart only; history views show the cloud error |
| fails         | ok            | History only; the widget reports the socket offline |
| fails         | fails         | Not supported (different app/region/protocol, or no energy metering) |

One more caveat: even when both probes pass, the 10 Wh rounding of cloud data and the exact DP scales were only ever confirmed on the reference plug — compare the probe totals with the LEDVANCE app for a day or two before relying on the numbers.

## Publishing and forking on GitHub

The project is published at [github.com/Avaray/plasma6-tuya-energy-monitor](https://github.com/Avaray/plasma6-tuya-energy-monitor); the one-command installer in [README](../README.md) and `scripts/bootstrap.sh` clones that repository.

To publish a fork under a different owner:

1. Create the fork/repository and push the code (`main` branch).
2. Point the installer at it: change the default `REPO_URL` in `scripts/bootstrap.sh` and the `curl` line in `README.md` (users can also override it with `ENERGY_MONITOR_REPO_URL` at install time, without editing any file).
3. Sanity-check secrets before pushing: `config.toml`, `.env` and local test scripts are gitignored; run `git log --all -S <your-email>` and search the history for password-like assignments (see TUYA_API.md §13). Remember the commit author e-mail is part of the published history — consider a `noreply` identity for public work.
4. Optionally tag a release; the one-command installer always tracks `main`, so the tag is informational (and handy as a packaged `.plasmoid` built with `scripts/dev.sh widget-pack`).

## Development

```bash
scripts/dev.sh setup          # create backend/.venv + pytest/ruff
scripts/dev.sh test           # backend tests (426 tests: unit + contract + HTTP)
scripts/dev.sh lint           # ruff (config in ruff.toml; tuya/ excluded)
scripts/dev.sh fmt            # ruff format
scripts/dev.sh widget-test    # headless QML/JS tests (needs PySide6, see below)
scripts/dev.sh mock           # fake backend (--loading-delay 2, --offline)
scripts/dev.sh check-config   # validate ~/.config/energy-monitor/config.toml
scripts/dev.sh probe-local    # raw plug replies (DP scales diagnostic)
scripts/dev.sh probe-cloud    # raw cloud replies (account diagnostic)
scripts/dev.sh discover       # scan the LAN for Tuya plugs (--timeout, --json, --interactive)
scripts/dev.sh widget-install # install/upgrade the widget (kpackagetool6)
scripts/dev.sh widget-uninstall # remove the widget (kpackagetool6)
scripts/dev.sh widget-view    # plasmoidviewer preview (needs plasma-sdk)
scripts/dev.sh widget-pack    # build dist/<id>-<version>.plasmoid
```

Widget tests live in `widget/tests/` and need PySide6: `backend/.venv/bin/pip install -r widget/requirements-dev.txt`, then `scripts/dev.sh widget-test`. They cover `BarChart.qml` and `history.js` without a screen; `main.qml`, `FullRepresentation.qml`, `CompactRepresentation.qml` and the settings page have no automated tests (manual check in Plasma). QML syntax can be linted with the system-import-path trick: `pyside6-qmllint -I /usr/lib/x86_64-linux-gnu/qt6/qml contents/ui/*.qml` (expect `unqualified` noise for Plasma-singleton access).

Backend tests use fakes for the plug (`backend/tests/fake_tuya.py` device) and the cloud API, plus shared contract validators (`backend/tests/contract.py`) executed against both the real server and `tools/mock_backend.py`.

## Security model

- The HTTP server binds to loopback only (enforced in config and in `make_server()`), and every request must carry a local `Host` header — this blocks DNS-rebinding reads from websites. There is no CORS grant, so browser pages cannot read responses either.
- `POST /config`, `/password`, `/restart` and `/discover` are unauthenticated: any local process (of any local user) that can reach 127.0.0.1:8787 can change the plug address/id/key and login, overwrite the keyring password, restart the backend or trigger a LAN scan. `/discover` returns only public data (IP, device id, protocol version, name) — never the `local_key`; `POST /config` accepts a `local_key` (written to the 0600 config file) but never echoes it back. This is accepted for a single-user desktop tool; do not expose the port.
- Secrets at rest: config file 0600 (contains `local_key`), history database 0600, cloud password only in the keyring or `LEDVANCE_PASSWORD` env var.
- Optional widget password storage: checking “save password in widget” in settings stores the password **in clear text** in the Plasma widget configuration, with an on-screen warning. Any local process and any backup of the user profile can read it. The default (unchecked) keeps the password only in the backend keyring and clears the field after sending.
- The vendored `tuya/` package contains the upstream project's public app client id/secret constants (from its MIT-licensed public source) — these are the LEDVANCE app's published identifiers, not user credentials.
- Never commit `config.toml`, `.env`, keyring exports or local test scripts containing keys (TUYA_API.md §13); `.gitignore` covers the known shapes.

## Troubleshooting

| Symptom                                              | Check                                                                                                                                                                                                           |
| ---------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Widget shows “Backend does not respond”              | `systemctl --user status energy-backend.service`; `curl http://127.0.0.1:8787/health`; `journalctl --user -u energy-backend.service -n 50`                                                                      |
| Plug offline, history still works                    | The plug is unreachable on LAN (ping its IP). Check power/Wi-Fi; reserve its IP in the router (DHCP changes break local polling, cloud history is unaffected). The poller reconnects automatically with backoff |
| History stuck on `loading` / error text about limits | Tuya rate limiting: wait — the queue backs off 60 s and retries; avoid restarting the backend repeatedly (each restart re-logins count toward limits)                                                           |
| Wrong password errors (`USER_PASSWD_WRONG`)          | Re-store it: `python -m energy_backend.config set-password`, then restart the backend (button in widget settings or `systemctl --user restart energy-backend.service`)                                          |
| Config rejected at startup                           | `scripts/dev.sh check-config` — checks placeholders, unknown keys, file permissions (must be 0600)                                                                                                              |
| Widget changes not visible after upgrade             | Install with `scripts/dev.sh widget-install`, then restart plasmashell: `systemctl --user restart plasma-plasmashell.service`                                                                                   |
| History errors mention the API may have changed      | The unofficial mobile API changed; see TUYA_API.md §12 and the error classification in `cloud.py`                                                                                                               |
| Live values look scaled wrong                        | `scripts/dev.sh probe-local` prints raw DPs; scales live in `local.py` `Scales` (confirmed values in TUYA_API.md §1)                                                                                            |
| Discovery finds no plug                              | Passive broadcast listening (UDP 6666/6667) often hears nothing when broadcasts between the wired and wireless sides are blocked. Fallbacks, in order: the widget/installer locate the *configured* plug actively (ARP neighbours probed with its credentials over TCP); with no credentials yet (fresh install), the CLI/installer offer ARP neighbours with the Tuya port 6668 open as IP candidates (`scripts/dev.sh discover --timeout 20`, add `--config ~/.config/energy-monitor/config.toml` for the credential probe). The scan fills IP + `dev_id` only at best — the `local_key` still has to be entered manually unless TinyTuya already knows it |

## Known limitations and ideas

Still open:

- Verify 24 h of operation without hitting Tuya login/query limits.
- Resilience checks: no internet, backend stopped, expired session, changed password, suspend/resume and network switching; CPU/RAM measurement over hours.
- Compare widget totals against an independent calculation for the same period, built from the raw cloud replies shown by `scripts/dev.sh probe-cloud` (TUYA_API.md §6–§8).
- Future ideas: month comparison and cost forecast, price history and time-of-use tariffs, power-threshold notifications, integrating live power over time for finer daily sums than the cloud's 10 Wh steps, multiple plugs.

Risks accepted knowingly: the unofficial Tuya mobile API can change at any time (mitigated by isolating it in `cloud.py` and fake-API tests); local-protocol access breaks when the plug's IP or `local_key` changes (re-pairing); one global electricity price re-prices the whole history (settings change applies retroactively by design).

## Credits

- Vendored Tuya login layer (`backend/energy_backend/tuya/`): based on the
  `pyscript_modules/tuya/` module by **FlagX** from
  [racinmat/ha-ledvance-tuya-resync-localkey](https://github.com/racinmat/ha-ledvance-tuya-resync-localkey)
  (MIT; see the module's `LICENSE` and `README.md` for local adaptations).
- Widget icon bolt graphic: Material Symbols `bolt-boost` by **Google**
  (Apache License 2.0), via Iconify.
- Settings-page discovery spinner (`contents/icons/loader-bounce-96.gif`):
  a bouncing-loader GIF (pure white on transparency), recolored to the theme
  text color with `MultiEffect` colorization so it works on light and
  dark schemes.
