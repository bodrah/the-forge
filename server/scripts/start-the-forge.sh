#!/usr/bin/env bash
# Start The Forge with one click: ComfyUI, then the server, then the browser.
# The installer points the "The Forge" menu entry here. Anything already
# running is left alone, so clicking twice is harmless. Logs: server/data/*.log
# --no-browser: start everything but open no browser (the desktop app uses this).
SERVER="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LAUNCH="$SERVER/data/launch.json"
PY="$SERVER/.venv/bin/python"

get() { [ -f "$LAUNCH" ] && "$PY" -c 'import json,sys; print(json.load(open(sys.argv[1])).get(sys.argv[2]) or "")' "$LAUNCH" "$1"; }
up()  { curl -fs --max-time 2 -o /dev/null "$1"; }

COMFY_URL="$(get comfy_url)"; COMFY_URL="${COMFY_URL:-http://127.0.0.1:8188}"
COMFY_START="$(get comfy_start)"
FORGE_URL="$(get forge_url)"; FORGE_URL="${FORGE_URL:-http://127.0.0.1:7860}"
mkdir -p "$SERVER/data"

# 1. ComfyUI (only one the installer made has a start script)
if [ -n "$COMFY_START" ] && [ -x "$COMFY_START" ] && ! up "$COMFY_URL/system_stats"; then
    nohup "$COMFY_START" >> "$SERVER/data/comfyui.log" 2>&1 &
fi

# 2. The Forge server
if ! up "$FORGE_URL"; then
    nohup "$SERVER/start-forge.sh" >> "$SERVER/data/forge.log" 2>&1 &
fi

# 3. The browser, once the server answers (first start can take a minute)
for _ in $(seq 1 120); do
    up "$FORGE_URL" && break
    sleep 2
done
[ "${1:-}" = "--no-browser" ] || xdg-open "$FORGE_URL" >/dev/null 2>&1 &
