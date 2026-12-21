# Monitor energii (KDE Plasma 6)

Widget KDE Plasma 6 oraz lokalny backend w Pythonie do monitorowania zużycia
energii przez gniazdko **LEDVANCE AC28208 (Tuya)**:

- **Na żywo** (LAN, TinyTuya, DP 18–20): odczyt mocy, napięcia i prądu co kilka
  sekund — jasnozielony wykres słupkowy obok zegara.
- **Historia** (chmura Tuya, cache SQLite): przegląd dni i miesięcy jak w
  kalendarzu, sumy kWh, średnie oraz przeliczanie kosztów (`kWh × cena`) bez
  ponownych zapytań do API.
- **Jedna sesja logowania**: backend działa jako usługa `systemd --user` i
  udostępnia lokalne HTTP API na `127.0.0.1:8787`, dzięki czemu widget nigdy nie
  loguje się do Tuya.

## Dokumentacja

| Dokument | Zakres |
|---|---|
| [docs/TUYA_API.md](docs/TUYA_API.md) | Fakty o gniazdku Tuya: DP, akcje API, formaty, limity, bezpieczeństwo |
| [PLAN.md](PLAN.md) | Wymagania, architektura, kontrakt API, etapy realizacji i ryzyka |

## Struktura projektu

- `backend/energy_backend/` — serwer HTTP, bufor live, TinyTuya, klient chmury, cache SQLite, kolejka historii, moduł `tuya/`
- `backend/tests/` — testy jednostkowe backendu (atrapy API Tuya i gniazdka, walidator kontraktu)
- `widget/org.example.energymonitor/` — paczka widgetu KDE Plasma 6 (QML + `contents/code/history.js`)
- `widget/tests/` — testy `BarChart.qml` i `history.js` bez ekranu (PySide6 offscreen)
- `tools/mock_backend.py` — atrapa backendu do pracy nad widgetem bez sprzętu i limitów Tuya
- `systemd/energy-backend.service` — szablon usługi `systemd --user`
- `scripts/dev.sh` — pomocnik deweloperski
- `scripts/install.sh` — instalator projektu

## Szybki start (instalacja)

```bash
scripts/install.sh
```

Skrypt tworzy `backend/.venv`, instaluje zależności z `backend/requirements.txt`,
przygotowuje `~/.config/energy-monitor/config.toml` (`chmod 600`), zapisuje
jednostkę `~/.config/systemd/user/energy-backend.service` z właściwymi ścieżkami
oraz instaluje widget w Plasmie 6 (`kpackagetool6`).

Następnie:

1. Uzupełnij `dev_id`, `ip`, `local_key` i `username` w `~/.config/energy-monitor/config.toml` (szczegóły: [docs/TUYA_API.md](docs/TUYA_API.md) §4, §10).
2. Sprawdź konfigurację i zapisz hasło w KWallet/keyring:
   ```bash
   scripts/dev.sh check-config
   backend/.venv/bin/python -m energy_backend.config set-password
   ```
3. Zweryfikuj połączenie z chmurą i gniazdkiem:
   ```bash
   scripts/dev.sh probe-cloud
   scripts/dev.sh probe-local
   ```
4. Włącz usługę backendu:
   ```bash
   systemctl --user enable --now energy-backend.service
   ```
5. Dodaj widget **Monitor energii** na panel albo do zasobnika systemowego.

## Rozwój i testy

```bash
scripts/dev.sh setup          # utworzenie backend/.venv + pytest
scripts/dev.sh test           # testy backendu
scripts/dev.sh mock           # atrapa backendu (--loading-delay 2, --offline)
scripts/dev.sh widget-install # instalacja/aktualizacja widgetu
scripts/dev.sh widget-view    # podgląd w plasmoidviewer (wymaga plasma-sdk)
scripts/dev.sh widget-test    # testy QML/JS bez ekranu (wymaga PySide6)
scripts/dev.sh widget-pack    # budowa paczki dist/*.plasmoid
```

## Licencja

Moduł `backend/energy_backend/tuya/` pochodzi z projektu
`ha-ledvance-tuya-resync-localkey` i jest objęty licencją MIT (zob.
[backend/energy_backend/tuya/LICENSE](backend/energy_backend/tuya/LICENSE)).
