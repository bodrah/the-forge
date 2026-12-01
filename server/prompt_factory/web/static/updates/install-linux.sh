#!/usr/bin/env bash
# Keep the Forge agent running on a Linux box, across reboots.
#
# A USER service, not a system one: the agent needs nothing root can give it,
# and a user unit keeps the token in the user's own home. Lingering is what
# makes a user service start at boot with nobody logged in - without it the
# box only rejoins the Forge after someone signs in, which on a headless
# render box means never.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="${PYTHON:-python3}"
UNIT="$HOME/.config/systemd/user/forge-agent.service"

if [[ ! -f "$HERE/forge-agent.json" ]]; then
  echo "Not paired yet. Run this first:"
  echo "  $PY $HERE/forge_agent.py pair --server https://YOUR-FORGE --code CODE --name $(hostname)"
  exit 1
fi

if ! "$PY" -c "import requests, websocket" 2>/dev/null; then
  echo "Installing the two dependencies..."
  "$PY" -m pip install --user requests websocket-client
fi

mkdir -p "$(dirname "$UNIT")"
cat > "$UNIT" <<UNITFILE
[Unit]
Description=The Forge render box agent
# The agent retries on its own, so it does not have to wait for the network -
# but starting after it is up avoids a pointless first failure in the log.
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$HERE
ExecStart=$PY $HERE/forge_agent.py run
Restart=always
RestartSec=10
# The agent holds a token; nothing it does needs any other privilege.
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=default.target
UNITFILE

systemctl --user daemon-reload
systemctl --user enable --now forge-agent.service

# Without lingering, the service dies at logout and never starts at boot.
if command -v loginctl >/dev/null 2>&1; then
  loginctl enable-linger "$USER" 2>/dev/null || \
    echo "note: could not enable lingering - run: sudo loginctl enable-linger $USER"
fi

echo
echo "Installed. Useful commands:"
echo "  systemctl --user status forge-agent"
echo "  journalctl --user -u forge-agent -f"
