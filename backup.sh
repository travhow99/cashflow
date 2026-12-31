#!/usr/bin/env bash
# Take a backup right now (also runs nightly at 03:00 while the app is up).
cd "$(dirname "$0")/backend" && .venv/bin/python -c "from app.backup import backup_now; print(backup_now('manual'))"
