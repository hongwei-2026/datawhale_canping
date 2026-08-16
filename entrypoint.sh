#!/bin/bash
set -euo pipefail

# Works for Docker (/app) and Sealos DevBox (project root).
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

STORAGE_DIR="${STORAGE_DIR:-$ROOT/storage}"
SEED_DIR="${SEED_DIR:-$ROOT/storage-seed}"

mkdir -p "$STORAGE_DIR/course_packages" "$STORAGE_DIR/reports" "$STORAGE_DIR/templates"

if [ -d "$SEED_DIR" ]; then
  if [ ! -f "$STORAGE_DIR/lab_graph.db" ] && [ -f "$SEED_DIR/lab_graph.db" ]; then
    echo "[entrypoint] seeding lab_graph.db into $STORAGE_DIR"
    cp -a "$SEED_DIR/lab_graph.db" "$STORAGE_DIR/lab_graph.db"
  fi
  find "$SEED_DIR" -type f ! -name 'lab_graph.db' | while read -r f; do
    rel="${f#$SEED_DIR/}"
    dest="$STORAGE_DIR/$rel"
    if [ ! -e "$dest" ]; then
      mkdir -p "$(dirname "$dest")"
      cp -a "$f" "$dest"
    fi
  done
fi

export PYTHONPATH="${PYTHONPATH:-$ROOT/src}"
PORT="${PORT:-8767}"
HOST="${HOST:-0.0.0.0}"

if ! python -c "import fpdf" >/dev/null 2>&1; then
  echo "[entrypoint] installing package (editable)"
  pip install -e "$ROOT" -i https://mirrors.aliyun.com/pypi/simple/ >/dev/null
fi

echo "[entrypoint] serve-app host=${HOST} port=${PORT} root=${ROOT}"
exec python -m accreditation_agent serve-app --host "$HOST" --port "$PORT" --no-browser
