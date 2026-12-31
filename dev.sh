#!/usr/bin/env bash
# Dev: API with autoreload on :8000, Vite with hot reload on :5173 (proxies /api).
set -euo pipefail
cd "$(dirname "$0")"
(cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000) &
API=$!
trap 'kill $API' EXIT
cd frontend && npm run dev
