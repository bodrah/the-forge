# Art credits and license

Every picture in The Forge (web UI, desktop app, Android app) is original art,
drawn by code in [`make_art.py`](make_art.py). No outside images, photos, fonts
or AI-generated pictures are used.

**License: [CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/)
(public domain).** You may copy, change and use the art for anything, also for
commercial work, with no need to ask and no credit needed.

## Make the art again

1. `python art/make_art.py` writes `art/svg/*.svg` and `art/jobs.json`.
2. `godot --headless --path art/render -s render_art.gd` renders every SVG to the
   PNG / WebP files the apps use (Godot 4.4 or newer).

## Where each file goes

| Source | Used as |
|--------|---------|
| `logo.svg` | favicon, web app icons, desktop icon, Android launcher icon |
| `hero.svg`, `backdrop.svg` | web header, desktop header, Android sign-in backdrop |
| `mascot_*.svg`, `loading.svg`, `fail.svg`, `llm_offline.svg`, `banish.svg` | the flame mascot in its moods |
| `evolve_sigil.svg`, `gear.svg`, `eye_*.svg`, `lock_*.svg` | buttons and toggles |
| `vault_*.svg` | The Vault section pictures |
| `tab_*.svg`, `ic_transmute.svg` | Android tab icons |
| `monster_grow.svg` | Monster Lab banner |
| `forge.ico` | Windows desktop icon (made from the logo) |
