#!/usr/bin/env bash
# Prompt Factory — daily Web UI launcher (Linux / macOS)
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"

if [[ ! -f config.yaml ]]; then
  if [[ -f config.portable.example.yaml ]]; then
    echo "config.yaml missing — copying portable template (run ./build.sh first for full setup)"
    cp config.portable.example.yaml config.yaml
  elif [[ -f config.example.yaml ]]; then
    cp config.example.yaml config.yaml
  else
    echo "ERROR: no config.yaml — run ./build.sh first"
    exit 1
  fi
fi

pick_python() {
  local c
  for c in "$ROOT/.venv/bin/python" python3.13 python3.12 python3.11 python3; do
    if [[ -x "$c" ]] || command -v "$c" >/dev/null 2>&1; then
      if "$c" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
        echo "$c"
        return 0
      fi
    fi
  done
  return 1
}

if ! PY="$(pick_python)"; then
  echo "ERROR: Python 3.11+ required. Run ./build.sh first."
  exit 1
fi

echo "Using $PY"
echo "Starting Prompt Factory Web UI (default http://127.0.0.1:7860)"
echo "Start ComfyUI separately on http://127.0.0.1:8188 for live generation."
echo ""
exec "$PY" -m prompt_factory serve --host 127.0.0.1
