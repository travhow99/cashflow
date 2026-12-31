#!/usr/bin/env bash
# Installs Cashflow as a per-user background service (a macOS LaunchAgent). No sudo, nothing outside your home folder.
#   Starts when you log in, restarts itself if it crashes. Logs: ~/Library/Logs/Cashflow/cashflow.log
#   Remove it any time with service/uninstall-service.sh
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${PORT:-8000}"
LABEL=com.cashflow.app
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"

if launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then echo "Already installed. Use service/restart.sh, or uninstall-service.sh first."; exit 0; fi
if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "Port $PORT is in use (probably ./run.sh running in a Terminal). Stop that first (Ctrl-C in its window), then run this again."; exit 1
fi
[ -x "$APP_DIR/backend/.venv/bin/uvicorn" ] || { echo "backend/.venv is missing; see README first-time setup."; exit 1; }

echo "Building the web UI once..."
(cd "$APP_DIR/frontend" && npm install --silent && npm run build --silent)

mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs/Cashflow"
sed -e "s#__APP_DIR__#$APP_DIR#g" -e "s#__HOME__#$HOME#g" -e "s#__PORT__#$PORT#g" \
  "$APP_DIR/service/$LABEL.plist.template" > "$PLIST"
plutil -lint "$PLIST" >/dev/null
launchctl bootstrap "$DOMAIN" "$PLIST"
sleep 3
if curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null; then echo "Cashflow is running in the background on port $PORT."
else echo "Installed, but not answering yet. Check: tail -f ~/Library/Logs/Cashflow/cashflow.log"; fi
echo "Restart after changes:  $APP_DIR/service/restart.sh        (add --build if the web UI changed)"
echo "Remove:                 $APP_DIR/service/uninstall-service.sh"
