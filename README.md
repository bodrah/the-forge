<p align="center">
  <img src="server/prompt_factory/web/static/img/hero.webp" alt="The Forge" width="720">
</p>

# The Forge

The Forge makes pictures and short videos on your own PC. It sits on top of
[ComfyUI](https://github.com/comfyanonymous/ComfyUI): you write or import prompts,
The Forge queues the jobs, runs them on one or more ComfyUI boxes and keeps the
results in a gallery. Everything stays on your own machines.

There are three parts:

| Part | Folder | What it is |
|------|--------|------------|
| **Server** | `server/` | The engine and the web UI (Python, FastAPI). Open it in any browser. |
| **Desktop app** | `desktop/` | The Forge Desk, a native app for Windows and Linux (Godot 4). |
| **Android app** | `android/` | The Forge for phones and tablets (Kotlin, Jetpack Compose). |

The two apps are remote controls for the server. You always need the server.

## What it can do

- **The Mountain** – a locked master prompt; a local LLM writes the scenes; many jobs, many images.
- **Quick Conjure** – plain prompt in, picture out. Import whole batches from `.json`, `.txt` or `.csv`.
- **Queue** – reorder, pause, cancel, jail, and **Rush** a job or a whole file to the front.
- **Gallery** – search, share, move, export (WebP with metadata in the standard A1111 / CivitAI format).
- **Img2Img**, **Storyboard**, **Vision** (picture → prompt), **Repair Bay** (edit, detailers, upscale).
- **LTX Anim** and **Text to Video** – turn pictures or text into short videos with LTX-Video 2.3.
- **Monster Lab** – grow a video or picture step by step.
- **The Vault** – settings: download keys, model downloader, render boxes, users and roles, storage.
- **Render boxes** – more PCs with ComfyUI can join and share the queue (`server/agent/`).
- **Many users** – the owner decides which tabs each account may use.

## Requirements

- Windows 10/11 or Linux (64-bit).
- A graphics card: NVIDIA (8 GB VRAM or more is a good start) or a recent AMD card.
  It also runs on the CPU, but very slowly.
- About 20 GB of free disk space for the programs and one picture model.
- That is all. The installer gets Python, git, ComfyUI and a starter model by itself.

## Install: one command

**Windows** – open the Start menu, type `PowerShell`, open it, paste this line and press Enter:

```powershell
irm https://raw.githubusercontent.com/bodrah/the-forge/main/install.ps1 | iex
```

**Linux** – open a terminal, paste this line and press Enter:

```bash
curl -fsSL https://raw.githubusercontent.com/bodrah/the-forge/main/install.sh | bash
```

It asks only a few things: press Enter to start, which drive to use (Windows, default C:,
only if the PC has more than one), and which kind of pictures you want (realistic or anime). Then it works alone for 30 minutes or more. It:

1. installs Python 3.12 and git if they are missing (Windows: with winget;
   Linux: it asks for your password once, only if something is missing),
2. finds your graphics card and its VRAM,
3. installs ComfyUI with a template that fits the card (see below),
4. downloads one free picture model: **Juggernaut XL** (realistic) or
   **Illustrious XL** (anime) - both fit an 8 GB card and need no account,
5. puts a **The Forge** icon on the desktop.

When it is done: double-click **The Forge**. Your browser opens it. The first visit asks
you to make your own login. To make a picture, open **Quick Conjure**, type what you want,
and press **Conjure**.

### ComfyUI templates

The installer picks one by itself. With `FORGE_ADVANCED=1` you choose.

| Template | For | What it installs |
|----------|-----|------------------|
| NVIDIA CUDA | NVIDIA cards | Official PyTorch for the card's age and driver. VRAM mode from the card: very low (`--novram`) under 6 GB, low (`--lowvram`) under 10 GB, normal, or high from 24 GB. |
| AMD ROCm, frozen | Strix Halo, Strix Point, RX 9000 | A tested set, locked in time: ComfyUI 639c8fa, ROCm 7.10.0 and torch 2.9.1 from AMD's official repo.amd.com, every package version pinned. |
| AMD ROCm, current | Most RX 6000 / 7000 / 9000 and Ryzen AI cards | AMD's newest official ROCm build. Newer, less tested. |
| DirectML | Other AMD / Intel cards on Windows | Slow, but runs on most cards. |
| CPU | No usable card | Very slow. |

Already have ComfyUI? The installer finds it (running or on disk) and uses it instead.

### More control

Set these before the command (PowerShell: `$env:FORGE_ADVANCED = '1'`; Linux: `FORGE_ADVANCED=1 bash install.sh`):

- `FORGE_ADVANCED=1` – every question: folders, template, VRAM mode, download keys.
- `FORGE_DESKTOP=1` – also install the desktop app.
- `FORGE_DIR` – another folder than `%USERPROFILE%\TheForge` / `~/the-forge`.

Prefer to read the script first? Download the repository, look at `install.ps1` /
`install.sh`, then run it from the repository folder (`powershell -ExecutionPolicy Bypass
-File install.ps1` or `bash install.sh`).

## Start

Double-click **The Forge** (desktop or app menu). It starts ComfyUI, then the server,
then opens <http://127.0.0.1:7860>. By hand: `server\scripts\Start-TheForge.ps1`
(Windows) or `server/scripts/start-the-forge.sh` (Linux).

The server listens on this PC only (`127.0.0.1`). To use it from a phone or another PC,
put your machines on a private network or VPN (for example [Tailscale](https://tailscale.com/))
and set `serve.host` in `server/config.yaml`. Do not open it to the public internet.

## Desktop app

Set `FORGE_DESKTOP=1` before the install command to get it. It downloads `ForgeDesk-windows.exe` or `ForgeDesk-linux.x86_64`
from the [latest release](https://github.com/bodrah/the-forge/releases/latest) and adds a
menu entry. On first start, type your server address (for example `http://127.0.0.1:7860`).
To build it yourself, see [desktop/README.md](desktop/README.md).

## Android app

Get `TheForge-android.apk` from the [latest release](https://github.com/bodrah/the-forge/releases/latest)
and install it (allow "install unknown apps" for your browser or file manager).
On first start, type your server address. To build it yourself, see
[android/README.md](android/README.md).

## Update

Run the install command again. It pulls the new version; your `config.yaml`, data,
outputs and models stay as they are.

## Folders

```
server/     engine + web UI (Python). Your config.yaml, data/ and outputs/ live here.
desktop/    The Forge Desk source (Godot 4.4+)
android/    Android app source (Gradle, JDK 17)
art/        source of all pictures (SVG, made by code) + the script that renders them
```

## License

- Code: MIT, see [LICENSE](LICENSE). The server started as
  *Prompt Factory* (MIT, © Prompt Factory contributors).
- Art: all pictures are original, made by `art/make_art.py`, and released under
  CC0 1.0 (public domain, commercial use allowed). See [art/CREDITS.md](art/CREDITS.md).
- Models, LoRAs, ComfyUI workflows and other files you download are **not** part of The Forge.
  Check each one's license before you use it, and follow your local laws.
