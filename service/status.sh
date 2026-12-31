#!/usr/bin/env bash
# Is the background service installed, running and answering?
PORT="${PORT:-8000}"
launchctl print "gui/$(id -u)/com.cashflow.app" 2>/dev/null | grep -E "state =|pid =|last exit" || echo "Not installed as a service."
curl -fsS "http://127.0.0.1:$PORT/api/health" && echo || echo "Not answering on port $PORT."
echo "Log: ~/Library/Logs/Cashflow/cashflow.log"; tail -n 5 "$HOME/Library/Logs/Cashflow/cashflow.log" 2>/dev/null
