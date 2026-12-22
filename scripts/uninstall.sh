#!/usr/bin/env bash
# Removes everything the installer created:
#   - the energy-backend.service systemd user unit (stopped, disabled, deleted,
#     daemon-reload),
#   - the Plasma widget package (kpackagetool6) and its copied icon,
#   - optionally: the keyring password entry, the configuration directory
#     (~/.config/energy-monitor, contains local_key), the history cache
#     (~/.local/share/energy-monitor) and this repository clone.
#
# Usage: scripts/uninstall.sh [--yes] [--keep-data] [--keep-clone]
#   --yes         non-interactive: also remove config/cache/keyring and the clone
#   --keep-data   never remove config/cache/keyring (overrides prompts)
#   --keep-clone  never remove this repository directory
#
# Note: if the widget still sits on your panel, remove it there first —
# uninstalling the package turns its instance into a broken placeholder.
set -uo pipefail

# ROOT must survive the self-copy re-exec below (from a temp file that copy
# would otherwise resolve to /tmp). The outer run exports it; inner runs reuse.
ROOT="${ENERGY_MONITOR_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
SERVICE_NAME="energy-backend.service"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/energy-monitor"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/energy-monitor"
SYSTEMD_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
WIDGET_ID="io.github.avaray.plasma6tuyaenergymonitor"
for meta in "$ROOT"/widget/*/metadata.json; do
  [[ -f "$meta" ]] || continue
  WIDGET_ID="$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['KPlugin']['Id'])" \
    "$meta" 2>/dev/null || echo "$WIDGET_ID")"
  break
done

ASSUME_YES=0
KEEP_DATA=0
KEEP_CLONE=0
for arg in "$@"; do
  case "$arg" in
    --yes) ASSUME_YES=1 ;;
    --keep-data) KEEP_DATA=1 ;;
    --keep-clone) KEEP_CLONE=1 ;;
    -h|--help)
      echo "Usage: scripts/uninstall.sh [--yes] [--keep-data] [--keep-clone]"
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 1
      ;;
  esac
done

# The clone removal at the end deletes this script too; run from a temp copy
# so bash does not trip over its own unlinked file.
if [[ -z "${ENERGY_MONITOR_UNINSTALL_INNER:-}" && "$KEEP_CLONE" == 0 ]]; then
  TMP_COPY="$(mktemp)"
  cp "${BASH_SOURCE[0]}" "$TMP_COPY"
  chmod +x "$TMP_COPY"
  trap 'rm -f "$TMP_COPY"' EXIT
  ENERGY_MONITOR_UNINSTALL_INNER=1 ENERGY_MONITOR_ROOT="$ROOT" exec "$TMP_COPY" "$@"
fi

ask_remove() {
  # $1 = prompt text; prints "yes" when removal is approved.
  local prompt="$1"
  if [[ "$ASSUME_YES" == 1 ]]; then
    echo "yes"
    return
  fi
  if [[ -t 0 ]] || { (exec 3</dev/tty) 2>/dev/null; }; then
    local reply=""
    read -r -p "$prompt [y/N] " reply </dev/tty || reply=""
    case "$reply" in y|Y|yes|YES) echo "yes" ;; *) echo "no" ;; esac
  else
    echo "no"
  fi
}

echo "Uninstalling Energy Monitor (widget id: $WIDGET_ID)"
echo "Note: remove the widget from your panel first if it is still there —"
echo "after package removal its instance becomes a broken placeholder."

# 1. systemd user service
if command -v systemctl >/dev/null 2>&1; then
  systemctl --user disable --now "$SERVICE_NAME" >/dev/null 2>&1 \
    && echo "Service stopped and disabled: $SERVICE_NAME" \
    || echo "Service was not active (or systemctl unavailable) — continuing."
fi
if [[ -f "$SYSTEMD_DIR/$SERVICE_NAME" ]]; then
  rm -f "$SYSTEMD_DIR/$SERVICE_NAME"
  echo "Removed unit: $SYSTEMD_DIR/$SERVICE_NAME"
fi
systemctl --user daemon-reload >/dev/null 2>&1 || true

# 2. Plasma widget package + copied icon
if command -v kpackagetool6 >/dev/null 2>&1; then
  if kpackagetool6 --type Plasma/Applet --list 2>/dev/null | grep -qx "$WIDGET_ID"; then
    kpackagetool6 --type Plasma/Applet --remove "$WIDGET_ID" \
      && echo "Removed widget package: $WIDGET_ID"
  else
    echo "Widget package not installed ($WIDGET_ID) — skipping."
  fi
fi
if [[ -f "$ICON_DIR/$WIDGET_ID.svg" ]]; then
  rm -f "$ICON_DIR/$WIDGET_ID.svg"
  echo "Removed icon: $ICON_DIR/$WIDGET_ID.svg"
fi

# 3. Configuration, history cache and the keyring password (optional)
REMOVE_DATA="no"
if [[ "$KEEP_DATA" == 1 ]]; then
  echo "Keeping configuration, history cache and keyring entry (--keep-data)."
elif [[ "$(ask_remove "Also remove the configuration (incl. local_key), history cache and keyring password?")" == "yes" ]]; then
  REMOVE_DATA="yes"
fi
if [[ "$REMOVE_DATA" == "yes" ]]; then
  PY="$ROOT/backend/.venv/bin/python"
  [[ -x "$PY" ]] || PY="$(command -v python3)"
  if [[ -n "$PY" && -f "$CONFIG_DIR/config.toml" ]]; then
    USERNAME="$("$PY" -c "
import sys, tomllib
with open(sys.argv[1], 'rb') as fh:
    print(tomllib.load(fh).get('cloud', {}).get('username', ''))
" "$CONFIG_DIR/config.toml" 2>/dev/null || true)"
    if [[ -n "${USERNAME:-}" ]]; then
      "$PY" -c "
import keyring, sys
try:
    keyring.delete_password('energy-monitor', sys.argv[1])
    print('Keyring entry removed.')
except Exception as exc:
    print(f'Keyring entry not removed ({exc}); remove it in your password manager.')
" "$USERNAME" 2>/dev/null \
        || echo "Keyring entry not removed (keyring unavailable here)."
    fi
  fi
  rm -rf "$CONFIG_DIR"
  echo "Removed configuration: $CONFIG_DIR"
  rm -rf "$DATA_DIR"
  echo "Removed history cache: $DATA_DIR"
fi

# 4. This repository clone (optional; we are running from a temp copy)
REMOVE_CLONE="no"
if [[ "$KEEP_CLONE" == 1 ]]; then
  echo "Keeping this repository clone (--keep-clone): $ROOT"
elif [[ "$(ask_remove "Also remove this whole project directory: $ROOT ?")" == "yes" ]]; then
  REMOVE_CLONE="yes"
fi
if [[ "$REMOVE_CLONE" == "yes" ]]; then
  # Hard safety net: never delete a directory that is not a project clone.
  if [[ "$ROOT" == "/" || "$ROOT" == "/tmp" || "$ROOT" == "$HOME" \
      || ! -f "$ROOT/scripts/uninstall.sh" ]]; then
    echo "Refusing to remove suspicious project path: $ROOT" >&2
  else
    rm -rf "$ROOT"
    echo "Removed project directory: $ROOT"
  fi
fi

echo "Done. The backend logs stay in the journal (journalctl --user -u $SERVICE_NAME)."
