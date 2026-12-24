#!/usr/bin/env bash
# Energy Monitor project installer (docs/PROJECT.md, stage 9):
#   1. creates backend/.venv and installs the Python dependencies,
#   2. prepares the ~/.config/energy-monitor/config.toml template (if it does not exist),
#   3. installs the systemd --user unit with the real repository paths,
#   4. installs or updates the Plasma 6 widget (kpackagetool6).
#
# Usage: scripts/install.sh [--skip-widget] [--skip-systemd] [--enable-service]
#                             [--non-interactive]
# With a fresh template configuration and an available terminal, the installer asks
# for the socket/account data and enables the service right away (unless --non-interactive
# or ENERGY_MONITOR_NONINTERACTIVE=1).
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
SERVICE_STARTED=0
NONINTERACTIVE="${ENERGY_MONITOR_NONINTERACTIVE:-0}"

for arg in "$@"; do
  case "$arg" in
    --skip-widget) SKIP_WIDGET=1 ;;
    --skip-systemd) SKIP_SYSTEMD=1 ;;
    --enable-service) ENABLE_SERVICE=1 ;;
    --non-interactive) NONINTERACTIVE=1 ;;
    -h|--help)
      echo "Usage: scripts/install.sh [--skip-widget] [--skip-systemd] [--enable-service] [--non-interactive]"
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 1
      ;;
  esac
done

echo "[1/4] Python environment (backend/.venv)"
command -v python3 >/dev/null 2>&1 || { echo "Missing python3 command." >&2; exit 1; }
python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' || {
  echo "Python >= 3.11 (tomllib) is required. Install a newer Python and run again." >&2
  exit 1
}
if [[ ! -x "$VENV/bin/python" ]]; then
  if ! python3 -m venv "$VENV"; then
    echo "Failed to create the venv. On Debian/Ubuntu also install: sudo apt-get install -y python3-venv" >&2
    exit 1
  fi
fi
"$VENV/bin/python" -m pip install --upgrade pip
"$VENV/bin/python" -m pip install -r "$BACKEND/requirements.txt"

echo "[2/4] Configuration ($CONFIG_FILE)"
mkdir -p "$CONFIG_DIR"
chmod 700 "$CONFIG_DIR"
if [[ ! -f "$CONFIG_FILE" ]]; then
  cp "$BACKEND/config.example.toml" "$CONFIG_FILE"
  chmod 600 "$CONFIG_FILE"
  echo "  Template created: $CONFIG_FILE (chmod 600)."
  echo "  Fill in dev_id, ip, local_key and username, then run:"
  echo "    $VENV/bin/python -m energy_backend.config set-password"
else
  chmod 600 "$CONFIG_FILE"
  echo "  Existing configuration kept: $CONFIG_FILE"
fi

# Fresh template -> ask for the data (only with an available terminal).
prompt_read() {
  local var="$1" label="$2" default="${3:-}" hidden="${4:-0}" reply=""
  if [[ "$hidden" == 1 ]]; then
    read -r -s -p "$label" reply </dev/tty || reply=""
    echo "" >&2
  else
    read -r -p "$label" reply </dev/tty || reply=""
  fi
  [[ -z "$reply" && -n "$default" ]] && reply="$default"
  printf -v "$var" '%s' "$reply"
}

HAS_TTY=0
if [[ -t 0 ]] || { (exec 3</dev/tty) 2>/dev/null; }; then
  HAS_TTY=1
fi
if [[ "$NONINTERACTIVE" != 1 && "$HAS_TTY" == 1 ]] \
    && grep -qE 'ENTER_YOUR|your@email' "$CONFIG_FILE"; then
  echo "  The configuration is still a template — enter the data (empty Enter = skip/default):"
  # Optional: find the plug on the LAN first (IP + dev_id from its broadcast;
  # the local_key only when TinyTuya already knows it). The interactive picker
  # prints the prompts on stderr (redirected to /dev/tty) and one JSON object on stdout.
  CFG_IP_DISC="" CFG_DEV_DISC="" CFG_KEY_DISC="" CFG_VER_DISC=""
  prompt_read CFG_DISCOVER "  Scan the LAN for Tuya plugs now (about 12 s)? [y/N]: " ""
  if [[ "$CFG_DISCOVER" =~ ^[yY](es)?$ ]]; then
    echo "  Scanning the network..."
    if DISCOVERED_JSON="$(cd "$BACKEND" && "$VENV/bin/python" -m energy_backend.discovery --interactive --timeout 12 2>/dev/tty)" \
        && [[ -n "$DISCOVERED_JSON" && "$DISCOVERED_JSON" != "null" ]]; then
      # Turn the chosen device into shell assignments (shlex-quoted, so even a
      # hostile broadcast cannot inject shell code) and pick them up as defaults.
      eval "$(DISCOVERED_JSON="$DISCOVERED_JSON" "$VENV/bin/python" - <<'PY'
import json, os, shlex
device = json.loads(os.environ["DISCOVERED_JSON"])
def val(key, env_name):
    value = device.get(key)
    print(f"{env_name}={shlex.quote(str(value) if value is not None else '')}")
val("ip", "CFG_IP_DISC")
val("dev_id", "CFG_DEV_DISC")
val("local_key", "CFG_KEY_DISC")
val("version", "CFG_VER_DISC")
PY
)"
      FOUND_DESC="$CFG_IP_DISC"
      if [[ -n "$CFG_DEV_DISC" ]]; then
        FOUND_DESC+=" (dev_id $CFG_DEV_DISC${CFG_VER_DISC:+, protocol $CFG_VER_DISC})"
      elif [[ -n "$CFG_VER_DISC" ]]; then
        FOUND_DESC+=" (protocol $CFG_VER_DISC)"
      fi
      echo "  Found: $FOUND_DESC"
    else
      echo "  No plug picked — please enter the data manually below."
    fi
  fi
  # Values already obtained from the scan are taken over without asking
  # again; only the missing ones are prompted for.
  if [[ -n "$CFG_IP_DISC" ]]; then
    CFG_IP="$CFG_IP_DISC"
    echo "  Socket IP address: $CFG_IP (from scan)"
  else
    prompt_read CFG_IP "  Socket IP address [192.168.0.50]: " "192.168.0.50"
  fi
  if [[ -n "$CFG_DEV_DISC" ]]; then
    CFG_DEV_ID="$CFG_DEV_DISC"
    echo "  Socket dev_id: $CFG_DEV_ID (from scan)"
  else
    prompt_read CFG_DEV_ID "  Socket dev_id: "
  fi
  if [[ -n "$CFG_KEY_DISC" ]]; then
    CFG_LOCAL_KEY="$CFG_KEY_DISC"
    echo "  Socket local_key: taken from the scan (hidden)"
  else
    prompt_read CFG_LOCAL_KEY "  Socket local_key: " "" 1
  fi
  prompt_read CFG_USERNAME "  LEDVANCE/Tuya account e-mail: "
  prompt_read CFG_COUNTRY "  Account country code [48]: " "48"
  prompt_read CFG_PASSWORD "  LEDVANCE/Tuya account password: " "" 1
  if [[ "$CFG_COUNTRY" =~ ^[0-9]+$ ]]; then
    CFG_COUNTRY_OK="$CFG_COUNTRY"
  else
    echo "  Skipping the country code (not a number): $CFG_COUNTRY" >&2
    CFG_COUNTRY_OK=""
  fi
  if ! CFG_IP="$CFG_IP" CFG_DEV_ID="$CFG_DEV_ID" CFG_LOCAL_KEY="$CFG_LOCAL_KEY" \
      CFG_USERNAME="$CFG_USERNAME" CFG_COUNTRY="$CFG_COUNTRY_OK" CFG_PROTOCOL="$CFG_VER_DISC" \
      "$VENV/bin/python" - "$BACKEND" "$CONFIG_FILE" <<'PY'
import os, sys
sys.path.insert(0, sys.argv[1])
from energy_backend.config import update_config_file
kwargs = {}
for env, key in (("CFG_IP", "ip"), ("CFG_DEV_ID", "dev_id"),
                 ("CFG_LOCAL_KEY", "local_key"), ("CFG_USERNAME", "username")):
    if os.environ.get(env):
        kwargs[key] = os.environ[env]
if os.environ.get("CFG_COUNTRY"):
    kwargs["country_code"] = int(os.environ["CFG_COUNTRY"])
if os.environ.get("CFG_PROTOCOL"):
    kwargs["protocol_version"] = os.environ["CFG_PROTOCOL"]
update_config_file(sys.argv[2], **kwargs)
PY
  then
    echo "  Failed to save the configuration! Fill it in manually: $CONFIG_FILE" >&2
  fi
  if [[ -n "${CFG_PASSWORD:-}" && -n "${CFG_USERNAME:-}" ]]; then
    if CFG_PASSWORD="$CFG_PASSWORD" "$VENV/bin/python" - "$BACKEND" "$CFG_USERNAME" <<'PY'
import os, sys
sys.path.insert(0, sys.argv[1])
from energy_backend.config import store_password
store_password(sys.argv[2], os.environ["CFG_PASSWORD"])
PY
    then
      echo "  Password saved to the keyring."
    else
      echo "  Failed to save the password to the keyring. Save it later:" >&2
      echo "    (cd backend && .venv/bin/python -m energy_backend.config set-password)" >&2
    fi
  fi
  unset CFG_PASSWORD
  if [[ "$SKIP_SYSTEMD" -eq 0 ]]; then
    ENABLE_SERVICE=1
  fi
fi

if [[ "$SKIP_SYSTEMD" -eq 0 ]]; then
  echo "[3/4] systemd --user unit ($SERVICE_DST)"
  mkdir -p "$SYSTEMD_DIR"
  # Substitute the real repository path for the default %h/projekt-energii.
  sed \
    -e "s|^WorkingDirectory=.*|WorkingDirectory=$BACKEND|" \
    -e "s|^ExecStart=.*|ExecStart=$VENV/bin/python -m energy_backend.main|" \
    "$SERVICE_SRC" > "$SERVICE_DST"
  if command -v systemctl >/dev/null 2>&1; then
    if systemctl --user daemon-reload 2>/dev/null; then
      if [[ "$ENABLE_SERVICE" -eq 1 ]]; then
        systemctl --user enable --now "$SERVICE_NAME"
        SERVICE_STARTED=1
        echo "  Service enabled and started: $SERVICE_NAME"
      else
        echo "  Once the configuration and password are filled in, run:"
        echo "    systemctl --user enable --now $SERVICE_NAME"
      fi
    else
      echo "  Could not connect to systemd --user; the unit file was saved."
      echo "  In the user session run: systemctl --user daemon-reload && systemctl --user enable --now $SERVICE_NAME"
    fi
  else
    echo "  No systemctl; the unit file was saved to $SERVICE_DST"
  fi
else
  echo "[3/4] systemd unit: skipped (--skip-systemd)"
fi

if [[ "$SKIP_WIDGET" -eq 0 ]]; then
  echo "[4/4] Plasma 6 widget"
  if [[ -z "$WIDGET" ]]; then
    echo "  Widget package not found (widget/*/metadata.json)." >&2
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
    echo "  Widget installed. Add 'Energy Monitor' to a panel or to the system tray."
  else
    echo "  Missing kpackagetool6 command (Plasma 6 required)." >&2
    exit 1
  fi
else
  echo "[4/4] Plasma 6 widget: skipped (--skip-widget)"
fi

if [[ "$SERVICE_STARTED" -eq 1 ]]; then
  echo "Verifying the backend (GET /health)..."
  if ! "$VENV/bin/python" - "$BACKEND" "$CONFIG_FILE" <<'PY'
import json, sys, time, urllib.request
sys.path.insert(0, sys.argv[1])
from energy_backend.config import load_config
cfg = load_config(sys.argv[2])
url = f"http://{cfg.server.host}:{cfg.server.port}/health"
for _ in range(30):
    try:
        with urllib.request.urlopen(url, timeout=2) as resp:
            data = json.load(resp)
        print(f"  /health OK (socket online: {data.get('device_online')})")
        raise SystemExit(0)
    except SystemExit:
        raise
    except Exception:
        time.sleep(0.5)
print("  /health does not respond", file=sys.stderr)
raise SystemExit(1)
PY
  then
    echo "  Backend does not respond. See the journal: journalctl --user -u $SERVICE_NAME -n 50" >&2
    exit 1
  fi
fi

echo "Done."
