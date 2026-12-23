# ⚡ Energy Monitor (KDE Plasma 6)

Live power chart and historical energy usage/cost monitor for a **LEDVANCE AC28208 smart plug (Tuya)**, built as a Plasma 6 widget backed by a small local Python service:

![](./docs/images/screenshot.png)

- **Live** (LAN): power, voltage and current every few seconds — a bright-green bar chart in the system tray next to the clock.
- **History** (Tuya cloud + SQLite cache): browse days and months like a calendar, with kWh totals, averages and costs (`kWh × price`) computed locally. Click a day to see its hourly breakdown.
- **One login session**: the backend runs as a `systemd --user` service and serves a local HTTP API on `127.0.0.1:8787`; the widget never logs in to Tuya.

Full documentation: [docs/PROJECT.md](docs/PROJECT.md) · Tuya API research notes: [docs/TUYA_API.md](docs/TUYA_API.md)

## 🚀 Install (one command)

Requirements: KDE Plasma 6, Python ≥ 3.11, `git`.

```bash
curl -fsSL https://raw.githubusercontent.com/Avaray/plasma6-tuya-energy-monitor/main/scripts/bootstrap.sh | bash
```

This clones the repo to `~/PROJECTS/plasma6-tuya-energy-monitor`, creates the backend environment, installs the systemd user service and the widget, asks for plug IP / `dev_id` / `local_key` / account e-mail and password (password goes to your keyring only), starts the backend and verifies it. It can first scan your network and fill in the plug's IP and `dev_id` automatically (the `local_key` still comes from the LEDVANCE app).

Prefer doing it manually? Clone the repo and run `scripts/install.sh` (add `--non-interactive` to skip the prompts and edit `~/.config/energy-monitor/config.toml` yourself), then:

```bash
scripts/dev.sh check-config                                             # validate config
systemctl --user enable --now energy-backend.service                    # start backend
```

Then add the **Energy Monitor** widget to a panel or the system tray. Plug address, login and password can be changed later in the widget's settings (“Save to backend” / “Restart backend” buttons).

Not sure your plug is supported? [Checking whether your plug works](docs/PROJECT.md#checking-whether-your-plug-works) describes the requirements (LEDVANCE SMART+ account, energy datapoints in the cloud and over the LAN) and a short probe procedure for testing a candidate device.

## 🛠️ Development

```bash
scripts/dev.sh setup        # backend/.venv + pytest/ruff
scripts/dev.sh test         # backend tests
scripts/dev.sh lint         # ruff static analysis
scripts/dev.sh widget-test  # headless QML/JS tests (needs PySide6)
scripts/dev.sh mock         # fake backend for widget work (--offline, --loading-delay)
scripts/dev.sh discover     # scan the LAN for Tuya plugs
```

Testing it out and want it gone? Remove the widget from your panel, then run
`scripts/uninstall.sh` from the clone — it stops/removes the service and
widget and, if you confirm (or with `--yes`), also deletes the configuration,
history cache, keyring entry and the clone itself.

## ⚖️ License

MIT — see [LICENSE](LICENSE) (copyright Dawid Wasowski). The vendored module in `backend/energy_backend/tuya/` comes from the `ha-ledvance-tuya-resync-localkey` project and is MIT-licensed (see [backend/energy_backend/tuya/LICENSE](backend/energy_backend/tuya/LICENSE)).

## 🙏 Credits

- **Vendored Tuya login layer** (`backend/energy_backend/tuya/`): based on the
  `pyscript_modules/tuya/` module from [racinmat/ha-ledvance-tuya-resync-localkey](https://github.com/racinmat/ha-ledvance-tuya-resync-localkey),
  created by **FlagX** (MIT, see the module's LICENSE). Local adaptations are
  listed in [backend/energy_backend/tuya/README.md](backend/energy_backend/tuya/README.md).
- **Widget icon**: the bolt graphic is Material Symbols
  [`bolt-boost`](https://icones.js.org/?s=energy&icon=material-symbols:bolt-boost)
  by **Google** (Apache License 2.0), obtained via Iconify.
