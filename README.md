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
- Python 3.10 or newer (3.11 recommended).
- A graphics card that ComfyUI supports (NVIDIA works best; AMD works through ROCm on Linux).
- Disk space for models. The Forge ships **no** models: you download the ones you want
  in The Vault, with your own CivitAI / Hugging Face keys. Each model has its own license.
- Optional: [git](https://git-scm.com/) (for easy updates), a local LLM server
  ([llama.cpp](https://github.com/ggml-org/llama.cpp) `llama-server` or [Ollama](https://ollama.com/))
  for the prompt-writing features.

## Install

The installer finds a ComfyUI that you already have (or installs a fresh one), builds a
Python environment, writes `config.yaml` and asks for your optional download keys.
It never deletes anything.

**Windows** – in PowerShell:

```powershell
irm https://raw.githubusercontent.com/bodrah/the-forge/main/install.ps1 | iex
```

**Linux** – in a terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/bodrah/the-forge/main/install.sh | bash
```

Prefer to read the script first? Download the repository, look at
`install.ps1` / `install.sh`, then run it from the repository folder:

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1
```

```bash
bash install.sh
```

The installer puts The Forge in `%USERPROFILE%\TheForge` (Windows) or `~/the-forge`
(Linux). Set `FORGE_DIR` first to use another folder.

## Start

1. Start ComfyUI.
2. Start the server: `server\start-forge.cmd` (Windows) or `server/start-forge.sh` (Linux),
   or use the "The Forge (server)" menu entry.
3. Open <http://127.0.0.1:7860>. The first visit asks you to make the owner login.

The server listens on this PC only (`127.0.0.1`). To use it from a phone or another PC,
put your machines on a private network or VPN (for example [Tailscale](https://tailscale.com/))
and set `serve.host` in `server/config.yaml`. Do not open it to the public internet.

## Desktop app

The installer offers it. It downloads `ForgeDesk-windows.exe` or `ForgeDesk-linux.x86_64`
from the [latest release](https://github.com/bodrah/the-forge/releases/latest) and adds a
menu entry. On first start, type your server address (for example `http://127.0.0.1:7860`).
To build it yourself, see [desktop/README.md](desktop/README.md).

## Android app

Get `TheForge-android.apk` from the [latest release](https://github.com/bodrah/the-forge/releases/latest)
and install it (allow "install unknown apps" for your browser or file manager).
On first start, type your server address. To build it yourself, see
[android/README.md](android/README.md).

## Update

Run the installer again. With git it pulls the new version; your `config.yaml`, data,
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
