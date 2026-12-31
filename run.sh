#!/usr/bin/env bash
# Production-style: build the UI once, serve UI + API on one port, LAN-visible.
set -euo pipefail
cd "$(dirname "$0")"
(cd frontend && npm install --silent && npm run build --silent)
cd backend
IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || true)
echo ""
echo "  Cashflow on this Mac:   http://localhost:${PORT:-8000}"
[ -n "$IP" ] && echo "  On phones (same Wi-Fi): http://$(scutil --get LocalHostName 2>/dev/null || echo "$IP").local:${PORT:-8000}/#Add   (or http://$IP:${PORT:-8000}/#Add)"
echo ""
exec .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
