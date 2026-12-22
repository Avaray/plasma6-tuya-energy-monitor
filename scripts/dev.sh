#!/usr/bin/env bash
# Developer helper (docs/PROJECT.md §4). This is not the installer: that lives
# in scripts/install.sh.
#
# Usage: scripts/dev.sh <command> [arguments]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND="$ROOT/backend"
VENV="$BACKEND/.venv"
# Widget package: the first directory in widget/ with a metadata.json file.
WIDGET_META="$(ls "$ROOT"/widget/*/metadata.json 2>/dev/null | head -1 || true)"
WIDGET="${WIDGET_META:+$(dirname "$WIDGET_META")}"

usage() {
  cat <<'USAGE'
Usage: scripts/dev.sh <command> [arguments]

  setup           create backend/.venv and install dependencies (with pytest)
  test [...]      run the backend tests (arguments go to pytest)
  lint [...]      static analysis of the Python code (ruff; arguments go to ruff)
  fmt [...]       format the Python code (ruff format; arguments go to ruff)
  mock [...]      run the backend mock (tools/mock_backend.py)
  check-config    check ~/.config/energy-monitor/config.toml
  discover [...]  scan the LAN for Tuya plugs (options: --timeout, --json, --interactive)
  probe-local [...]  show raw socket responses (determining DP 18/19/20 scales)
  probe-cloud     fetch a sample of Tuya cloud data and show the raw responses
  widget-install  install or update the Plasma widget (kpackagetool6)
  widget-uninstall  remove the widget
  widget-pack     build the dist/<id>-<version>.plasmoid package
  widget-view [...]  run the widget in plasmoidviewer (e.g. -f horizontal)
  widget-test [...]  headless QML component tests (requires PySide6)
  help            this help
USAGE
}

# Python from the venv, or the system python3 when there is none.
need() {
  command -v "$1" >/dev/null 2>&1 || {
    echo "Missing '$1' command. $2" >&2
    exit 1
  }
}

need_widget() {
  [[ -n "$WIDGET" ]] || {
    echo "Widget package not found (widget/*/metadata.json)." >&2
    exit 1
  }
}

widget_id() {
  py -c "import json,sys; print(json.load(open(sys.argv[1]))['KPlugin']['Id'])" "$WIDGET/metadata.json"
}

py() {
  if [[ -x "$VENV/bin/python" ]]; then
    "$VENV/bin/python" "$@"
  else
    python3 "$@"
  fi
}

cmd="${1:-help}"
shift || true

case "$cmd" in
  setup)
    python3 -m venv "$VENV"
    "$VENV/bin/python" -m pip install --upgrade pip
    "$VENV/bin/python" -m pip install -r "$BACKEND/requirements-dev.txt"
    echo "Done. Run: scripts/dev.sh test"
    ;;
  test)
    if ! py -c "import pytest" 2>/dev/null; then
      echo "Missing pytest. Run first: scripts/dev.sh setup" >&2
      exit 1
    fi
    cd "$BACKEND"
    py -m pytest "$@"
    ;;
  lint)
    if ! py -c "import ruff" 2>/dev/null && [[ ! -x "$VENV/bin/ruff" ]]; then
      echo "Missing ruff. Install: $VENV/bin/pip install -r $BACKEND/requirements-dev.txt" >&2
      exit 1
    fi
    if [[ -x "$VENV/bin/ruff" ]]; then
      "$VENV/bin/ruff" check "$ROOT/backend/energy_backend" "$ROOT/tools" \
        "$ROOT/backend/tests" "$ROOT/widget/tests" "$@"
    else
      py -m ruff check "$ROOT/backend/energy_backend" "$ROOT/tools" \
        "$ROOT/backend/tests" "$ROOT/widget/tests" "$@"
    fi
    ;;
  fmt)
    if ! py -c "import ruff" 2>/dev/null && [[ ! -x "$VENV/bin/ruff" ]]; then
      echo "Missing ruff. Install: $VENV/bin/pip install -r $BACKEND/requirements-dev.txt" >&2
      exit 1
    fi
    if [[ -x "$VENV/bin/ruff" ]]; then
      "$VENV/bin/ruff" format "$ROOT/backend/energy_backend" "$ROOT/tools" \
        "$ROOT/backend/tests" "$ROOT/widget/tests" "$@"
    else
      py -m ruff format "$ROOT/backend/energy_backend" "$ROOT/tools" \
        "$ROOT/backend/tests" "$ROOT/widget/tests" "$@"
    fi
    ;;
  mock)
    py "$ROOT/tools/mock_backend.py" "$@"
    ;;
  check-config)
    cd "$BACKEND"
    py -m energy_backend.config check "$@"
    ;;
  discover)
    cd "$BACKEND"
    py -m energy_backend.discovery "$@"
    ;;
  probe-local)
    cd "$BACKEND"
    py -m energy_backend.local probe "$@"
    ;;
  probe-cloud)
    cd "$BACKEND"
    py -m energy_backend.cloud probe "$@"
    ;;
  widget-install)
    need_widget
    need kpackagetool6 "This tool is part of Plasma 6 (check: plasmashell --version)."
    ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
    ID="$(widget_id)"
    if [[ -f "$WIDGET/contents/icons/$ID.svg" ]]; then
      mkdir -p "$ICON_DIR"
      cp "$WIDGET/contents/icons/$ID.svg" "$ICON_DIR/$ID.svg"
    fi
    kpackagetool6 --type Plasma/Applet --upgrade "$WIDGET" \
      || kpackagetool6 --type Plasma/Applet --install "$WIDGET"
    cat <<'MSG'

Installed. Add the widget to a panel: right-click the panel, "Add Widgets",
"Energy Monitor". For the icon next to the clock: right-click the tray,
"Configure system tray", tab "Entries".
If changes are not visible after an update, restart Plasma:
  systemctl --user restart plasma-plasmashell.service
  (or: kquitapp6 plasmashell && kstart plasmashell)
MSG
    ;;
  widget-uninstall)
    need_widget
    need kpackagetool6 "This tool is part of Plasma 6."
    ID="$(widget_id)"
    kpackagetool6 --type Plasma/Applet --remove "$ID"
    rm -f "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps/$ID.svg"
    ;;
  widget-pack)
    need_widget
    py - "$WIDGET" "$ROOT/dist" <<'PY'
import json, pathlib, sys, zipfile

widget = pathlib.Path(sys.argv[1])
dist = pathlib.Path(sys.argv[2])
meta = json.loads((widget / "metadata.json").read_text(encoding="utf-8"))
plugin_id = meta["KPlugin"]["Id"]
version = meta["KPlugin"].get("Version", "0.0.0")
dist.mkdir(parents=True, exist_ok=True)
out = dist / f"{plugin_id}-{version}.plasmoid"
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
    for path in sorted(widget.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            zf.write(path, path.relative_to(widget).as_posix())
print(out)
PY
    ;;
  widget-view)
    need_widget
    need plasmoidviewer "Install the plasma-sdk package."
    plasmoidviewer -a "$WIDGET" "$@"
    ;;
  widget-test)
    if ! py -c "import PySide6.QtQml, pytest" 2>/dev/null; then
      echo "Missing PySide6 or pytest. Install: pip install -r widget/requirements-dev.txt" >&2
      echo "(into the venv: backend/.venv/bin/pip install -r widget/requirements-dev.txt)" >&2
      exit 1
    fi
    QT_QPA_PLATFORM=offscreen py -m pytest "$ROOT/widget/tests" "$@"
    ;;
  help | -h | --help)
    usage
    ;;
  *)
    echo "Unknown command: $cmd" >&2
    usage >&2
    exit 1
    ;;
esac
