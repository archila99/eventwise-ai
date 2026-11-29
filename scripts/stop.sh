#!/usr/bin/env bash
# Stop the EventWise server started by scripts/start.sh. The database and Ollama are left as they are.
set -euo pipefail
cd "$(dirname "$0")/.."

PIDFILE=var/eventwise.pid
if [ ! -f "$PIDFILE" ]; then
  echo "EventWise is not running (no pid file)."
  exit 0
fi
PID="$(cat "$PIDFILE")"
if kill -0 "$PID" 2>/dev/null; then
  kill "$PID"
  for _ in $(seq 1 15); do
    kill -0 "$PID" 2>/dev/null || break
    sleep 1
  done
  if kill -0 "$PID" 2>/dev/null; then
    echo "Server did not stop within 15 s; sending SIGKILL."
    kill -9 "$PID"
  fi
  echo "EventWise stopped."
else
  echo "Process $PID is not running."
fi
rm -f "$PIDFILE"
