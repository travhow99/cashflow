#!/usr/bin/env bash
# Stops the background service and removes it. Your data (data/, backups/) is not touched; ./run.sh still works.
set -euo pipefail
LABEL=com.cashflow.app
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
echo "Cashflow background service removed. (Logs left in ~/Library/Logs/Cashflow/ - delete if you like.)"
