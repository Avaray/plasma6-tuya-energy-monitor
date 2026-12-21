#!/usr/bin/env bash
# Instalator projektu Monitor energii (PLAN.md, etap 9):
#   1. tworzy backend/.venv i instaluje zależności Pythona,
#   2. przygotowuje wzór ~/.config/energy-monitor/config.toml (jeśli nie istnieje),
#   3. instaluje jednostkę systemd --user z faktycznymi ścieżkami repozytorium,
#   4. instaluje lub aktualizuje widget Plasma 6 (kpackagetool6).
#
# Użycie: scripts/install.sh [--skip-widget] [--skip-systemd] [--enable-service]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND="$ROOT/backend"
VENV="$BACKEND/.venv"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/energy-monitor"
CONFIG_FILE="$CONFIG_DIR/config.toml"
SYSTEMD_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
SERVICE_NAME="energy-backend.service"
SERVICE_SRC="$ROOT/systemd/$SERVICE_NAME"
SERVICE_DST="$SYSTEMD_DIR/$SERVICE_NAME"
WIDGET_META="$(ls "$ROOT"/widget/*/metadata.json 2>/dev/null | head -1 || true)"
WIDGET="${WIDGET_META:+$(dirname "$WIDGET_META")}"

SKIP_WIDGET=0
SKIP_SYSTEMD=0
ENABLE_SERVICE=0

for arg in "$@"; do
  case "$arg" in
    --skip-widget) SKIP_WIDGET=1 ;;
    --skip-systemd) SKIP_SYSTEMD=1 ;;
    --enable-service) ENABLE_SERVICE=1 ;;
    -h|--help)
      echo "Użycie: scripts/install.sh [--skip-widget] [--skip-systemd] [--enable-service]"
      exit 0
      ;;
    *)
      echo "Nieznana opcja: $arg" >&2
      exit 1
      ;;
  esac
done

echo "[1/4] Środowisko Python (backend/.venv)"
command -v python3 >/dev/null 2>&1 || { echo "Brak polecenia python3." >&2; exit 1; }
if [[ ! -x "$VENV/bin/python" ]]; then
  python3 -m venv "$VENV"
fi
"$VENV/bin/python" -m pip install --upgrade pip
"$VENV/bin/python" -m pip install -r "$BACKEND/requirements.txt"

echo "[2/4] Konfiguracja ($CONFIG_FILE)"
mkdir -p "$CONFIG_DIR"
chmod 700 "$CONFIG_DIR"
if [[ ! -f "$CONFIG_FILE" ]]; then
  cp "$BACKEND/config.example.toml" "$CONFIG_FILE"
  chmod 600 "$CONFIG_FILE"
  echo "  Utworzono wzór: $CONFIG_FILE (chmod 600)."
  echo "  Uzupełnij dev_id, ip, local_key i username, potem uruchom:"
  echo "    $VENV/bin/python -m energy_backend.config set-password"
else
  chmod 600 "$CONFIG_FILE"
  echo "  Istniejąca konfiguracja zachowana: $CONFIG_FILE"
fi

if [[ "$SKIP_SYSTEMD" -eq 0 ]]; then
  echo "[3/4] Jednostka systemd --user ($SERVICE_DST)"
  mkdir -p "$SYSTEMD_DIR"
  # Podstawiamy rzeczywistą ścieżkę do repozytorium zamiast domyślnej %h/projekt-energii.
  sed \
    -e "s|^WorkingDirectory=.*|WorkingDirectory=$BACKEND|" \
    -e "s|^ExecStart=.*|ExecStart=$VENV/bin/python -m energy_backend.main|" \
    "$SERVICE_SRC" > "$SERVICE_DST"
  if command -v systemctl >/dev/null 2>&1; then
    if systemctl --user daemon-reload 2>/dev/null; then
      if [[ "$ENABLE_SERVICE" -eq 1 ]]; then
        systemctl --user enable --now "$SERVICE_NAME"
        echo "  Usługa włączona i uruchomiona: $SERVICE_NAME"
      else
        echo "  Po uzupełnieniu konfiguracji i hasła uruchom:"
        echo "    systemctl --user enable --now $SERVICE_NAME"
      fi
    else
      echo "  Nie udało się połączyć z systemd --user; plik jednostki został zapisany."
      echo "  W sesji użytkownika uruchom: systemctl --user daemon-reload && systemctl --user enable --now $SERVICE_NAME"
    fi
  else
    echo "  Brak systemctl; plik jednostki został zapisany w $SERVICE_DST"
  fi
else
  echo "[3/4] Jednostka systemd: pominięto (--skip-systemd)"
fi

if [[ "$SKIP_WIDGET" -eq 0 ]]; then
  echo "[4/4] Widget Plasma 6"
  if [[ -z "$WIDGET" ]]; then
    echo "  Nie znaleziono paczki widgetu (widget/*/metadata.json)." >&2
    exit 1
  fi
  if command -v kpackagetool6 >/dev/null 2>&1; then
    ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
    WIDGET_ID="$("$VENV/bin/python" -c "import json,sys; print(json.load(open(sys.argv[1]))['KPlugin']['Id'])" "$WIDGET/metadata.json")"
    if [[ -f "$WIDGET/contents/icons/$WIDGET_ID.svg" ]]; then
      mkdir -p "$ICON_DIR"
      cp "$WIDGET/contents/icons/$WIDGET_ID.svg" "$ICON_DIR/$WIDGET_ID.svg"
    fi
    kpackagetool6 --type Plasma/Applet --upgrade "$WIDGET" \
      || kpackagetool6 --type Plasma/Applet --install "$WIDGET"
    echo "  Widget zainstalowany. Dodaj 'Monitor energii' na panel lub do zasobnika systemowego."
  else
    echo "  Brak polecenia kpackagetool6 (wymagana Plasma 6)." >&2
    exit 1
  fi
else
  echo "[4/4] Widget Plasma 6: pominięto (--skip-widget)"
fi

echo "Gotowe."
