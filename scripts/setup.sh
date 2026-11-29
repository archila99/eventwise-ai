#!/usr/bin/env bash
# One-time setup (needs internet once): Python environment, embedding model,
# Ollama model and database. Everything afterwards runs offline.
set -euo pipefail
cd "$(dirname "$0")/.."

MODEL="${EVENTWISE_LLM_MODEL:-qwen3.5:9b-q4_K_M}"
PY="${PYTHON:-python3}"

echo "==> Python environment (.venv)"
if [ ! -x .venv/bin/python ]; then
  "$PY" -m venv .venv
fi
.venv/bin/python -m pip install --upgrade pip >/dev/null
.venv/bin/python -m pip install -r requirements.txt

echo "==> Local embedding model (all-MiniLM-L6-v2, cached in .cache/models)"
.venv/bin/python - <<'EOF'
from eventwise.indexing.embeddings import SentenceTransformerEmbedder
from eventwise.settings import Settings
s = Settings.from_env()
e = SentenceTransformerEmbedder(s.embedding_model, str(s.model_cache_dir), allow_download=True)
print("embedding dimension:", e.encode(["setup check"]).shape[1])
EOF

echo "==> Ollama"
if ! command -v ollama >/dev/null 2>&1; then
  echo "Ollama is not installed. Install it natively (Metal acceleration):"
  echo "    brew install ollama && brew services start ollama"
  exit 1
fi
if ! curl -fsS --max-time 3 http://127.0.0.1:11434/api/version >/dev/null; then
  echo "Starting Ollama (brew services)…"
  brew services start ollama >/dev/null 2>&1 || (nohup ollama serve >/dev/null 2>&1 &)
  for _ in $(seq 1 20); do
    curl -fsS --max-time 2 http://127.0.0.1:11434/api/version >/dev/null && break
    sleep 1
  done
fi
if ollama list | awk 'NR>1 {print $1}' | grep -qx "$MODEL"; then
  echo "Model $MODEL is already installed."
else
  ollama pull "$MODEL"
fi

echo "==> Database"
.venv/bin/python -m eventwise.admin migrate

if [ ! -f .env ]; then
  echo "(Optional) copy .env.example to .env to change settings."
fi
echo
echo "Setup complete. Start the app with: scripts/start.sh"
