#!/usr/bin/env bash
# The Forge - Linux installer. One command, for everyone.
#
# Run it (no root needed; it asks for your password only if system parts are missing):
#
#     curl -fsSL https://raw.githubusercontent.com/bodrah/the-forge/main/install.sh | bash
#
# Or, from a downloaded copy of this repository:
#
#     bash install.sh
#
# What it does, in order:
#   1. Checks git, Python 3.10+ (with venv) and curl; offers to install missing ones.
#   2. Gets The Forge into ~/the-forge.
#   3. Finds the graphics card and its VRAM, then installs ComfyUI with a
#      template that fits it (NVIDIA CUDA with low-VRAM settings, AMD ROCm, CPU).
#      A ComfyUI you already have is used instead.
#   4. Adds a "The Forge" menu entry: it starts everything and opens the browser.
#
# Settings (optional environment variables):
#   FORGE_DIR        where to put The Forge     (default: ~/the-forge)
#   FORGE_ADVANCED   set to 1 for every question (keys, folders, templates)
#   FORGE_DESKTOP    set to 1 to also install the desktop app
#   FORGE_REPO       GitHub owner/name          (default: bodrah/the-forge)
#   FORGE_BRANCH     branch to install          (default: main)
set -euo pipefail

REPO="${FORGE_REPO:-bodrah/the-forge}"
BRANCH="${FORGE_BRANCH:-main}"
ADVANCED="${FORGE_ADVANCED:-0}"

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

# ── 1. system parts ──────────────────────────────────────────────────────
check_system() {
    local need=() py_ok=0
    command -v git >/dev/null 2>&1 || need+=(git)
    command -v curl >/dev/null 2>&1 || need+=(curl)
    for c in python3.12 python3.11 python3.10 python3; do
        if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys, venv, ensurepip; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
            py_ok=1; break
        fi
    done
    [ "$py_ok" = "1" ] || need+=(python)
    [ ${#need[@]} -eq 0 ] && return 0

    local cmd=""
    if command -v apt-get >/dev/null 2>&1; then
        cmd="sudo apt-get install -y git curl python3 python3-venv python3-pip"
    elif command -v dnf >/dev/null 2>&1; then
        cmd="sudo dnf install -y git curl python3 python3-pip"
    elif command -v pacman >/dev/null 2>&1; then
        cmd="sudo pacman -S --needed --noconfirm git curl python python-pip"
    elif command -v zypper >/dev/null 2>&1; then
        cmd="sudo zypper install -y git curl python3 python3-pip"
    fi
    step "Some system parts are missing: ${need[*]}"
    if [ -n "$cmd" ]; then
        info "$cmd"
        if ask_yes_no "Install them now? (asks for your password)" y; then
            $cmd </dev/tty || die "Installing them failed. Run the line above yourself, then this installer again."
            return 0
        fi
        die "Run the line above, then this installer again."
    fi
    die "Install git, curl and Python 3.10+ (with venv), then run this installer again."
}

# ── 2. get the code ──────────────────────────────────────────────────────
get_code() {
    local here=""
    if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
        here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    fi
    if [ -n "$here" ] && [ -f "$here/server/requirements.txt" ]; then
        ok "using this copy: $here"
        ROOT="$here"
        return
    fi
    ROOT="${FORGE_DIR:-$HOME/the-forge}"
    step "Getting The Forge into $ROOT"
    if [ -f "$ROOT/server/requirements.txt" ]; then
        if [ -d "$ROOT/.git" ]; then
            if ! git -C "$ROOT" pull --ff-only; then
                # Files of The Forge edited by hand block the update. Keep a copy
                # in server/data/local-changes-<time>/, reset them, try again.
                local keep f
                keep="$ROOT/server/data/local-changes-$(date +%Y%m%d-%H%M%S)"
                while IFS= read -r f; do
                    [ -n "$f" ] && [ -f "$ROOT/$f" ] && mkdir -p "$keep/$(dirname "$f")" && cp -p "$ROOT/$f" "$keep/$f"
                done < <(git -C "$ROOT" diff --name-only)
                git -C "$ROOT" checkout -- .
                info "your own changes were saved in $keep"
                git -C "$ROOT" pull --ff-only || die "Could not update the copy in $ROOT (see the git lines above)."
            fi
            ok "updated the copy that was already there"
        else
            ok "a copy is already there; using it as it is"
        fi
        return
    fi
    if [ -d "$ROOT" ] && [ -n "$(ls -A "$ROOT" 2>/dev/null)" ]; then
        die "$ROOT exists and is not empty. Set FORGE_DIR to another folder, or empty it."
    fi
    git clone --depth 1 --branch "$BRANCH" "https://github.com/$REPO.git" "$ROOT"
    ok "downloaded"
}

# ── desktop app (optional) ───────────────────────────────────────────────
install_desktop() {
    step "Desktop app (The Forge Desk)"
    local dir="$ROOT/desktop-app" bin
    bin="$dir/ForgeDesk.x86_64"
    mkdir -p "$dir"
    if fetch "https://github.com/$REPO/releases/latest/download/ForgeDesk-linux.x86_64" "$bin.part"; then
        mv -f "$bin.part" "$bin"
        chmod +x "$bin"
        write_entry "the-forge-desk.desktop" "The Forge Desk" "Desktop app for The Forge" "\"$bin\"" false
        ok "installed: menu > The Forge Desk"
    else
        rm -f "$bin.part"
        warn "no desktop app in the latest release yet (desktop/README.md shows how to build it)"
    fi
}

write_entry() {   # write_entry FILE NAME COMMENT EXEC TERMINAL
    local apps="$HOME/.local/share/applications"
    mkdir -p "$apps"
    cat > "$apps/$1" <<EOF
[Desktop Entry]
Type=Application
Name=$2
Comment=$3
Exec=$4
Icon=$ROOT/server/prompt_factory/web/static/img/pwa/icon-192.png
Terminal=$5
Categories=Graphics;
EOF
}

# ── main ─────────────────────────────────────────────────────────────────
printf '\n  %sThe Forge installer%s\n' "$P" "$N"
printf '  %sMake pictures on your own PC. Everything stays on this computer.%s\n\n' "$D" "$N"
printf '  This downloads about 10 GB of programs\n'
printf '  and can take 30 minutes or more.\n\n'
read -r -p "  Press Enter to start (or Ctrl+C to stop) " _ </dev/tty || true

check_system
ROOT=""
get_code

step "Setting up"
if [ "$ADVANCED" = "1" ]; then
    bash "$ROOT/server/scripts/install-forge-linux.sh" </dev/tty
else
    bash "$ROOT/server/scripts/install-forge-linux.sh" --quick </dev/tty
fi

chmod +x "$ROOT/server/scripts/start-the-forge.sh"
write_entry "the-forge.desktop" "The Forge" "Start The Forge and open it in the browser" "\"$ROOT/server/scripts/start-the-forge.sh\"" false
if [ -d "$HOME/Desktop" ]; then
    cp "$HOME/.local/share/applications/the-forge.desktop" "$HOME/Desktop/the-forge.desktop"
    chmod +x "$HOME/Desktop/the-forge.desktop"
    command -v gio >/dev/null 2>&1 && gio set "$HOME/Desktop/the-forge.desktop" metadata::trusted true 2>/dev/null || true
fi
ok "a 'The Forge' entry is in the app menu (and on the desktop)"

# Start by itself at every login (no browser), so it is always there.
# To stop that: delete ~/.config/autostart/the-forge.desktop
mkdir -p "$HOME/.config/autostart"
cat > "$HOME/.config/autostart/the-forge.desktop" <<AUTOSTART
[Desktop Entry]
Type=Application
Name=The Forge
Comment=Start The Forge (ComfyUI + server) at login
Exec="$ROOT/server/scripts/start-the-forge.sh" --no-browser
Icon=$ROOT/server/prompt_factory/web/static/img/pwa/icon-192.png
Terminal=false
X-GNOME-Autostart-enabled=true
AUTOSTART
ok "The Forge starts by itself when you log in"

if [ "${FORGE_DESKTOP:-0}" = "1" ] || { [ "$ADVANCED" = "1" ] && ask_yes_no "Install the desktop app too?" n; }; then
    install_desktop
fi

# Start it now: ComfyUI, the server, then the browser.
nohup "$ROOT/server/scripts/start-the-forge.sh" >/dev/null 2>&1 &

step "All done"
printf '\n  The Forge is starting now. Your browser opens it in a minute or two.\n'
printf '  From now on it starts by itself when you log in. %sThe Forge%s in the app menu opens it.\n' "$B" "$N"
printf '  The first visit asks you to make your own login (name + password).\n\n'
printf '  Picture models are not included. Put your model files (.safetensors) in:\n'
[ -d "$ROOT/ComfyUI/models/checkpoints" ] && printf '      %s%s%s\n' "$B" "$ROOT/ComfyUI/models/checkpoints" "$N"
printf '  or download them in The Forge: The Vault > The Grimoire > The Summoning Circle.\n\n'
printf '  To make a picture: open %sQuick Conjure%s, type what you want, press Conjure.\n\n' "$B" "$N"
info "Or start it in a terminal: $ROOT/server/scripts/start-the-forge.sh"
printf '  Next steps (download keys, models, first picture):
      %shttps://github.com/%s#after-installing-first-steps%s

' "$B" "$REPO" "$N"
info "Android app: https://github.com/$REPO/releases/latest"
printf '\n'
