#!/usr/bin/env bash
# One-time setup (needs internet once): Python environment, embedding model
# and database. Answers use OpenAI; this script does not install or start Ollama.
set -euo pipefail
cd "$(dirname "$0")/.."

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

echo "==> OpenAI"
echo "Answers use the OpenAI API. Put OPENAI_API_KEY in .env (see .env.example)."
echo "Nothing is pulled from Ollama."

echo "==> Database"
.venv/bin/python -m eventwise.admin migrate

if [ ! -f .env ]; then
  echo "(Optional) copy .env.example to .env to change settings."
fi
echo
echo "Setup complete. Start the app with: scripts/start.sh"
