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
  It shows each picture while it is made, in its own shape, with a percent that learns from your last pictures.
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
- About 10 GB of free disk space for the programs, plus room for your picture models.
- That is all. The installer gets Python, git and ComfyUI by itself.

## Install: one command

**Windows** – open the Start menu, type `PowerShell`, open it, paste this line and press Enter:

```powershell
irm https://raw.githubusercontent.com/bodrah/the-forge/main/install.ps1 | iex
```

**Linux** – open a terminal, paste this line and press Enter:

```bash
curl -fsSL https://raw.githubusercontent.com/bodrah/the-forge/main/install.sh | bash
```

It asks two things at most: press Enter to start, and which drive to use (Windows, default
C:, only if the PC has more than one). Then it works alone for 20 minutes or more. It:

1. installs Python 3.12 and git if they are missing (Windows: with winget;
   Linux: it asks for your password once, only if something is missing),
2. finds your graphics card and its VRAM,
3. installs ComfyUI with a template that fits the card (see below),
4. puts a **The Forge** icon on the desktop.

When it is done, follow **[After installing: first steps](#after-installing-first-steps)** below:
start it, add your download keys, add a picture model, make your first picture.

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

- `FORGE_ADVANCED=1` – every question: folders, template, VRAM mode.
- `FORGE_DESKTOP=0` (Windows) – skip the desktop app; the icon then opens the browser.
- `FORGE_DESKTOP=1` (Linux) – also install the desktop app.
- `FORGE_DIR` – another folder than `%USERPROFILE%\TheForge` / `~/the-forge`.

Prefer to read the script first? Download the repository, look at `install.ps1` /
`install.sh`, then run it from the repository folder (`powershell -ExecutionPolicy Bypass
-File install.ps1` or `bash install.sh`).

## After installing: first steps

### 1. Start The Forge and make your login

**Windows:** double-click **The Forge** on the desktop. It opens the desktop app, and the
app starts ComfyUI and The Forge in the background (hidden, no windows). **Closing the
app stops both.** The installer opens it once for you at the end.

**Linux:** The Forge starts by itself when you log in; **The Forge** in the app menu opens
it in the browser. (To stop the start at login: delete `~/.config/autostart/the-forge.desktop`.)

The first start can take a minute or two. Then the first screen asks you to make a login
(*"Create the first login"* in the app, *"Forge my login"* in the browser). Pick a name and a
password. This account is the owner: it can change every setting.

### 2. Add your download keys (CivitAI and Hugging Face)

The Forge downloads models for you from two websites. Each one wants its own free key.
The installer does not ask for them; you add them in The Forge.

| Key | What it is for | Do I need it? |
|-----|----------------|---------------|
| **CivitAI API key** | Most picture models (checkpoints) and LoRAs come from CivitAI. | **Yes, to download from CivitAI.** Without it, most CivitAI downloads fail. |
| **Hugging Face token** | "Gated" models on Hugging Face, for example the parts for video (LTX). | Only for gated files. Public files download without it. |

**Get a CivitAI API key**

1. Make a free account at <https://civitai.com>.
2. Open <https://civitai.com/user/account/security>.
3. Scroll to **API Keys**, click **Add API key**, give it any name, then copy the key.

**Get a Hugging Face token**

1. Make a free account at <https://huggingface.co>.
2. Open <https://huggingface.co/settings/tokens>.
3. Click **Create new token**, pick the type **Read**, create it, then copy the token.
4. For a gated model: open the model's page on Hugging Face once and click
   **Agree and access** (or similar). Without that, the token is not enough.

**Put the keys into The Forge**

1. In The Forge, click **Settings** (top right). This opens **The Vault**.
2. Open **The Keyring**. Under **Keys to the Kingdom**, paste the key into **CivitAI**
   and the token into **HuggingFace**.
3. Click **Seal the keys**.

The keys are stored only on your PC, in `server/data/download_keys.json`. They never
go into `config.yaml`, and they never leave the PC except to talk to CivitAI or Hugging Face.

### 3. Add picture models

The Forge comes with no models. You need at least one **checkpoint** (the main
picture model) before you can make anything. Check each model's license on its page.

| Kind | What it does | Folder |
|------|--------------|--------|
| Checkpoint | The main model: it makes the picture. | `ComfyUI\models\checkpoints` |
| LoRA | A small add-on: a style, a character, a detail. | `ComfyUI\models\loras` |
| VAE | Turns the result into pixels (most checkpoints have one built in). | `ComfyUI\models\vae` |
| Embedding | A saved word or style for the prompt. | `ComfyUI\models\embeddings` |
| Upscaler | Makes pictures bigger and sharper. | `ComfyUI\models\upscale_models` |

The folders are inside the folder where The Forge was installed (Windows default:
`C:\Users\<you>\TheForge\ComfyUI\models`; Linux: `~/the-forge/ComfyUI/models`).
If you already had ComfyUI, its own `models` folder is used.

**Way A: download inside The Forge (needs the CivitAI key for CivitAI)**

1. **Settings** > **The Vault** > **The Grimoire** > **The Summoning Circle**.
2. Either paste a CivitAI model page link into **Summon by link** and click **Summon**,
   or search: pick **Source** (CivitAI or HuggingFace), **Family** and **Type**, type a name,
   click **Search**, then summon the one you want.
3. Running downloads show under **Active rituals**, finished ones under **Completed rituals**.

**Way B: download it yourself, then Summon from this PC**

1. Download a model file (`.safetensors`, `.gguf`, ...) from the model's website, in your browser.
2. In **The Summoning Circle**, at **Summon from this PC**, click **Browse…** and pick the file
   (or **Folder…** for a folder of them), then click **Summon**.
3. The Forge reads the file to know what it is (checkpoint, LoRA and its family, VAE, text
   encoder, upscaler, ...), shows where it goes, and MOVES it into the right models folder.
   **Type** lets you correct it when the guess is wrong. It shows in the download list.

**Way C: copy the files yourself**

1. Download a model file (`.safetensors`) from the model's website.
2. Put it into the matching folder from the table above.
3. In The Forge, click **Refresh model scan** (in The Summoning Circle), or **Refresh**
   next to **Checkpoint** on the Quick Conjure page.

**Which models fit my card?** Look at the model's base type on its page:

- **SDXL-based models** (SDXL, Illustrious, Pony and similar, about 6–7 GB) work on
  **8 GB** cards. Good first choice.
- **SD 1.5 models** (about 2 GB) work on almost any card, even 4–6 GB.
- **Flux** and other big models want **12 GB or more**; on 8 GB pick a small *GGUF* or *fp8* version.
- **Video (LTX)** wants **12 GB or more**, and some parts need the Hugging Face token.

### 4. Make your first picture

1. Open **Quick Conjure** (top of the page).
2. **Checkpoint**: pick your model. Not in the list? Click **Refresh**.
3. Type what you want to see into the prompt box, in plain words.
4. **Resolution**: 832 × 1216 (portrait) or 1216 × 832 (landscape) suits SDXL models;
   use 512 × 768 for SD 1.5 models.
5. **Steps** 25–30 and **CFG** 4–7 are good starting values. **Images**: how many to make.
   **Sampler** and **Scheduler**: when you pick a model, they change to the pair its family
   is made for (Anima, Flux, Krea 2: euler + simple; Illustrious / SDXL: euler_ancestral +
   normal). You can pick others. An import file can set them per prompt (`"sampler"`, `"scheduler"`).
6. Click **✨ Conjure**. The picture appears when it is done; the **Queue** tab shows progress.

All your pictures are in the **Gallery** tab, and saved as files in `server/outputs`.

### 5. Add features (optional)

A new install shows only what works without extra parts. The rest stays hidden until
you install it: **Settings** > **The Vault** > **Features** (web page, owner account) or
**Settings** > **Features** (desktop app). Each **Install** button really downloads the
files into ComfyUI's models folder and adds the ComfyUI nodes it needs.

| Feature | What it adds | Download |
|---------|--------------|----------|
| AI writer and picture reader | Transmute, the Vision tab, Storyboard, prompt changes on The Mountain. A small uncensored Gemma 4 AI on this PC (llama-server, Vulkan). | 4–7 GB |
| Upscaler | Monster Lab "grow" and Repair Bay upscale (4x-UltraSharp). | 0.1 GB |
| Face finder | Repair Bay face repair (face_yolov8m). | 0.05 GB |
| Picture editing | Repair Bay edit and Monster Lab mix (Qwen Image Edit 2511). Best with 12 GB graphics memory. | 21–23 GB |
| Video (LTX 2.3) | LTX Anim and Text to Video. Not installable from here yet. | – |

When a feature adds ComfyUI nodes, ComfyUI restarts at the end (a picture being made
stops; waiting pictures stay in the queue).

### 6. Let CivitAI make pictures (optional, costs Buzz)

CivitAI can make pictures for you on its own computers. You pay with **Buzz**, the money of
the CivitAI site. This needs the CivitAI key (step 2), and the key must be allowed to make pictures.

1. Pick your models. Only **Krea 2** models and LoRAs work. There are two ways:
   - **With a link, no download:** open **Quick Conjure**, pick the box **CivitAI**, click **Add model**,
     paste the link of the model's CivitAI page, click **Add**. It is in the list at once.
   - **With a file:** put the model on this PC (step 3). CivitAI must have the same file. The Forge finds
     the right model by the file's content, so the file name does not matter.
2. Open **Queue**. Next to **This PC** there is now **CivitAI**. It is off. Tick it to switch it on.
   Pick how many jobs run at once.
3. In **Quick Conjure** pick the tab **CivitAI**, or **All boxes**: then every box that is on helps.
4. In **Quick Conjure** pick **SFW** (pays with blue and green Buzz; CivitAI hides a picture that it
   rates as adult, and you still pay for it) or **NSFW** (pays with yellow Buzz). Each new job keeps
   this choice. The same switch in the **Queue** is only for jobs that have no choice of their own.

CivitAI takes jobs with one picture, without a start picture and without face repaint. The first
job with a model can wait 10 to 25 minutes, because CivitAI loads the model first.
Without Buzz, or after 5 hidden or refused pictures in a row, the box switches itself off and says why.
An import file can say it for each prompt: `"civitai": "sfw"` or `"civitai": "nsfw"`. Left out: the choice
on the **Quick Conjure** page.

### 7. Problems

| What you see | What to do |
|--------------|-----------|
| The installer stopped with a red error. | Run the same install command again. It continues where it stopped. |
| "PyTorch could not use the graphics card", or *WinError 4551* | Windows Smart App Control blocked it. Settings > System > For developers > turn on **Developer Mode**, restart the PC, start The Forge again. Also update the graphics driver. |
| "Could not reach 127.0.0.1:7860" | Wait a minute after the first start, then try again. Still nothing: read the end of `server\data\forge.log` (and `forge.err.log`). |
| "Nothing answered at 127.0.0.1:8188" (ComfyUI) | Wait a minute: ComfyUI loads after The Forge. Still nothing: read the end of `server\data\comfyui.log`. |
| The **Checkpoint** list is empty. | Add a model (step 3), then click **Refresh**. |
| CivitAI downloads fail. | Add the CivitAI key (step 2). |
| The box **CivitAI** switched itself off. | Read the line next to it in the Queue. Out of Buzz: get more on CivitAI, then tick it again. |
| "certificate has expired" or "CERTIFICATE_VERIFY_FAILED" | Set the PC's clock right (Windows: Settings > Time & language > Set time automatically). An antivirus that scans web traffic can also cause it. |
| "Out of memory", or it is very slow on an 8 GB card. | Use a smaller resolution and **Images** 1. Use SDXL or SD 1.5 models, not Flux, on 8 GB. |
| A new prompt with a Krea 2 model takes minutes before it starts. | **Settings > The Vault > Decrees > Krea 2 memory** must say **Low** (it does from the start). Then the graphics card reads the prompt when it fits there. **Full** lets the model use its largest form. |
| ComfyUI stopped, or a USB drive with your models fell off. | Nothing to do. The line waits for the drive, and starts the ComfyUI that the installer made again by itself. |

### Start and stop by hand

Windows: start with `server\scripts\Start-TheForge.ps1`, stop with `server\scripts\Stop-TheForge.ps1`.
Linux: start with `server/scripts/start-the-forge.sh`. Both run hidden; their output is in
`server/data/forge.log` and `server/data/comfyui.log`.

The server listens on this PC only (`127.0.0.1`). To use it from a phone or another PC,
put your machines on a private network or VPN (for example [Tailscale](https://tailscale.com/))
and set `serve.host` in `server/config.yaml`. Do not open it to the public internet.

## Desktop app

Windows: the installer installs it by default (set `FORGE_DESKTOP=0` to skip it). Linux: set
`FORGE_DESKTOP=1` before the install command. It comes from the
[latest release](https://github.com/bodrah/the-forge/releases/latest). On first start, type your server address (for example `http://127.0.0.1:7860`).
When the server is on the same PC, the app starts The Forge and ComfyUI if they are not running,
and on Windows closing the app stops them again.

**Text size and font** (for people who see poorly): the login screen has **A-** / **A+**
buttons, and **Settings** > **Text & display** has the text size (100–300 %), easy-to-read
fonts and bold text. Text size zooms the whole app together, so the layout keeps its shape.
Keys anywhere in the app: **Ctrl +** bigger, **Ctrl -** smaller, **Ctrl 0** back to 100 %.
To build it yourself, see [desktop/README.md](desktop/README.md).

## Android app

Get `TheForge-android.apk` from the [latest release](https://github.com/bodrah/the-forge/releases/latest)
and install it (allow "install unknown apps" for your browser or file manager).
On first start, type your server address. To build it yourself, see
[android/README.md](android/README.md).

## Update

From inside The Forge (owner account):

1. **Settings** > **The Vault** > **Update The Forge**.
2. Click **Check GitHub**. It lists what is new.
3. Click **Update now**. It gets the new files (and the newest desktop app, if you
   have it), and installs new packages when needed.
4. Click **Restart to finish**. The page reloads with the new version.

The server does not start, so there is no Settings page? The desktop app's loading screen
shows **Update The Forge and try again** after a minute: it gets the new files without the
server, then starts The Forge again (log: `server/data/update.log`).

Or run the install command again. Either way your `config.yaml`, keys, pictures and
models stay as they are.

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
