#!/usr/bin/env bash
# Start FastAPI (:8000) + Angular (:4200) for local map UI.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# Free ports if stale processes linger
for port in 8000 4200; do
  if lsof -tiTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
    lsof -tiTCP:"$port" -sTCP:LISTEN | xargs kill 2>/dev/null || true
    sleep 0.4
  fi
done

mkdir -p /tmp
# Keep API alive after this script focuses on Angular (nohup + disown)
nohup python3 -m uvicorn api.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir api \
  > /tmp/hh-api.log 2>&1 &
API_PID=$!
disown "$API_PID" 2>/dev/null || true

# Wait for API (POST-only health)
for i in $(seq 1 40); do
  if curl -sf -X POST http://127.0.0.1:8000/api/health -H 'Content-Type: application/json' -d '{}' >/dev/null; then
    echo "API ready  http://127.0.0.1:8000  (pid $API_PID)"
    break
  fi
  sleep 0.3
  if ! kill -0 "$API_PID" 2>/dev/null; then
    echo "API failed to start — see /tmp/hh-api.log"
    tail -40 /tmp/hh-api.log
    exit 1
  fi
  if [ "$i" -eq 40 ]; then
    echo "API health timed out — see /tmp/hh-api.log"
    tail -40 /tmp/hh-api.log
    exit 1
  fi
done

cd "$ROOT/web"
npm start -- --host 127.0.0.1 --port 4200
