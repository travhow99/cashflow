#!/usr/bin/env bash
# Restart the background service (use after changing backend code). `--build` also rebuilds the web UI first.
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${PORT:-8000}"
if [ "${1:-}" = "--build" ]; then (cd "$APP_DIR/frontend" && npm run build --silent); fi
launchctl kickstart -k "gui/$(id -u)/com.cashflow.app"
for i in 1 2 3 4 5 6 7 8 9 10; do
  sleep 1
  if curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then echo "Cashflow restarted and healthy."; exit 0; fi
done
echo "Restarted but not answering after 10s. See ~/Library/Logs/Cashflow/cashflow.log"; exit 1
