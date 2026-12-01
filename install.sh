#!/usr/bin/env bash
# The Forge - Linux installer.
#
# Run it (no root needed):
#
#     curl -fsSL https://raw.githubusercontent.com/bodrah/the-forge/main/install.sh | bash
#
# Or, from a downloaded copy of this repository:
#
#     bash install.sh
#
# What it does, in order:
#   1. Gets The Forge (git clone, or the tarball when git is not installed).
#   2. Runs server/scripts/install-forge-linux.sh: Python environment, ComfyUI
#      (finds yours or installs it), config.yaml and download keys.
#   3. Offers the desktop app, from the latest GitHub release.
#   4. Adds menu entries.
#
# Settings (optional environment variables):
#   FORGE_DIR      where to put The Forge     (default: ~/the-forge)
#   FORGE_REPO     GitHub owner/name          (default: bodrah/the-forge)
#   FORGE_BRANCH   branch to install          (default: main)
#
# Nothing is deleted. An existing config.yaml is backed up before it changes.
set -euo pipefail

REPO="${FORGE_REPO:-bodrah/the-forge}"
BRANCH="${FORGE_BRANCH:-main}"

if [ -t 1 ]; then
    P=$'\e[35m'; G=$'\e[32m'; Y=$'\e[33m'; D=$'\e[2m'; B=$'\e[1m'; N=$'\e[0m'
else
    P=""; G=""; Y=""; D=""; B=""; N=""
fi
step() { printf '\n%s==>%s %s%s%s\n' "$P" "$N" "$B" "$1" "$N"; }
ok()   { printf '  %sOK%s  %s\n' "$G" "$N" "$1"; }
warn() { printf '  %s!%s   %s\n' "$Y" "$N" "$1"; }
info() { printf '      %s%s%s\n' "$D" "$1" "$N"; }
die()  { printf '\nerror: %s\n' "$1" >&2; exit 1; }

# Questions read the keyboard, not stdin: stdin is this script when piped.
ask_yes_no() {
    local q="$1" d="${2:-y}" reply hint
    [ "$d" = "y" ] && hint="Y/n" || hint="y/N"
    read -r -p "  $q [$hint]: " reply </dev/tty || true
    reply="${reply:-$d}"
    case "${reply,,}" in y|yes) return 0 ;; *) return 1 ;; esac
}

fetch() {   # fetch URL FILE
    if command -v curl >/dev/null 2>&1; then curl -fL --progress-bar -o "$2" "$1"
    elif command -v wget >/dev/null 2>&1; then wget -q --show-progress -O "$2" "$1"
    else die "curl or wget is needed."; fi
}

# ── 1. get the code ──────────────────────────────────────────────────────
get_code() {
    local here=""
    if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
        here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    fi
    if [ -n "$here" ] && [ -f "$here/server/requirements.txt" ]; then
        ok "using this copy: $here" >&2
        ROOT="$here"
        return
    fi

    ROOT="${FORGE_DIR:-$HOME/the-forge}"
    step "Getting The Forge into $ROOT"
    if [ -f "$ROOT/server/requirements.txt" ]; then
        if [ -d "$ROOT/.git" ] && command -v git >/dev/null 2>&1; then
            git -C "$ROOT" pull --ff-only
            ok "updated the copy that was already there"
        else
            ok "a copy is already there; using it as it is"
        fi
        return
    fi
    if [ -d "$ROOT" ] && [ -n "$(ls -A "$ROOT" 2>/dev/null)" ]; then
        die "$ROOT exists and is not empty. Set FORGE_DIR to another folder, or empty it."
    fi
    if command -v git >/dev/null 2>&1; then
        git clone --depth 1 --branch "$BRANCH" "https://github.com/$REPO.git" "$ROOT"
        ok "downloaded with git"
    else
        info "git is not installed, so the tarball is used (updates will need a new download)"
        local tmp; tmp="$(mktemp -d)"
        fetch "https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz" "$tmp/forge.tar.gz"
        mkdir -p "$ROOT"
        tar -xzf "$tmp/forge.tar.gz" -C "$ROOT" --strip-components=1
        rm -rf "$tmp"
        ok "downloaded the tarball"
    fi
}

# ── 3. desktop app ───────────────────────────────────────────────────────
install_desktop() {
    step "Desktop app (The Forge Desk)"
    ask_yes_no "Install the desktop app too?" y || { info "skipped"; return; }
    local dir="$ROOT/desktop-app" bin
    bin="$dir/ForgeDesk.x86_64"
    mkdir -p "$dir"
    if fetch "https://github.com/$REPO/releases/latest/download/ForgeDesk-linux.x86_64" "$bin.part"; then
        mv -f "$bin.part" "$bin"
        chmod +x "$bin"
        ok "downloaded to $bin"
        local apps="$HOME/.local/share/applications"
        mkdir -p "$apps"
        cat > "$apps/the-forge-desk.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=The Forge Desk
Comment=Desktop app for The Forge
Exec="$bin"
Icon=$ROOT/server/prompt_factory/web/static/img/pwa/icon-192.png
Terminal=false
Categories=Graphics;
EOF
        ok "menu entry added: The Forge Desk"
    else
        rm -f "$bin.part"
        warn "no desktop app in the latest release yet"
        info "Build it yourself with Godot 4.4 or newer: see desktop/README.md"
    fi
}

add_server_menu() {
    local start="$ROOT/server/start-forge.sh" apps="$HOME/.local/share/applications"
    [ -x "$start" ] || return 0
    mkdir -p "$apps"
    cat > "$apps/the-forge-server.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=The Forge (server)
Comment=Start The Forge server, then open http://127.0.0.1:7860
Exec="$start"
Icon=$ROOT/server/prompt_factory/web/static/img/pwa/icon-192.png
Terminal=true
Categories=Graphics;
EOF
    ok "menu entry added: The Forge (server)"
}

# ── main ─────────────────────────────────────────────────────────────────
printf '\n  %sThe Forge installer%s\n' "$P" "$N"
printf '  %sImage and video making on your own PC, driven by ComfyUI.%s\n' "$D" "$N"

ROOT=""
get_code

step "Setting up the server"
bash "$ROOT/server/scripts/install-forge-linux.sh"
add_server_menu

[ -n "${FORGE_NO_DESKTOP:-}" ] || install_desktop

step "Done"
printf '\n  1. Start the server:  %s%s%s\n' "$B" "$ROOT/server/start-forge.sh" "$N"
printf '  2. Open:              %shttp://127.0.0.1:7860%s\n' "$B" "$N"
printf '  3. The first visit asks you to make the owner login.\n\n'
printf '  Android app: get TheForge-android.apk from\n'
info "https://github.com/$REPO/releases/latest"
info "(or build it yourself: android/README.md)"
printf '\n'
