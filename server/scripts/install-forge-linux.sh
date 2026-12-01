#!/usr/bin/env bash
#
# The Forge — Linux installer.
#
# Run it from inside the Forge folder:
#     bash scripts/install-forge-linux.sh
#
# What it does, in order:
#   1. Checks Python and the bits needed to build a virtual environment.
#   2. Hunts for ComfyUI — first anything already running, then on disk.
#   3. If it cannot find one, offers to install it or to be told where it is.
#   4. Writes config.yaml with model folders taken from whichever ComfyUI won.
#   5. Asks for the CivitAI and Hugging Face keys, with the links to get them.
#
# Nothing is overwritten without asking. An existing config.yaml is backed up.

set -euo pipefail

FORGE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="$FORGE_DIR/.venv"
CONFIG="$FORGE_DIR/config.yaml"

# Ports a ComfyUI is commonly found on. 8188 is the stock one; the rest are what
# SwarmUI hands its backends.
PROBE_PORTS=(8188 8189 8190 7821 7822 7823 7824 8288 8888)

COMFY_DIR=""       # where ComfyUI lives on disk
COMFY_URL=""       # where it answers, if it is running
COMFY_MODELS=""    # its models folder
EXTRA_ROOTS=()     # declared up front so `set -u` is happy when it stays empty

# ── looks ────────────────────────────────────────────────────────────────
if [ -t 1 ]; then
    B=$'\e[1m'; DIM=$'\e[2m'; GREEN=$'\e[32m'; YELLOW=$'\e[33m'
    RED=$'\e[31m'; PURPLE=$'\e[35m'; N=$'\e[0m'
else
    B=""; DIM=""; GREEN=""; YELLOW=""; RED=""; PURPLE=""; N=""
fi

say()  { printf '%s\n' "$*"; }
step() { printf '\n%s==>%s %s%s%s\n' "$PURPLE" "$N" "$B" "$*" "$N"; }
ok()   { printf '  %s✓%s %s\n' "$GREEN" "$N" "$*"; }
warn() { printf '  %s!%s %s\n' "$YELLOW" "$N" "$*"; }
die()  { printf '\n%serror:%s %s\n' "$RED" "$N" "$*" >&2; exit 1; }

ask() {
    # ask <prompt> <default>  -> echoes the answer
    local prompt="$1" default="${2:-}" reply
    if [ -n "$default" ]; then
        read -r -p "  $prompt [$default]: " reply </dev/tty || true
        printf '%s' "${reply:-$default}"
    else
        read -r -p "  $prompt: " reply </dev/tty || true
        printf '%s' "$reply"
    fi
}

yesno() {
    # yesno <question> <default y|n>
    local q="$1" d="${2:-y}" reply hint
    [ "$d" = "y" ] && hint="Y/n" || hint="y/N"
    read -r -p "  $q [$hint]: " reply </dev/tty || true
    reply="${reply:-$d}"
    case "${reply,,}" in y|yes) return 0 ;; *) return 1 ;; esac
}

banner() {
    printf '%s\n' "$PURPLE"
    cat <<'ART'
   _____ _          ___
  |_   _| |_  ___  | __|__ _ _ __ _ ___
    | | | ' \/ -_) | _/ _ \ '_/ _` / -_)
    |_| |_||_\___| |_|\___/_| \__, \___|
                              |___/

              T H E   F O R G E
ART
    printf '%s\n' "$N"
}

# ── 1. python ────────────────────────────────────────────────────────────
check_python() {
    step "Checking Python"

    local py=""
    for cand in python3.12 python3.11 python3.10 python3; do
        if command -v "$cand" >/dev/null 2>&1; then py="$cand"; break; fi
    done
    [ -n "$py" ] || die "No Python 3 found. Install python3 (3.10 or newer) and run this again."

    local ver
    ver="$("$py" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    local major="${ver%%.*}" minor="${ver##*.}"
    if [ "$major" -lt 3 ] || { [ "$major" -eq 3 ] && [ "$minor" -lt 10 ]; }; then
        die "Python $ver is too old. 3.10 or newer is needed."
    fi
    ok "$py is Python $ver"

    # Debian and Ubuntu split venv out into its own package, and the error you
    # get without it is unhelpful, so check for it up front.
    if ! "$py" -c 'import venv, ensurepip' >/dev/null 2>&1; then
        warn "Python cannot build virtual environments."
        say  "  Install the missing piece, then run this again:"
        say  "      ${DIM}sudo apt install python3-venv python3-pip${N}   (Debian / Ubuntu)"
        say  "      ${DIM}sudo pacman -S python-pip${N}                   (Arch)"
        say  "      ${DIM}sudo dnf install python3-pip${N}                (Fedora)"
        die  "Missing python venv support."
    fi
    ok "virtual environment support present"
    PYTHON="$py"
}

# ── 2. find a running ComfyUI ────────────────────────────────────────────
probe_url() {
    # Does something ComfyUI-shaped answer here?
    local url="$1"
    curl -fsS --max-time 3 "$url/system_stats" 2>/dev/null | grep -q '"system"' 2>/dev/null
}

find_running_comfy() {
    step "Looking for a ComfyUI that is already running"

    command -v curl >/dev/null 2>&1 || { warn "curl is not installed; skipping the network check."; return 1; }

    for port in "${PROBE_PORTS[@]}"; do
        local url="http://127.0.0.1:$port"
        if probe_url "$url"; then
            COMFY_URL="$url"
            ok "found one answering on port $port"

            # The surest way to learn where it lives is to ask the kernel which
            # folder the process is sitting in — no guessing at paths.
            local pid
            pid="$(ss -lptnH "sport = :$port" 2>/dev/null \
                   | grep -o 'pid=[0-9]*' | head -1 | cut -d= -f2)" || true
            if [ -n "${pid:-}" ] && [ -r "/proc/$pid/cwd" ]; then
                local cwd
                cwd="$(readlink -f "/proc/$pid/cwd" 2>/dev/null)" || true
                if [ -n "${cwd:-}" ] && [ -d "$cwd/comfy" ]; then
                    COMFY_DIR="$cwd"
                    ok "it lives in $COMFY_DIR"
                fi
            fi
            return 0
        fi
    done

    warn "nothing answered on any of the usual ports"
    return 1
}

# ── 3. find ComfyUI on disk ──────────────────────────────────────────────
looks_like_comfy() {
    [ -f "$1/main.py" ] && [ -d "$1/comfy" ]
}

find_comfy_on_disk() {
    step "Looking for ComfyUI on disk"

    local candidates=(
        "$HOME/ComfyUI"
        "$HOME/comfyui"
        "$HOME/Downloads/ComfyUI"
        "$HOME/SwarmUI/dlbackend/ComfyUI"
        "$HOME/StabilityMatrix/Packages/ComfyUI"
        "/opt/ComfyUI"
        "/srv/ComfyUI"
        "$FORGE_DIR/ComfyUI"
    )
    for c in "${candidates[@]}"; do
        if looks_like_comfy "$c"; then
            COMFY_DIR="$(readlink -f "$c")"
            ok "found $COMFY_DIR"
            return 0
        fi
    done

    # Nothing obvious — sweep the home folder, but keep it shallow so this does
    # not turn into a minutes-long crawl of every drive.
    say "  ${DIM}checking a little wider…${N}"
    local hit
    hit="$(find "$HOME" -maxdepth 5 -type d -name comfy \
             -not -path '*/node_modules/*' 2>/dev/null | head -20 || true)"
    while IFS= read -r d; do
        [ -n "$d" ] || continue
        local parent
        parent="$(dirname "$d")"
        if looks_like_comfy "$parent"; then
            COMFY_DIR="$(readlink -f "$parent")"
            ok "found $COMFY_DIR"
            return 0
        fi
    done <<< "$hit"

    warn "no ComfyUI on disk either"
    return 1
}

# ── 4. install ComfyUI ───────────────────────────────────────────────────
install_comfy() {
    local target="$1"

    step "Installing ComfyUI into $target"
    command -v git >/dev/null 2>&1 || die "git is needed to install ComfyUI. Install git and run this again."

    if [ -e "$target" ] && [ -n "$(ls -A "$target" 2>/dev/null)" ]; then
        die "$target already exists and is not empty. Empty it, or pick another folder."
    fi

    git clone --depth 1 https://github.com/comfyanonymous/ComfyUI "$target"
    ok "source downloaded"

    say "  building its virtual environment (this takes a few minutes)…"
    "$PYTHON" -m venv "$target/venv"
    "$target/venv/bin/pip" install --quiet --upgrade pip

    # PyTorch is the big one and the wheel depends on the graphics card. Ask
    # rather than guess — the wrong build either fails or silently runs on CPU.
    say ""
    say "  Which graphics card will run this?"
    say "    1) NVIDIA        (CUDA)"
    say "    2) AMD           (ROCm)"
    say "    3) None / CPU    (slow, but it works)"
    local gpu
    gpu="$(ask "Choose 1-3" "1")"
    case "$gpu" in
        2) "$target/venv/bin/pip" install torch torchvision \
               --index-url https://download.pytorch.org/whl/rocm6.2 ;;
        3) "$target/venv/bin/pip" install torch torchvision \
               --index-url https://download.pytorch.org/whl/cpu ;;
        *) "$target/venv/bin/pip" install torch torchvision \
               --index-url https://download.pytorch.org/whl/cu124 ;;
    esac
    "$target/venv/bin/pip" install --quiet -r "$target/requirements.txt"

    COMFY_DIR="$(readlink -f "$target")"
    COMFY_URL="http://127.0.0.1:8188"
    ok "ComfyUI installed"
    say ""
    say "  Start it later with:"
    say "      ${DIM}cd $COMFY_DIR && ./venv/bin/python main.py${N}"
}

# ── 5. decide what to do about ComfyUI ───────────────────────────────────
sort_out_comfy() {
    if find_running_comfy; then
        [ -n "$COMFY_DIR" ] && return 0
        warn "it is running, but its folder could not be worked out"
    fi

    if [ -z "$COMFY_DIR" ] && find_comfy_on_disk; then
        return 0
    fi

    # Genuinely could not find one. The user decides.
    step "No ComfyUI found"
    say "  The Forge needs ComfyUI to make anything. Choose:"
    say ""
    say "    1) Install it now, in its own folder"
    say "    2) I already have it — let me type where"
    say "    3) Skip for now (the Forge installs, but cannot render yet)"
    say ""
    local choice
    choice="$(ask "Choose 1-3" "1")"

    case "$choice" in
        1)
            local target
            target="$(ask "Install it where" "$HOME/ComfyUI")"
            install_comfy "${target/#\~/$HOME}"
            ;;
        2)
            while :; do
                local p
                p="$(ask "Full path to your ComfyUI folder" "")"
                p="${p/#\~/$HOME}"
                if [ -z "$p" ]; then
                    warn "nothing typed"
                elif looks_like_comfy "$p"; then
                    COMFY_DIR="$(readlink -f "$p")"
                    ok "using $COMFY_DIR"
                    break
                else
                    warn "$p does not look like ComfyUI (no main.py and comfy/ inside)"
                fi
                yesno "Try again?" y || break
            done
            ;;
        *)
            warn "skipping ComfyUI — set paths.comfy_url in config.yaml later"
            ;;
    esac
}

# ── 6. work out the model folders ────────────────────────────────────────
resolve_model_paths() {
    step "Working out where the models live"

    if [ -n "$COMFY_DIR" ] && [ -d "$COMFY_DIR/models" ]; then
        COMFY_MODELS="$COMFY_DIR/models"
        ok "using ComfyUI's own models folder: $COMFY_MODELS"
    else
        COMFY_MODELS="$FORGE_DIR/models"
        if [ "${CHECK_ONLY:-0}" = "1" ]; then
            warn "no ComfyUI models folder; the Forge would make its own at $COMFY_MODELS"
        else
            mkdir -p "$COMFY_MODELS"/{checkpoints,loras,vae,embeddings,upscale_models,llm_gguf}
            ok "no ComfyUI models folder, so the Forge made its own: $COMFY_MODELS"
        fi
    fi

    [ -n "$COMFY_URL" ] || COMFY_URL="http://127.0.0.1:8188"

    # ComfyUI can be told about extra model folders in a side file. If one is
    # there, those folders hold models too and the Forge should scan them.
    local extra="$COMFY_DIR/extra_model_paths.yaml"
    if [ -n "$COMFY_DIR" ] && [ -f "$extra" ]; then
        while IFS= read -r line; do
            local p="${line#*: }"
            p="$(echo "$p" | tr -d '"'"'" | xargs 2>/dev/null || true)"
            if [ -n "$p" ] && [ -d "$p" ]; then
                EXTRA_ROOTS+=("$p")
            fi
        done < <(grep -E '^\s+base_path:' "$extra" 2>/dev/null || true)
        [ ${#EXTRA_ROOTS[@]} -gt 0 ] && ok "picked up ${#EXTRA_ROOTS[@]} extra model root(s)"
    fi
}

# ── 7. keys ──────────────────────────────────────────────────────────────
collect_keys() {
    step "Download keys (both optional — press Enter to skip)"

    say ""
    say "  ${B}CivitAI${N} — for downloading checkpoints and LoRAs."
    say "  Get a key here (sign in, then Add API key):"
    say "      ${DIM}https://civitai.com/user/account${N}"
    CIVITAI_KEY="$(ask "CivitAI API key" "")"
    [ -n "$CIVITAI_KEY" ] && ok "CivitAI key saved" || warn "no CivitAI key — add it later in The Vault"

    say ""
    say "  ${B}Hugging Face${N} — for gated models such as LTX video."
    say "  Make a token here (type: Read):"
    say "      ${DIM}https://huggingface.co/settings/tokens${N}"
    HF_TOKEN="$(ask "Hugging Face token" "")"
    [ -n "$HF_TOKEN" ] && ok "Hugging Face token saved" || warn "no Hugging Face token — add it later in The Vault"
}

# ── 8. install the Forge ─────────────────────────────────────────────────
install_forge() {
    step "Installing The Forge"

    [ -f "$FORGE_DIR/requirements.txt" ] \
        || die "requirements.txt is missing. Run this script from inside the Forge folder."

    if [ -d "$VENV" ]; then
        ok "virtual environment already there"
    else
        "$PYTHON" -m venv "$VENV"
        ok "virtual environment built"
    fi

    "$VENV/bin/pip" install --quiet --upgrade pip
    say "  installing dependencies (a few minutes)…"
    "$VENV/bin/pip" install --quiet -r "$FORGE_DIR/requirements.txt"
    ok "dependencies installed"

    mkdir -p "$FORGE_DIR/data" "$FORGE_DIR/outputs"
}

# ── 9. write the config ──────────────────────────────────────────────────
write_config() {
    step "Writing config.yaml"

    if [ -f "$CONFIG" ]; then
        local backup="$CONFIG.bak-$(date +%Y%m%d_%H%M%S)"
        cp "$CONFIG" "$backup"
        ok "existing config backed up to $(basename "$backup")"
    fi

    {
        echo "# Written by install-forge-linux.sh on $(date '+%Y-%m-%d %H:%M')"
        echo ""
        echo "paths:"
        echo "  comfy_models: $COMFY_MODELS"
        echo "  comfy_url: $COMFY_URL"
        echo "  model_roots:"
        echo "    - $COMFY_MODELS"
        for r in "${EXTRA_ROOTS[@]}"; do
            [ -n "$r" ] && echo "    - $r"
        done
        echo "  db: data/factory.db"
        echo "  tag_lists_dir: data/tag_lists"
        echo "  outputs: outputs"
        echo "  character_file: data/character.yaml"
        echo "  llm_dir: $COMFY_MODELS/llm_gguf"
        echo ""
        echo "# Local only by default. To reach it from a phone or tablet, put the"
        echo "# machine on a VPN such as Tailscale and set host to that address."
        echo "serve:"
        echo "  host: \"127.0.0.1\""
        echo "  port: 7860"
        echo ""
        echo "output:"
        echo "  format: webp"
        echo "  webp:"
        echo "    lossless: true"
        echo "    quality: 100"
        echo "    method: 6"
        echo "  keep_temp_png: false"
        echo ""
        echo "batch:"
        echo "  jobs_per_round: 10"
        echo "  images_per_job: 4"
        echo ""
        echo "ai_limits:"
        echo "  max_loras: 2"
        echo "  max_embeddings: 1"
        echo ""
        echo "character:"
        echo "  unlock_policy: after_round_complete"
        echo ""
        echo "downloads:"
        echo "  models_root: $COMFY_MODELS"
        echo "  max_concurrent: 2"
    } > "$CONFIG"
    ok "config.yaml written"

    # Keys go in their own file, never in config.yaml — that way the config can
    # be shared or pasted into a bug report without leaking anything.
    if [ -n "${CIVITAI_KEY:-}" ] || [ -n "${HF_TOKEN:-}" ]; then
        local keyfile="$FORGE_DIR/data/download_keys.json"
        {
            echo "{"
            echo "  \"civitai_api_key\": \"${CIVITAI_KEY:-}\","
            echo "  \"hf_token\": \"${HF_TOKEN:-}\""
            echo "}"
        } > "$keyfile"
        chmod 600 "$keyfile"
        ok "keys written to data/download_keys.json (readable only by you)"
    fi
}

# ── 10. a way to start it ────────────────────────────────────────────────
write_launcher() {
    local launcher="$FORGE_DIR/start-forge.sh"
    cat > "$launcher" <<EOF
#!/usr/bin/env bash
# Start The Forge. Written by the installer.
cd "\$(dirname "\${BASH_SOURCE[0]}")"
exec .venv/bin/python -m prompt_factory serve "\$@"
EOF
    chmod +x "$launcher"
    ok "start-forge.sh created"
}

# ── main ─────────────────────────────────────────────────────────────────
# --check looks around and reports what it found, then stops. It writes
# nothing, installs nothing, and asks nothing — safe to run on a machine you do
# not want touched.
check_only() {
    CHECK_ONLY=1
    banner
    say "  ${B}Check only.${N} Nothing will be installed or changed."
    check_python
    find_running_comfy || find_comfy_on_disk || warn "no ComfyUI found anywhere"
    resolve_model_paths

    step "What the installer would use"
    say "  ComfyUI folder : ${COMFY_DIR:-<none>}"
    say "  ComfyUI URL    : ${COMFY_URL:-<none>}"
    say "  Models folder  : ${COMFY_MODELS:-<none>}"
    for r in "${EXTRA_ROOTS[@]}"; do say "  Extra root     : $r"; done
    if [ -f "$FORGE_DIR/requirements.txt" ]; then
        say "  Config would go to: $CONFIG"
    else
        warn "This script is not inside a Forge folder, so there is nothing to"
        warn "install into. Copy it to the Forge folder and run it from there."
    fi
    say ""
    exit 0
}

main() {
    if [ "${1:-}" = "--check" ] || [ "${1:-}" = "-n" ]; then
        check_only
    fi
    banner
    say "  This sets up The Forge in:"
    say "      ${B}$FORGE_DIR${N}"
    say ""
    yesno "Carry on?" y || { say "  Nothing done."; exit 0; }

    check_python
    sort_out_comfy
    resolve_model_paths
    collect_keys
    install_forge
    write_config
    write_launcher

    step "Done"
    say ""
    say "  Start the Forge:"
    say "      ${B}cd $FORGE_DIR && ./start-forge.sh${N}"
    say ""
    say "  Then open:  ${B}http://127.0.0.1:7860${N}"
    if [ -n "$COMFY_DIR" ]; then
        say ""
        say "  ComfyUI must be running too:"
        say "      ${DIM}cd $COMFY_DIR && ./venv/bin/python main.py${N}"
    else
        say ""
        warn "No ComfyUI is set up. Nothing will render until you add one"
        warn "in The Vault, or run this installer again."
    fi
    say ""
}

main "$@"
