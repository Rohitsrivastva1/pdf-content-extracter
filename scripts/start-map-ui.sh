#!/usr/bin/env bash
# Start FastAPI (:8000) + Angular (:4200) for local map UI.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

# Free ports if stale processes linger
for port in 8000 4200; do
  if lsof -tiTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
    lsof -tiTCP:"$port" -sTCP:LISTEN | xargs kill 2>/dev/null || true
    sleep 0.4
  fi
done

mkdir -p /tmp
# Only reload when api/ changes — watching the whole repo restarts/kills the server
python3 -m uvicorn api.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir api \
  > /tmp/hh-api.log 2>&1 &
API_PID=$!

# Wait for API
for i in $(seq 1 30); do
  if curl -sf http://127.0.0.1:8000/api/health >/dev/null; then
    echo "API ready  http://127.0.0.1:8000  (pid $API_PID)"
    break
  fi
  sleep 0.3
  if ! kill -0 "$API_PID" 2>/dev/null; then
    echo "API failed to start — see /tmp/hh-api.log"
    tail -40 /tmp/hh-api.log
    exit 1
  fi
done

cd "$ROOT/web"
npm start -- --host 127.0.0.1 --port 4200
