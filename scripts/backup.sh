#!/usr/bin/env bash
# Consistent database backup (safe while the app runs) plus a copy of the stored originals.
set -euo pipefail
cd "$(dirname "$0")/.."

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DEST="var/backups/$STAMP"
mkdir -p "$DEST"
.venv/bin/python -m eventwise.admin backup --out "$DEST/eventwise.sql"
if [ -d var/documents ]; then
  # originals are content-addressed and never modified, so hard links are a cheap, safe snapshot
  cp -Rl var/documents "$DEST/documents" 2>/dev/null || cp -R var/documents "$DEST/documents"
fi
echo "Backup in $DEST"
echo "Restore: stop the app, load $DEST/eventwise.sql into Postgres (and copy documents/ to var/documents), start the app."
