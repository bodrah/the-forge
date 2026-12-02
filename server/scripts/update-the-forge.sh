#!/usr/bin/env bash
# Update The Forge from GitHub WITHOUT the server. The desktop app's loading
# screen runs this ("Update and try again") when the server does not start - the
# in-app Update button needs a running server, this does not.
# Same steps as the in-app update: git pull; files edited by hand are first
# copied to server/data/local-changes-<time>/ (nothing is lost); the Python
# packages are installed again only when requirements.txt changed.
# Output: server/data/update.log. Exit code 0 = updated (or already the newest).
SERVER="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROOT="$(dirname "$SERVER")"
mkdir -p "$SERVER/data"
LOG="$SERVER/data/update.log"
: > "$LOG"
say() { [ -n "$1" ] && printf '%s %s\n' "$(date +%H:%M:%S)" "$1" >> "$LOG"; }

if ! command -v git >/dev/null 2>&1 || [ ! -d "$ROOT/.git" ]; then
    say "This install has no git. Run the install command once to update it."
    exit 2
fi
REQ="$SERVER/requirements.txt"
before="$(sha256sum "$REQ" 2>/dev/null | cut -d' ' -f1)"
say "Getting the newest version from GitHub..."
if ! out="$(git -C "$ROOT" pull --ff-only 2>&1)"; then
    say "$out"
    # Files edited by hand block the update: keep a copy, put them back, try again.
    mapfile -t changed < <(git -C "$ROOT" diff --name-only)
    if [ "${#changed[@]}" -gt 0 ]; then
        dest="$SERVER/data/local-changes-$(date +%Y%m%d-%H%M%S)"
        for f in "${changed[@]}"; do
            [ -f "$ROOT/$f" ] && mkdir -p "$dest/$(dirname "$f")" && cp -p "$ROOT/$f" "$dest/$f"
        done
        git -C "$ROOT" checkout -- "${changed[@]}"
        say "Files edited by hand were copied to $dest"
    fi
    if ! out="$(git -C "$ROOT" pull --ff-only 2>&1)"; then
        say "$out"
        say "The update failed (see above)."
        exit 1
    fi
fi
say "$out"
after="$(sha256sum "$REQ" 2>/dev/null | cut -d' ' -f1)"
if [ "$before" != "$after" ]; then
    say "Installing Python packages (requirements.txt changed)..."
    if ! out="$("$SERVER/.venv/bin/python" -m pip install --quiet --disable-pip-version-check -r "$REQ" 2>&1)"; then
        say "$out"
        say "Installing the packages failed (see above)."
        exit 1
    fi
fi
say "Update done."
exit 0
