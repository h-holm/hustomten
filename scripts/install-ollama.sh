#!/usr/bin/env bash
# Install Ollama (Homebrew formula) and run it as a per-user LaunchAgent
# with the settings in launchd/local.hustomten.ollama.plist. Safe to re-run.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="local.hustomten.ollama"
SRC="$REPO_DIR/launchd/$LABEL.plist"
DEST="$HOME/Library/LaunchAgents/$LABEL.plist"
MODEL="${MODEL:-qwen3.5:4b}"

if ! command -v ollama >/dev/null 2>&1; then
  brew install ollama
fi

# Don't run two servers: Homebrew's own service must stay off.
if grep -q '^ollama .*started' < <(brew services list); then
  echo "Stopping Homebrew's ollama service (we use our own LaunchAgent)"
  brew services stop ollama
fi

mkdir -p "$HOME/Library/Logs/hustomten" "$HOME/Library/LaunchAgents"
sed "s|__HOME__|$HOME|g" "$SRC" > "$DEST"
plutil -lint "$DEST"

# (Re)load the agent so plist changes take effect.
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
# bootout returns before the old server has exited; bootstrapping too early fails with error 5.
for _ in $(seq 1 30); do
  launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || break
  sleep 1
done
launchctl bootstrap "gui/$(id -u)" "$DEST"

echo "Waiting for Ollama on :11434 ..."
for _ in $(seq 1 30); do
  curl -fsS http://127.0.0.1:11434/api/version >/dev/null 2>&1 && break
  sleep 1
done
curl -fsS http://127.0.0.1:11434/api/version && echo

if [[ "${SKIP_PULL:-0}" != "1" ]]; then
  ollama pull "$MODEL"
fi
