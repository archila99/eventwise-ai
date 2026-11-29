#!/usr/bin/env bash
# Start EventWise in the background (http://127.0.0.1:8000). Works offline.
set -euo pipefail
cd "$(dirname "$0")/.."

PORT="${EVENTWISE_PORT:-8000}"
PIDFILE=var/eventwise.pid
mkdir -p var/logs

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "EventWise is already running (pid $(cat "$PIDFILE")) at http://127.0.0.1:$PORT"
  exit 0
fi

if ! curl -fsS --max-time 3 http://127.0.0.1:11434/api/version >/dev/null; then
  echo "Ollama is not running; starting it…"
  brew services start ollama >/dev/null 2>&1 || (nohup ollama serve >/dev/null 2>&1 &)
  for _ in $(seq 1 20); do
    curl -fsS --max-time 2 http://127.0.0.1:11434/api/version >/dev/null && break
    sleep 1
  done
fi

export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
# new session: the server keeps running after this terminal closes
.venv/bin/python - "$PIDFILE" <<'EOF'
import subprocess, sys
log = open("var/logs/server.out", "ab")
proc = subprocess.Popen([".venv/bin/python", "-m", "eventwise.api"], stdin=subprocess.DEVNULL, stdout=log,
                        stderr=log, start_new_session=True)
open(sys.argv[1], "w").write(str(proc.pid))
EOF

for _ in $(seq 1 60); do
  if curl -fsS --max-time 2 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
    echo "EventWise is running at http://127.0.0.1:$PORT (pid $(cat "$PIDFILE"))"
    exit 0
  fi
  if ! kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
    echo "EventWise failed to start. Last log lines:"
    tail -n 30 var/logs/server.out
    rm -f "$PIDFILE"
    exit 1
  fi
  sleep 1
done
echo "EventWise did not answer within 60 s; see var/logs/server.out"
exit 1
