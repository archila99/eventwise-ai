#!/usr/bin/env bash
# Print the status of the app, the database and the local model.
set -uo pipefail
PORT="${EVENTWISE_PORT:-8000}"

if ! out="$(curl -fsS --max-time 10 "http://127.0.0.1:$PORT/api/health")"; then
  echo "EventWise is not responding on http://127.0.0.1:$PORT"
  curl -fsS --max-time 3 http://127.0.0.1:11434/api/version >/dev/null \
    && echo "Ollama: running" || echo "Ollama: not running"
  exit 1
fi
printf '%s' "$out" | "$(dirname "$0")/../.venv/bin/python" -c '
import json, sys
h = json.load(sys.stdin)
d, l, e = h["database"], h["llm"], h["embedder"]
print("status:     ", h["status"])
print("database:   ", "ok" if d.get("ok") else d.get("error"), "| schema", d.get("schema_version"),
      "|", d.get("documents"), "documents,", d.get("chunks"), "chunks,", d.get("embeddings"), "embeddings")
print("ollama:     ", ("running " + str(l.get("version"))) if l.get("reachable") else "NOT reachable",
      "| model", l.get("model"), "(installed)" if l.get("model_available") else "(NOT installed)")
print("embeddings: ", e.get("name"), "| error: " + e["error"] if e.get("error") else "")
print("processing: ", h["processing"])
sys.exit(0 if h["status"] == "ok" else 2)
'
