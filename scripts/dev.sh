#!/usr/bin/env bash
# Pomocnik deweloperski (PLAN.md §4). To nie jest instalator: ten powstanie
# w etapie 9 jako scripts/install.sh.
#
# Użycie: scripts/dev.sh <polecenie> [argumenty]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND="$ROOT/backend"
VENV="$BACKEND/.venv"
# Paczka widgetu: pierwszy katalog w widget/ z plikiem metadata.json.
WIDGET_META="$(ls "$ROOT"/widget/*/metadata.json 2>/dev/null | head -1 || true)"
WIDGET="${WIDGET_META:+$(dirname "$WIDGET_META")}"

usage() {
  cat <<'USAGE'
Użycie: scripts/dev.sh <polecenie> [argumenty]

  setup           utwórz backend/.venv i zainstaluj zależności (z pytest)
  test [...]      uruchom testy backendu (argumenty trafiają do pytest)
  mock [...]      uruchom atrapę backendu (tools/mock_backend.py)
  check-config    sprawdź ~/.config/energy-monitor/config.toml
  probe-local [...]  pokaż surowe odpowiedzi gniazdka (ustalenie skal DP 18/19/20)
  probe-cloud     pobierz próbkę danych z chmury Tuya i pokaż surowe odpowiedzi
  widget-install  zainstaluj lub zaktualizuj widget Plasma (kpackagetool6)
  widget-uninstall  usuń widget
  widget-pack     zbuduj paczkę dist/<id>-<wersja>.plasmoid
  widget-view [...]  uruchom widget w plasmoidviewer (np. -f horizontal)
  widget-test [...]  testy komponentów QML bez ekranu (wymaga PySide6)
  help            ta pomoc
USAGE
}

# Python z venv, a gdy go nie ma, systemowy python3.
need() {
  command -v "$1" >/dev/null 2>&1 || {
    echo "Brak polecenia '$1'. $2" >&2
    exit 1
  }
}

need_widget() {
  [[ -n "$WIDGET" ]] || {
    echo "Nie znaleziono paczki widgetu (widget/*/metadata.json)." >&2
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
    echo "Gotowe. Uruchom: scripts/dev.sh test"
    ;;
  test)
    if ! py -c "import pytest" 2>/dev/null; then
      echo "Brak pytest. Uruchom najpierw: scripts/dev.sh setup" >&2
      exit 1
    fi
    cd "$BACKEND"
    py -m pytest "$@"
    ;;
  mock)
    py "$ROOT/tools/mock_backend.py" "$@"
    ;;
  check-config)
    cd "$BACKEND"
    py -m energy_backend.config check "$@"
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
    need kpackagetool6 "To narzędzie jest częścią Plasmy 6 (sprawdź: plasmashell --version)."
    ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
    ID="$(widget_id)"
    if [[ -f "$WIDGET/contents/icons/$ID.svg" ]]; then
      mkdir -p "$ICON_DIR"
      cp "$WIDGET/contents/icons/$ID.svg" "$ICON_DIR/$ID.svg"
    fi
    kpackagetool6 --type Plasma/Applet --upgrade "$WIDGET" \
      || kpackagetool6 --type Plasma/Applet --install "$WIDGET"
    cat <<'MSG'

Zainstalowano. Dodaj widget na panel: prawy przycisk na panelu, "Dodaj widżety",
"Monitor energii". Żeby ikona była obok zegara: prawy przycisk na zasobniku,
"Skonfiguruj zasobnik systemowy", zakładka "Wpisy".
Jeśli po aktualizacji nie widać zmian, uruchom Plasmę ponownie:
  systemctl --user restart plasma-plasmashell.service
  (albo: kquitapp6 plasmashell && kstart plasmashell)
MSG
    ;;
  widget-uninstall)
    need_widget
    need kpackagetool6 "To narzędzie jest częścią Plasmy 6."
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
    need plasmoidviewer "Zainstaluj pakiet plasma-sdk."
    plasmoidviewer -a "$WIDGET" "$@"
    ;;
  widget-test)
    if ! py -c "import PySide6.QtQml, pytest" 2>/dev/null; then
      echo "Brak PySide6 lub pytest. Zainstaluj: pip install -r widget/requirements-dev.txt" >&2
      echo "(do venv: backend/.venv/bin/pip install -r widget/requirements-dev.txt)" >&2
      exit 1
    fi
    QT_QPA_PLATFORM=offscreen py -m pytest "$ROOT/widget/tests" "$@"
    ;;
  help | -h | --help)
    usage
    ;;
  *)
    echo "Nieznane polecenie: $cmd" >&2
    usage >&2
    exit 1
    ;;
esac
