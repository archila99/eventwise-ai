#!/usr/bin/env bash
# Print the status of the app, the database and the OpenAI configuration.
set -uo pipefail
PORT="${EVENTWISE_PORT:-8000}"

if ! out="$(curl -fsS --max-time 10 "http://127.0.0.1:$PORT/api/health")"; then
  echo "EventWise is not responding on http://127.0.0.1:$PORT"
  echo "The database is separate: docker compose ps"
  exit 1
fi
printf '%s' "$out" | "$(dirname "$0")/../.venv/bin/python" -c '
import json, sys
h = json.load(sys.stdin)
d, l, e = h["database"], h["llm"], h["embedder"]
print("status:     ", h["status"])
print("database:   ", "ok" if d.get("ok") else d.get("error"), "| schema", d.get("schema_version"),
      "|", d.get("documents"), "documents,", d.get("chunks"), "chunks,", d.get("embeddings"), "embeddings")
print("openai:     ", "key set" if l.get("key_set") else "NO API KEY",
      "| query", l.get("query_model"), "| answer", l.get("model"),
      "|", "configured" if l.get("reachable") else l.get("error"))
print("embeddings: ", e.get("name"), "| error: " + e["error"] if e.get("error") else "")
print("processing: ", h["processing"])
sys.exit(0 if h["status"] == "ok" else 2)
'
