# LocalSprite (v1.0.8)

**LocalSprite** is a local-first AI pixel-art sprite generator built directly into **Aseprite**. Generate crisp, grid-aligned, palette-locked pixel-art sprites on your own GPU (DreamShaper XL Lightning, SDXL Base 1.0, or SD 1.5 + custom LoRAs) or optionally via the **Retro Diffusion Cloud API** — with a 100% non-blocking UI, warm background worker, and zero external web UI required.

---

## Key Features Implemented (`v1.0.8`)

### Generation Engines & Model Support
* **Local SDXL (`Diffusers`):** Native support for `.safetensors` / `.ckpt` SDXL checkpoints, including **DreamShaper XL Lightning SFW** (OpenRAIL++, 6-step `DPM++ SDE Karras` with automatic overbake protection) and **SDXL Base 1.0** (with optional 8-step `LCM-LoRA` Turbo mode).
* **Local SD 1.5 & Auto Online SDXL:** Automatic architecture inspection via `.safetensors` headers prevents SDXL / SD 1.5 / Flux mismatches with clear error messages.
* **Custom Style LoRAs:** Auto-scans `%USERPROFILE%\LocalSprite\loras` (plus legacy `%USERPROFILE%\AsepritePixelAI\loras`) with adjustable strength (`0–200%`), `(None)` option, and custom file browsing.
* **Optional Retro Diffusion Cloud API:** Supports `rd_fast__default`, `rd_plus__default`, `rd_pro__default`, and `rd_pro__spritesheet` via your own `rdpk-` API key.

### Pixel-Art Post-Processing & Palette Engine
* **5 Downscaling Algorithms:**
  * `K-Centroid + Auto-Grid (Best)` — Automatically detects underlying pixel-grid phase and clusters sub-cells while preserving dark ink outlines.
  * `Crisp Grid Snap` — Center-sampled block snapping with ink-outline preservation.
  * `Contrast-Aware (PixelOE)` — Morphological contrast expansion before downscaling.
  * `Box Average` & `Nearest Neighbor`.
* **Perceptual CIELAB Palette Locking:**
  * `Auto Quantize (CIELAB)` — K-Means perceptual color quantization (`0–64` colors).
  * `Active Aseprite Palette (CIELAB)` — Reads your currently open Aseprite sprite's palette, maps generated colors in perceptual CIELAB space, and applies the exact palette to the new sprite.
  * Built-in presets: `1930s Ink B&W (4 / 8 Colors)`, `Game Boy (4 Colors)`, `PICO-8 (16 Colors)`, and `Endesga 32 (32 Colors)`.
* **Optional Dithering & Sprite Polish:** `None (Clean)` or `Ordered Bayer 2x2 (Subtle)`, `1930s B&W Mode`, `Smart Prompt Boost`, `Auto-Center & Clean` (removes stray 1px dust + centers with clean margins), and `1px Ink Outline` (using the palette's darkest color).
* **Background Removal:** `Remove BG (Smart AI - silueta)`, `Remove BG (Fast AI - u2netp)`, `Remove BG (Instant Flood-Fill)`, or `Keep Background`, with adjustable `BG Cutoff` alpha threshold (`10–240`).

### Performance, Hardware & UI Architecture
* **Configurable RAM & VRAM Management (`v1.0.8`):** Choose your preferred **RAM Mode** in **Tuning**:
  * `Balanced (Auto-Free After 2 min)` *(Default)* — Keeps the model warm for 2 minutes of rapid iteration, then automatically unloads and exits Python cleanly (**0 MB idle RAM**).
  * `Low RAM (Unload After Sprite)` — Frees the 6 GB SDXL model *before* running `rembg` background removal, trims Windows working set memory, and exits Python immediately after saving (**0 MB idle RAM**).
  * `Ultra-Low RAM (Low Peak + Unload)` — Uses `enable_sequential_cpu_offload()` + attention slicing + VAE tiling for tight 8–16 GB RAM PCs or 6 GB GPUs, then exits to **0 MB**.
  * `Keep Warm (15 min Fast Mode)` — Classic marathon mode for 32 GB+ RAM workstations.
  * Includes a 1-click **Free RAM** button in the footer, automatic **VRAM-First** placement when your GPU can hold the entire model (e.g., SD 1.5 on 8 GB or SDXL on 12 GB+), single-slot `rembg` caching, and automatic worker shutdown whenever Aseprite closes.
* **Automatic GPU Precision Fallback:** Detects your GPU compute capability and selects native `bfloat16` (Ampere/Ada/Blackwell), `float16`, or `float32` (GTX 16-series / legacy GPUs / CPU), with manual overrides in the **Tuning** tab.
* **Aseprite Best-Practice Zero-Freeze UI Architecture (`v1.0.8`):**
  * **Zero-`os.execute()` Warm Worker IPC:** When the background worker is alive, **Models Dir**, **LoRAs Dir**, **Open Full Error Log**, **Install**, and **Download** dispatch via a 50ms background command thread calling native Win32 `os.startfile` (`ShellExecuteW`) — 0ms UI freeze even mid-generation.
  * **Zero-VBS Direct Cold Fallback:** When the worker is cold, folder/log/installer opens skip `wscript.exe` and `.vbs` AMSI scanning completely and defer execution by 1 UI tick so button animations and status text stay instant.
  * **Zero-Churn Sliders & Memoized Persistence:** Sliders use Aseprite's native `onrelease` event (zero timer churn while dragging), text inputs share one reusable debounced timer, `settings.json` writes are memoized to skip redundant disk I/O, dialog window position persists across sessions, and `autoscrollbars` prevents clipping on smaller displays.
  * Compact wrapped error dialogs save full Python tracebacks to `%USERPROFILE%\LocalSprite\last_error.log`.

---

## Installation & Quick Start (Windows)

1. Download `localsprite-v1.0.8.aseprite-extension` from [GitHub Releases](https://github.com/Dunulex/localsprite/releases) (or zip the repository root files and rename `.zip` to `.aseprite-extension`).
2. Open **Aseprite**, go to **Edit -> Preferences -> Extensions -> Add Extension**, select the `.aseprite-extension` file, and restart Aseprite completely.
3. Open **File -> Scripts -> LocalSprite...**
4. Go to the **Cloud & Setup** tab:
   * Click **1. Install / Update Python & AI** (installs Python 3.11 if missing, PyTorch CUDA 12.8, Diffusers, `rembg`, and pre-caches `silueta`/`u2netp`).
   * Click **2. Download Free Models (DreamShaper / SDXL)** and choose option **1** for **DreamShaper XL Lightning SFW + Pixel Art LoRAs** (fastest & commercially safe under OpenRAIL++).
5. Go to the **Models** tab, click **Refresh Lists**, select `DreamShaperXL_Lightning-SFW.safetensors` (auto-tunes to 6 steps, CFG 2, DPM++ SDE Karras), enter a prompt in **Generate**, and click **Generate Sprite**.

### Default Data Folders
* **Models:** `%USERPROFILE%\LocalSprite\models`
* **LoRAs:** `%USERPROFILE%\LocalSprite\loras`
* **Settings & Logs:** `%USERPROFILE%\LocalSprite\settings.json`, `localsprite_log.txt` (via **Cloud & Setup → Open Logs File**), & `last_error.log`

---

## UI Tab Overview

| Tab | Controls |
| :--- | :--- |
| **Generate** | Prompt, Negative Prompt, Grid Size (`16`–`256`), Quality Preset, Background Mode, Palette Mode, `1930s B&W Mode`, `Smart Prompt Boost`, `Auto-Center & Clean`, `1px Ink Outline` |
| **Models** | Engine (`Local SDXL`, `Local SD 1.5`, `Auto Online SDXL`, `Retro Diffusion Cloud`), Model dropdown, Style LoRA dropdown, LoRA Strength (`0–200%`), Refresh Lists, `Models Dir`, `LoRAs Dir`, Custom Model/LoRA file pickers |
| **Tuning** | Steps (`4–50`), CFG Scale (`1–15`), Auto Colors (`0–64`), BG Cutoff (`10–240`), Pixelizer method, Dithering, GPU Precision, Seed (`-1` = random), Reset Best Quality Defaults |
| **Cloud & Setup** | Retro Diffusion API Key & Style, One-click Python/AI installer, One-click Open-License Model Downloader, Free RAM & VRAM (Stop Worker), Open Logs File |

---

## Upcoming Features Roadmap

### v1.1.0 — Canvas Workflows & Environment Assets
- [ ] **Canvas Img2Img (Sketch-to-Sprite):** Use your active Aseprite canvas or selection as a starting sketch with adjustable denoising strength.
- [ ] **Seamless Tiling Toggle:** Enable circular Conv2D padding in SDXL/SD 1.5 for seamless floor, wall, and terrain textures.
- [ ] **Non-Square & Widescreen Aspect Ratios:** Native SDXL bucket support (`16:9` / `1344x768`, `4:3`, `3:2`) for parallax backgrounds and environment art.
- [ ] **Insert Directly Into Active Layer / New Frame:** Option to drop generated sprites straight into the current Aseprite document instead of opening a new tab.

### v1.2.0 — Batching, Variations & Prompt Tools
- [ ] **Batch Sprite Generation (2x2 / 4-Variation Sheet):** Generate multiple seeds in one click to pick the cleanest silhouette.
- [ ] **Inpainting / Masked Region Redraw:** Redraw only a selected area (e.g., swap a helmet, weapon, or expression) using Aseprite's active selection mask.
- [ ] **Prompt Presets & Asset Type Quick-Tags:** One-click prefixes for Top-Down 3/4, Side-View, 16x16 Icon, Modular Tile, and Background Scene.
- [ ] **Custom Trained General Pixel-Art LoRA Support:** First-class preset integration for Dunulex's custom general pixel-art LoRA.

### v1.3.0 — Animation & Cross-Platform
- [ ] **Sprite Sheet & Multi-Frame Consistency Helpers:** Reference-guided pose/direction workflows (idle, walk, 4-direction turnarounds).
- [ ] **ControlNet / Pose & Silhouette Guidance:** Lock sprite proportions to an existing template or skeleton.
- [ ] **Linux & macOS Installer Parity:** Native `.sh` setup and model-download scripts for Linux (CUDA/ROCm) and Apple Silicon (MPS).

---

## Credits & License

**Created by:** Dunulex  
**Contact & Support:** dunulex@gmail.com

### License
LocalSprite is open-source software released under the **MIT License** (see `LICENSE` for full terms). All sprites and assets you generate with LocalSprite belong to you for personal or commercial use, subject to the licenses of whichever AI models or cloud APIs you choose to run.

### Third-Party Acknowledgments
LocalSprite does not bundle AI models or Python libraries; setup scripts download them directly from their official sources under their respective licenses:
* **Base Models:** SDXL Base 1.0 (Stability AI, CreativeML Open RAIL++-M) & DreamShaper XL Lightning (Lykon, CreativeML Open RAIL++-M)
* **LoRAs:** Pixel Art XL (nerijs), CC0 Pixel Art SDXL LoRA, SDXL LCM-LoRA
* **Local Stack:** Python, PyTorch, Hugging Face Diffusers, rembg / ONNX Runtime
* **Optional Cloud Engine:** Retro Diffusion API (not affiliated with Dunulex or Aseprite)
