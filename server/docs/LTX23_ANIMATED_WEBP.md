# LTX 2.3 — Image → Animated WebP

## Status (built)

| Layer | Status |
|-------|--------|
| Dry-run pipeline + UI tab + CLI | Done |
| **Default live graph: 9in1 I2V → HEVC → anyVid2Awebp** | Done — `pipeline: ninein1` |
| Legacy Master UI graph (KSampler → WebP) | Fallback — `pipeline: master` |
| Distilled-384 + ManualSigmas + VAEDecodeTiled | Done |
| **Dual delivery: H.265 MP4 (+ silent AAC) + animated WebP** | Done |
| HEVC 10-bit (`video/h265-mp4`) + anyVid2Awebp / anyvif2webp | Done |
| Duration target ≤10 s | Config: ~8 s @ 24 fps (length 193) |

### Default live path (9in1 dual delivery)

```
still → fit(match_source)
     → UnetLoaderGGUF (Golden Lace Q4)
     → distilled-lora-384 @ 0.5 (+ body-physics enhancer)
     → DualCLIP (full Gemma 12B + LTX projection)
     → EmptyLTXVLatent + LTXVImgToVideoConditionOnly
     → CFGGuider + ManualSigmas (distilled ladder) + SamplerCustomAdvanced
     → VAEDecodeTiled → ImageScaleBy 1.5
     → VHS_VideoCombine  video/h265-mp4  yuv420p10le  crf 18
     → [post] ensure_audio_track: silent AAC if video-only
     → [post] anyVid2Awebp / anyvif2webp → outputs/.../ltx/*_anim.webp
     → keep both .mp4 and .webp (keep_mp4: true)
```

No LTX audio VAE / speech — silent AAC is for A/V MP4 compatibility only.
WebP convert: `scripts/anyVid2Awebp.bat` (alias `anyvif2webp.bat`) or python ladder (`webp_convert.method: auto|bat|python`).

### Commands

```powershell
cd C:\the-forge\server
# Validate graph structure (no Comfy needed)
py -3.11 -m prompt_factory ltx-run --validate-only

# Dry-run (placeholder multi-frame WebP)
py -3.11 -m prompt_factory ltx-dry-run --from-run trial_final --limit 4 --run-id ltx_dry

# Live (Comfy must be on :8188)
py -3.11 -m prompt_factory ltx-run --from-run trial_final --limit 1 --run-id ltx_live
```

UI: **LTX Anim** tab → select stills → uncheck Dry-run → **Run LTX I2V**.

## Goal

Same Prompt Factory UX (Gallery selection → operation tab), but:

1. Select still image(s) from Gallery / `detailed/`
2. **Vision LLM** scans image → motion/scene prompt (template in dry-run; live tries vision API if configured)
3. **LTX 2.3** image-to-video via Comfy API
4. Export **animated WebP**
   - **≤ 10 seconds**
   - **≤ 10 MB** per file

## Hardware (this PC)

- RTX 4090 24GB
- **Primary I2V model (locked):**
  - `D:\models\diffusion_models\LTX-2.3\DasiwaLTX23_goldenLaceV3-Q4_K_M.gguf` (~12.4 GB)
  - Comfy name (d_drive extra paths): `LTX-2.3/DasiwaLTX23_goldenLaceV3-Q4_K_M.gguf`
  - Full sibling present: `DasiwaLTX23_goldenLaceV3.safetensors` (~27 GB)
- Related diffusion packs in same folder: `ltx-2.3-22b-dev_transformer_only_fp8_scaled`, `ltx-sulphur_dev_fp8mixed`, etc.
- Vision caption for stills: Gemma E4B + mmproj (or Florence) — separate from LTX TE

## Verified against Master workflow

**File:** `C:\ComfyUI\user\default\workflows\LTX23_I2V_Master_UI.json`

| Node | Class | Value in graph | On disk? |
|------|--------|----------------|----------|
| 3 | `UnetLoaderGGUF` | `LTX-2.3/DasiwaLTX23_goldenLaceV3-Q4_K_M.gguf` | Yes (`D:\` and `F:\models\diffusion_models\…`) |
| 4 | `DualCLIPLoader` type=`ltxv` | clip1=`gemma_3_12B_it_fp4_mixed.safetensors` | Yes `F:\models\text_encoders\…` (~8.8 GB) |
| 4 | (same) | clip2=`ltx-2.3_text_projection_bf16.safetensors` | Yes `C:\ComfyUI\models\text_encoders\…` (~2.15 GB) |
| 5 | `VAELoader` | `LTX23_video_vae_bf16.safetensors` | Yes `C:\ComfyUI\models\vae\…` (~1.35 GB) |
| 2 | `LTXI2V_LMStudioVision` | model id string `gemma_e2b (fast)`, API `http://127.0.0.1:1234/v1` | External LM Studio host (not local llama-server) |
| 10 | `LTXVImgToVideo` | Master UI: 832×480, length **97**, strength 0.9 | PF HQ defaults below |
| 8 | `LTXVConditioning` | frame_rate **12** | duration ≈ 97/12 ≈ **8.1 s** (< 10 s) |
| 12 | `KSampler` | Master UI: steps 8 | PF HQ: **20** steps |
| 14 | `SaveAnimatedWEBP` | Master UI quality 85 | PF HQ: **quality 95** |

### Prompt Factory HQ overrides (config `ltx.i2v` / `ltx.output`)

Master UI is tuned for **speed**. Portrait stills at full res looked soft/mushy mid-clip with those widgets.

| Setting | Master UI | PF HQ default | Why |
|---------|-----------|---------------|-----|
| `fit_mode` | center-crop → 832×480 | **match_source** | Keep Illustrious 832×1216 framing |
| `steps` | 8 | **20** | Cleaner denoising (scheduler default) |
| `strength` | 0.9 | **0.78** | Hold still detail instead of reinventing soft frames |
| `img_compression` | ~18 (H.264 CRF) | **0** | No deliberate soft preprocess on conditioning |
| WebP `quality` | 85 | **95** | Sharper delivery encode |
| `max_filesize_mb` | 10 | **12** | Room for higher quality at full res |

### What this means about “Qwen”

This Master workflow does **not** load a Qwen text encoder. It loads **Gemma 3 12B (fp4 mixed) + LTX text projection** via `DualCLIPLoader` (`type: ltxv`).

Qwen weights still exist elsewhere on the machine (Qwen-Image, Z-Image, Anima, etc.) but they are **not** referenced by this JSON.

### LoRAs in Master UI workflow

**None.** There is no `LoraLoader` (or equivalent) node in `LTX23_I2V_Master_UI.json`.

---

## Second workflow: DaSiWa OmniForge (has LTX LoRA loader)

**File:** `C:\ComfyUI\user\default\workflows\DasiwaLTX23WorkflowsI2VFLF2V_omniforgeCLTX23V39.json`

### Lora loaders found

| Node | Class | What it does |
|------|--------|----------------|
| Top-level **3589** | **`DaSiWa_LTX2LoraLoader`** | **12-slot** LTX LoRA stack (`on`, `lora`, `str`, `vs`, `as` per slot) |
| Subgraph **Model Loader** · node **3440** | **`LoraLoaderModelOnly`** | Built-in distilled LoRA slot |

#### `DaSiWa_LTX2LoraLoader` (user slots)

Widget is a JSON array of 12 entries. **In the saved graph, every slot is currently:**

```json
{"on": true, "lora": "None", "str": 1, "vs": 1, "as": 1}
```

So the **loader is present**, but **no LoRA file is selected** in this saved state.  
When you pick files in Comfy, they would be paths under `loras/` (e.g. `LTX-2.3/...safetensors`).

Fields (from widget shape):

| Field | Meaning (from widget keys) |
|-------|----------------------------|
| `on` | slot enabled |
| `lora` | LoRA filename / path or `"None"` |
| `str` | strength |
| `vs` | video strength (LTX-specific) |
| `as` | audio strength (LTX-specific) |

#### Built-in distilled LoRA (Model Loader subgraph)

| Setting | Value in graph |
|---------|----------------|
| file | `LTX/ltx-2.3-22b-distilled-lora-1.1_fro90_ceil72_condsafe.safetensors` |
| strength | **0.5** |
| On disk | **Yes** as `D:\models\loras\LTX-2.3\ltx-2.3-22b-distilled-lora-1.1_fro90_ceil72_condsafe.safetensors` (~0.62 GB) — basename matches; folder prefix `LTX/` vs `LTX-2.3/` depends on how Comfy lists loras |

### Model Loader subgraph (other picks in OmniForge)

| Node | Graph value | On this PC |
|------|-------------|------------|
| `UNETLoader` | `LTX2/DaSiWa-LTX23-GoldenLace-v3_fp8.safetensors` | **Not found** under that name. Closest: `DasiwaLTX23_goldenLaceV3.safetensors` / `…Q4_K_M.gguf` under `diffusion_models\LTX-2.3\` |
| `UnetLoaderGGUF` | `placeholder.gguf` | placeholder only |
| `DualCLIPLoader` | `gemma_3_12B_it_fp8_e4m3fn.safetensors` + `ltx-2.3_text_projection_bf16.safetensors`, type `ltxv` | **Exact fp8 name not found.** Have: `gemma_3_12B_it_fp4_mixed.safetensors` (F:), `gemma-3-12b-it-heretic-v2_fp8_e4m3fn.safetensors` (D:\…\LTX-2.3\), projection on G: |
| `VAELoaderKJ` video | `LTX2/LTX23_video_vae_bf16.safetensors` | **Yes** (G: `vae\LTX23_video_vae_bf16…`; also D: quarantine/vae paths) |
| `VAELoaderKJ` audio | `LTX2/LTX23_audio_vae_bf16.safetensors` | **Yes** |
| `VAELoader` preview | `LTX2/taeltx2_3.safetensors` | **Yes** `D:\models\vae\LTX-2.3\taeltx2_3.safetensors` |
| Latent upscale | `ltx-2.3-spatial-upscaler-x2-1.1.safetensors` | **Yes** `F:\models\latent_upscale_models\…` |

### Output in OmniForge

Primary combine node is **`VHS_VideoCombine` → H.264 MP4**, not `SaveAnimatedWEBP` (that’s the Master UI graph). Our PF delivery target (animated WebP ≤10s/10MB) can still encode from frames/MP4 later.

### Takeaway

| Concern | Fact from this workflow |
|---------|-------------------------|
| LTX LoRA loader? | **Yes — `DaSiWa_LTX2LoraLoader` (12 slots)** |
| Any LoRA selected in save? | **No — all `"None"`** |
| Distilled LoRA wired? | **Yes — `ltx-2.3-22b-distilled-lora-1.1_fro90_ceil72_condsafe` @ 0.5** |
| Text encoder family? | **Gemma 3 12B + LTX projection (`ltxv`)** — still not Qwen |
| Main weight name in subgraph? | Graph says `DaSiWa-LTX23-GoldenLace-v3_fp8.safetensors`; disk has **Dasiwa goldenLaceV3** GGUF/safetensors naming variants — **do not rename claims; map deliberately when wiring** |

### Also on disk (not selected by this graph)

- `D:\models\text_encoders\LTX-2.3\gemma_3_12B_it.safetensors` (~22.7 GB full)
- `D:\models\text_encoders\LTX-2.3\gemma-3-12b-it-heretic-v2_fp8_e4m3fn.safetensors` (~12.3 GB)
- Audio VAE: `G:\…\vae\LTX23_audio_vae_bf16.safetensors` (not used in Master UI node 5)

## Animated WebP LoRA policy (Prompt Factory)

| Rule | Value |
|------|--------|
| **Always-on enhancers** (every I2V / animated WebP) | `DaSiWa_LTX23_NSFW_Bodyphysics_Fluid_Motion_Enhancer_v01` + `LTX2.3_Multi_step_video_reasoning_V0.1` |
| **Max LoRAs total** | **3** (enhancers count) |
| **Room for extras** | **1** slot from LTX LoRA **DB** (`assets` where path/base_model is LTX-2.3) |
| **Loader** | `DaSiWa_LTX2LoraLoader` (OmniForge) — fields `on/lora/str/vs/as` |
| **Still-image AI caps** | Unrelated (still: max 2 LoRAs + 1 emb for Illustrious extras) |

```bat
python -m prompt_factory scan
python -m prompt_factory ltx-loras
```

---

## LTX LoRAs on disk (inventory — extras chosen from DB)

Roots (mirrored on D: and F:):

- `D:\models\loras\LTX-2.3\`
- `F:\models\loras\LTX-2.3\`
- Also: `D:\models\loras\LTX-2\` (LTX-2 era), `F:\models\loras\LTXV\`

**LTX-2.3 `.safetensors` weights found** (same set on D and F):

| File | ~GB |
|------|----:|
| animebreastslora_ltx23-step00085000.comfy.safetensors | 0.66 |
| animeflatLTX.2.3.safetensors | 0.63 |
| cowgirl-ride-withfuta.safetensors | 0.19 |
| DaSiWa_LTX23_NSFW_Bodyphysics_Fluid_Motion_Enhancer_v01.safetensors | 0.75 |
| dream_prone_1500.safetensors | 0.80 |
| epic_cumshots-V1-LTX_2_3-CUMSH0T.safetensors | 0.40 |
| hentai_voice_ltx23_v2.comfy.safetensors | 0.61 |
| LTX 2.3 _60 FPS_Buttery_Smooth Motion_LoRa.safetensors | 1.26 |
| LTX-2_3_mc_Furry_realistic_lora_v1.safetensors | 0.40 |
| ltx-2.3-22b-distilled-lora-1.1_fro90_ceil72_condsafe.safetensors | 0.62 |
| ltx-2.3-22b-distilled-lora-384.safetensors | 7.08 |
| ltx-2.3-22b-ic-lora-union-control-ref0.5.safetensors | 0.61 |
| ltx2-3d-animations-12500-steps-k3nk.safetensors | 1.60 |
| LTX2.3_2d_NSFW_motion_enhancer.safetensors | 1.26 |
| LTX2.3_blowjob_animation_I2V_v1.0.safetensors | 0.75 |
| LTX2.3_blowjob_animation_patched.safetensors | 0.75 |
| LTX2.3_Breasts_Jiggle_Physics.safetensors | 0.63 |
| LTX2.3_CREAMPIE_ANIMATION-V0.1.safetensors | 0.63 |
| LTX2.3_Multi_step_video_reasoning_V0.1.safetensors | 0.63 |
| LTX2.3_reasoning_Sulphur-2_I2V_V4.safetensors | 0.75 |
| ltx23-ultimatedt-NSFW-sulphured_audio_v3_k3nk.safetensors | 1.60 |
| nsfw_anal_insertion_ltx23_v1.0 (1).safetensors | 0.75 |
| nsfw_riding_backshot_frontshot_ltx23_v1.0.safetensors | 1.26 |
| plora_sulfer_v1.2-step00008500.safetensors | 0.49 |
| pussyjob_v1.1_merged_ltx23.safetensors | 0.80 |
| SexGod_LTX23_DoggyStyle_v2_5.safetensors | 2.51 |
| sfwdata_LTX2_3_v0_1.safetensors | 0.40 |
| stomach_bulge_10eros_sulphur_v1.safetensors | 0.38 |
| Sulphur_LTX 2.3_better _NSFW_motion.safetensors | 0.61 |
| sulphur2_gay_sex_coachbate_v2.safetensors | 1.26 |

**LTX-2 (older) also present:** `ltx-2-19b-ic-lora-detailer.safetensors` (~2.44 GB) under `loras\LTX-2\`.

Config keeps `ltx.loras.selected: []` empty until you choose.
## Pipeline

```text
Selected still WebP
    → Vision caption (Gemma mmproj / Florence)
    → Build I2V prompt (motion, camera, duration tags)
    → LTX 2.3 img2vid (Comfy API)
    → frames
    → encode animated WebP with size/duration budget
    → outputs/<run>/ltx/{Character}_{SFW|NSFW}_{Setting}_anim.webp
```

## Constraints (hard)

| Limit | Enforcement |
|-------|-------------|
| Duration ≤ 10s | `fps * frames ≤ 10s` (e.g. 12 fps × 120 frames) |
| Size ≤ 10 MB | Re-encode quality/scale loop until under budget |
| Format | Animated WebP only for delivery |

## Config scaffold (`config.yaml` → `ltx:`)

Already stubbed:

- `max_duration_sec: 10`
- `max_filesize_mb: 10`
- `fps: 12`
- `max_width: 768`
- vision paths for Gemma mmproj

## UI

New tab **LTX / Animate** (or under Gallery action **Send to LTX**):

- Multi-select stills
- Show vision prompt (editable)
- Generate preview / accept
- Same temp → accept pattern as Detail if desired

## Non-goals for first LTX slice

- Full timeline editor
- Longer than 10s
- Replacing Illustrious still pipeline
