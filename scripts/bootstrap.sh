#!/usr/bin/env bash
# One-command installation (curl | bash):
#   curl -fsSL https://raw.githubusercontent.com/Avaray/plasma6-tuya-energy-monitor/main/scripts/bootstrap.sh | bash
#
# NOTE for the publisher: the repository name (plasma6-tuya-energy-monitor) is
# final; replace only the owner (Avaray) above and in REPO_URL below with the
# real GitHub owner when you create the repository.
# The installation can also be pointed elsewhere without editing the file:
#   ENERGY_MONITOR_REPO_URL=https://github.com/<owner>/<repo>.git bash bootstrap.sh
#
# The script clones the repo to ~/PROJECTS/plasma6-tuya-energy-monitor (an existing repo is updated
# via `git pull --ff-only`), then runs scripts/install.sh from that
# tree. The target directory is changed by ENERGY_MONITOR_HOME.
set -euo pipefail

REPO_URL="${ENERGY_MONITOR_REPO_URL:-https://github.com/Avaray/plasma6-tuya-energy-monitor.git}"
INSTALL_DIR="${ENERGY_MONITOR_HOME:-$HOME/PROJECTS/plasma6-tuya-energy-monitor}"

command -v git >/dev/null 2>&1 || {
  echo "Missing 'git' command. Install git and run the installation again." >&2
  exit 1
}

if [[ -d "$INSTALL_DIR/.git" ]]; then
  echo "Updating existing repository: $INSTALL_DIR"
  git -C "$INSTALL_DIR" pull --ff-only
elif [[ -e "$INSTALL_DIR" && -n "$(ls -A "$INSTALL_DIR" 2>/dev/null)" ]]; then
  echo "Directory $INSTALL_DIR exists and is not a git repository. Abort or set a different ENERGY_MONITOR_HOME." >&2
  exit 1
else
  mkdir -p "$(dirname "$INSTALL_DIR")"
  echo "Downloading repository to: $INSTALL_DIR"
  git clone "$REPO_URL" "$INSTALL_DIR"
fi

# With `curl | bash` stdin is the script stream; the installer's questions must
# reach the user's terminal, so we redirect stdin to /dev/tty
# (only when it can actually be opened - terminal-less sessions are skipped).
if [[ ! -t 0 ]]; then
  if { exec 3</dev/tty; } 2>/dev/null; then
    exec </dev/tty
    exec 3<&-
  fi
fi

exec "$INSTALL_DIR/scripts/install.sh" "$@"
