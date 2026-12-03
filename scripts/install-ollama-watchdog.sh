#!/usr/bin/env bash
# Install the Ollama watchdog as a per-user LaunchAgent (runs every minute).
# Safe to re-run.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="local.hustomten.ollama-watchdog"
SRC="$REPO_DIR/launchd/$LABEL.plist"
DEST="$HOME/Library/LaunchAgents/$LABEL.plist"
PYTHON=/opt/homebrew/bin/python3 # the interpreter in the plist

if ! "$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then
  echo "The watchdog needs Python 3.12 or later at $PYTHON: brew install python" >&2
  exit 1
fi

mkdir -p "$HOME/Library/Logs/hustomten" "$HOME/Library/LaunchAgents"
sed -e "s|__HOME__|$HOME|g" -e "s|__REPO__|$REPO_DIR|g" "$SRC" > "$DEST"
plutil -lint "$DEST"

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
# bootout returns before a running watchdog has exited; bootstrapping too early fails with error 5.
for _ in $(seq 1 30); do
  launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || break
  sleep 1
done
launchctl bootstrap "gui/$(id -u)" "$DEST"
echo "Installed $LABEL; log: ~/Library/Logs/hustomten/ollama-watchdog.log"
