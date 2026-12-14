import os
import sys
import gc
import json
import time
import base64
import traceback
import threading
import urllib.request
import urllib.error
from collections import deque

WORKER_VERSION = "1.0.8"
IDLE_TIMEOUT_SECONDS = 120  # Default auto-unload after 2 minutes idle (overridden by memory_mode)
MAX_LOG_BYTES = 512 * 1024  # Auto-trim log file when exceeding 512 KB
_LOG_LOCK = threading.Lock()
_DEFAULT_LOG_PATH = os.path.join(os.path.expanduser("~"), "LocalSprite", "localsprite_log.txt")


def get_log_path(override_path=None):
    p = (override_path or "").strip()
    return os.path.normpath(p) if p else _DEFAULT_LOG_PATH


def append_worker_log(message, log_path=None):
    """Appends a timestamped entry to localsprite_log.txt with safe auto-rotation."""
    target = get_log_path(log_path)
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    entry = f"[{ts}] {message.rstrip()}\n"
    with _LOG_LOCK:
        try:
            parent = os.path.dirname(target)
            if parent:
                os.makedirs(parent, exist_ok=True)
            if os.path.isfile(target) and os.path.getsize(target) > MAX_LOG_BYTES:
                try:
                    with open(target, "rb") as rf:
                        rf.seek(-256 * 1024, os.SEEK_END)
                        tail = rf.read()
                    nl = tail.find(b"\n")
                    if nl != -1:
                        tail = tail[nl + 1:]
                    with open(target, "wb") as wf:
                        wf.write(b"--- [Log auto-trimmed to recent entries] ---\n")
                        wf.write(tail)
                except OSError:
                    pass
            with open(target, "a", encoding="utf-8", errors="replace") as lf:
                lf.write(entry)
        except OSError:
            pass

PIPE_CACHE = {
    "base_key": None,
    "pipe": None,
    "gen_size": 1024,
    "lora_key": None,
}
REMBG_SESSIONS = {}
GPU_INFO_CACHE = None


def normalize_memory_mode(raw):
    text = (raw or "").strip().lower()
    if not text:
        return "Balanced (Auto-Free After 2 min)"
    if "ultra" in text:
        return "Ultra-Low RAM (Low Peak + Unload)"
    if "low ram" in text or "unload after" in text:
        return "Low RAM (Unload After Sprite)"
    if "keep warm" in text or "15 min" in text:
        return "Keep Warm (15 min Fast Mode)"
    return "Balanced (Auto-Free After 2 min)"


def get_memory_policy(memory_mode):
    mode = normalize_memory_mode(memory_mode)
    if mode == "Low RAM (Unload After Sprite)":
        return {
            "mode": mode,
            "unload_before_rembg": True,
            "exit_after_job": True,
            "sequential_offload": False,
            "idle_timeout": 5,
        }
    elif mode == "Ultra-Low RAM (Low Peak + Unload)":
        return {
            "mode": mode,
            "unload_before_rembg": True,
            "exit_after_job": True,
            "sequential_offload": True,
            "idle_timeout": 5,
        }
    elif mode == "Keep Warm (15 min Fast Mode)":
        return {
            "mode": mode,
            "unload_before_rembg": False,
            "exit_after_job": False,
            "sequential_offload": False,
            "idle_timeout": 900,
        }
    return {
        "mode": mode,
        "unload_before_rembg": False,
        "exit_after_job": False,
        "sequential_offload": False,
        "idle_timeout": 120,
    }


def trim_process_memory():
    """Releases Python objects, PyTorch CUDA caches, and asks Windows to return freed heap pages to the OS."""
    gc.collect()
    try:
        if "torch" in sys.modules:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
                if hasattr(torch.cuda, "ipc_collect"):
                    torch.cuda.ipc_collect()
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            import ctypes
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            ctypes.windll.psapi.EmptyWorkingSet(handle)
        except Exception:
            pass


def unload_pipeline_only():
    pipe = PIPE_CACHE.get("pipe")
    PIPE_CACHE["pipe"] = None
    PIPE_CACHE["base_key"] = None
    PIPE_CACHE["lora_key"] = None
    if pipe is not None:
        try:
            if hasattr(pipe, "unload_lora_weights"):
                pipe.unload_lora_weights()
        except Exception:
            pass
        try:
            if hasattr(pipe, "maybe_free_model_hooks"):
                pipe.maybe_free_model_hooks()
        except Exception:
            pass
        del pipe
    trim_process_memory()


def unload_all_models():
    unload_pipeline_only()
    if REMBG_SESSIONS:
        REMBG_SESSIONS.clear()
        trim_process_memory()

BUILTIN_PALETTES = {
    "1930s Ink B&W (4 Colors)": [
        [13, 13, 16], [79, 79, 88], [164, 164, 174], [242, 241, 234]
    ],
    "1930s Ink B&W (8 Colors)": [
        [12, 12, 15], [40, 40, 46], [72, 72, 80], [108, 108, 118],
        [145, 145, 154], [182, 182, 188], [216, 215, 212], [245, 244, 238]
    ],
    "Game Boy (4 Colors)": [
        [15, 56, 15], [48, 98, 48], [139, 172, 15], [155, 188, 15]
    ],
    "PICO-8 (16 Colors)": [
        [0, 0, 0], [29, 43, 83], [126, 37, 83], [0, 135, 81],
        [171, 82, 54], [95, 87, 79], [194, 195, 199], [255, 241, 232],
        [255, 0, 77], [255, 163, 0], [255, 236, 39], [0, 228, 54],
        [41, 173, 255], [131, 118, 156], [255, 119, 168], [255, 204, 170]
    ],
    "Endesga 32 (32 Colors)": [
        [190, 74, 47], [215, 118, 67], [234, 212, 170], [228, 166, 114],
        [184, 111, 80], [115, 62, 57], [62, 39, 49], [162, 38, 51],
        [228, 59, 68], [247, 118, 34], [254, 174, 52], [254, 231, 97],
        [99, 199, 77], [62, 137, 72], [38, 92, 66], [25, 60, 62],
        [18, 78, 137], [0, 149, 233], [44, 232, 245], [255, 255, 255],
        [192, 203, 220], [139, 155, 180], [90, 105, 136], [58, 68, 102],
        [38, 43, 68], [24, 20, 37], [255, 0, 68], [104, 56, 108],
        [181, 80, 136], [246, 117, 122], [232, 183, 150], [194, 133, 105]
    ],
}


def normalize_model_mode(raw):
    text = (raw or "").strip().lower()
    if not text:
        return "Local SDXL"
    if "retro" in text or "cloud" in text:
        return "Retro Diffusion Cloud"
    if "1.5" in text or "sd15" in text or "sd 15" in text:
        return "Local SD 1.5"
    if "online" in text or text.startswith("auto"):
        return "Auto Online SDXL"
    return "Local SDXL"


def is_lightning_checkpoint(filepath):
    if not filepath:
        return False
    name = os.path.basename(filepath).lower()
    return ("lightning" in name) or ("dreamshaperxl_turbo" in name)


def inspect_safetensors_keys(filepath):
    if not filepath or not os.path.isfile(filepath) or not filepath.lower().endswith(".safetensors"):
        return None
    try:
        from safetensors import safe_open
        with safe_open(filepath, framework="pt", device="cpu") as f:
            return list(f.keys())
    except Exception:
        return None


def detect_checkpoint_arch(filepath):
    keys = inspect_safetensors_keys(filepath)
    if not keys:
        return "UNKNOWN"
    for k in keys:
        if "double_blocks." in k or "single_blocks." in k or "joint_blocks." in k:
            return "FLUX_OR_SD3"
    has_sdxl = any(
        ("conditioner.embedders.1." in k)
        or ("transformer_blocks.5." in k)
        or ("transformer_blocks.9." in k)
        or ("add_embedding." in k)
        for k in keys
    )
    if has_sdxl:
        return "SDXL"
    has_sd15 = any(
        ("cond_stage_model." in k) or ("model.diffusion_model.input_blocks." in k)
        for k in keys
    )
    if has_sd15:
        return "SD15"
    return "UNKNOWN"


def detect_lora_arch(filepath):
    keys = inspect_safetensors_keys(filepath)
    if not keys:
        return "UNKNOWN"
    for k in keys:
        if "double_blocks" in k or "single_blocks" in k or "joint_blocks" in k:
            return "FLUX_OR_SD3"
    has_sdxl = any(
        ("lora_te2_" in k)
        or ("text_encoder_2" in k)
        or ("transformer_blocks_5" in k)
        or ("transformer_blocks.5" in k)
        or ("transformer_blocks_9" in k)
        or ("transformer_blocks.9" in k)
        or ("input_blocks_7_1" in k)
        or ("input_blocks_8_1" in k)
        for k in keys
    )
    if has_sdxl:
        return "SDXL"
    has_sd15 = any(
        ("lora_unet_" in k) or ("lora_te_" in k) or ("unet." in k)
        for k in keys
    )
    if has_sd15:
        return "SD15"
    return "UNKNOWN"


def atomic_write(path, text):
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except OSError:
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        except OSError:
            pass


def write_status(status_path, text):
    if status_path:
        atomic_write(status_path, text)


def find_first_file(folder, exts=(".safetensors", ".ckpt")):
    if not folder or not os.path.isdir(folder):
        return ""
    for fname in sorted(os.listdir(folder)):
        if fname.lower().endswith(exts):
            return os.path.join(folder, fname)
    return ""


def detect_gpu_precision(precision_pref="Auto (Safe Fallback)"):
    import torch

    pref = (precision_pref or "Auto (Safe Fallback)").strip()

    if not torch.cuda.is_available():
        info = {
            "device": "cpu",
            "gpu_name": "CPU Only (No CUDA)",
            "compute_cap": "N/A",
            "precision": "float32",
            "is_fallback": True,
            "notice": "FALLBACK: CPU float32 (No CUDA GPU detected)"
        }
        return torch.float32, info

    gpu_name = torch.cuda.get_device_name(0)
    short_gpu = gpu_name.replace("NVIDIA GeForce ", "").replace("NVIDIA ", "")
    major, minor = torch.cuda.get_device_capability(0)
    cap_str = f"{major}.{minor}"
    name_low = gpu_name.lower()

    bf16_ok = False
    if major >= 8:
        try:
            bf16_ok = bool(torch.cuda.is_bf16_supported())
        except Exception:
            bf16_ok = False

    is_gtx_16 = any(tag in name_low for tag in ("gtx 16", "1630", "1650", "1660"))

    if pref == "Force float32":
        info = {
            "device": "cuda",
            "gpu_name": short_gpu,
            "compute_cap": cap_str,
            "precision": "float32",
            "is_fallback": True,
            "notice": f"{short_gpu} | Manual float32"
        }
        return torch.float32, info
    elif pref == "Force float16":
        info = {
            "device": "cuda",
            "gpu_name": short_gpu,
            "compute_cap": cap_str,
            "precision": "float16",
            "is_fallback": False,
            "notice": f"{short_gpu} | Manual float16"
        }
        return torch.float16, info
    elif pref == "Force bfloat16":
        if bf16_ok:
            info = {
                "device": "cuda",
                "gpu_name": short_gpu,
                "compute_cap": cap_str,
                "precision": "bfloat16",
                "is_fallback": False,
                "notice": f"{short_gpu} | bfloat16 (Native)"
            }
            return torch.bfloat16, info
        fallback_dt = torch.float32 if (is_gtx_16 or major < 7) else torch.float16
        fb_name = "float32" if fallback_dt == torch.float32 else "float16"
        info = {
            "device": "cuda",
            "gpu_name": short_gpu,
            "compute_cap": cap_str,
            "precision": fb_name,
            "is_fallback": True,
            "notice": f"FALLBACK: {fb_name} ({short_gpu} SM {cap_str} lacks bfloat16)"
        }
        return fallback_dt, info

    if bf16_ok:
        info = {
            "device": "cuda",
            "gpu_name": short_gpu,
            "compute_cap": cap_str,
            "precision": "bfloat16",
            "is_fallback": False,
            "notice": f"{short_gpu} | bfloat16 (Native)"
        }
        return torch.bfloat16, info
    elif is_gtx_16 or major < 7:
        reason = "GTX 16-series FP16 unstable" if is_gtx_16 else f"SM {cap_str} legacy GPU"
        info = {
            "device": "cuda",
            "gpu_name": short_gpu,
            "compute_cap": cap_str,
            "precision": "float32",
            "is_fallback": True,
            "notice": f"FALLBACK: float32 ({short_gpu} - {reason})"
        }
        return torch.float32, info
    else:
        info = {
            "device": "cuda",
            "gpu_name": short_gpu,
            "compute_cap": cap_str,
            "precision": "float16",
            "is_fallback": True,
            "notice": f"FALLBACK: float16 ({short_gpu} SM {cap_str} lacks bfloat16)"
        }
        return torch.float16, info


def write_gpu_info(queue_dir, info):
    global GPU_INFO_CACHE
    GPU_INFO_CACHE = info
    if not queue_dir:
        return
    try:
        atomic_write(os.path.join(queue_dir, "gpu_info.json"), json.dumps(info))
    except Exception:
        pass


def get_rembg_session(model_name, status_path):
    if model_name not in REMBG_SESSIONS:
        if REMBG_SESSIONS:
            REMBG_SESSIONS.clear()
            trim_process_memory()
        write_status(status_path, f"Loading BG model ({model_name})...")
        from rembg import new_session
        REMBG_SESSIONS[model_name] = new_session(model_name)
    return REMBG_SESSIONS[model_name]


def remove_bg_ai_fast(img, model_name, status_path):
    from PIL import Image
    try:
        from rembg import remove
        session = get_rembg_session(model_name, status_path)
        write_status(status_path, f"Removing background ({model_name})...")
        rgb = img.convert("RGB")
        orig_w, orig_h = rgb.size
        mask_size = 512 if model_name == "silueta" else 384
        mask_size = min(mask_size, max(orig_w, orig_h))
        small = rgb.resize((mask_size, mask_size), Image.Resampling.BILINEAR)
        mask_small = remove(small, session=session, only_mask=True)
        if mask_small.mode != "L":
            mask_small = mask_small.convert("L")
        mask_full = mask_small.resize((orig_w, orig_h), Image.Resampling.BILINEAR)
        r, g, b = rgb.split()
        return Image.merge("RGBA", (r, g, b, mask_full))
    except ImportError:
        write_status(status_path, "rembg not installed; using instant flood-fill BG removal...")
        return remove_bg_floodfill(img)


def remove_bg_floodfill(img, tolerance=38):
    import numpy as np
    from PIL import Image

    arr = np.asarray(img.convert("RGBA"), dtype=np.uint8).copy()
    h, w = arr.shape[:2]
    corners = np.array([arr[0, 0, :3], arr[0, w - 1, :3], arr[h - 1, 0, :3], arr[h - 1, w - 1, :3]], dtype=np.int32)
    bg = corners.mean(axis=0).astype(np.int32)

    rgb_i32 = arr[..., :3].astype(np.int32)
    bg_cand = np.sum(np.abs(rgb_i32 - bg[None, None, :]), axis=-1) <= (tolerance * 3)

    # Fast C-speed connected-component labeling via scipy.ndimage (~8ms on 1024x1024 vs ~2500ms in pure Python)
    try:
        from scipy import ndimage
        labeled, num = ndimage.label(bg_cand)
        if num > 0:
            border_labels = np.unique(np.concatenate([
                labeled[0, :], labeled[h - 1, :], labeled[:, 0], labeled[:, w - 1]
            ]))
            border_labels = border_labels[border_labels > 0]
            if len(border_labels) > 0:
                bg_mask = np.isin(labeled, border_labels)
                arr[bg_mask] = (0, 0, 0, 0)
        return Image.fromarray(arr, mode="RGBA")
    except Exception:
        pass

    # Vectorized NumPy fallback if scipy is not installed
    visited = np.zeros((h, w), dtype=bool)
    frontier = np.zeros((h, w), dtype=bool)
    frontier[0, :] = bg_cand[0, :]
    frontier[h - 1, :] = bg_cand[h - 1, :]
    frontier[:, 0] |= bg_cand[:, 0]
    frontier[:, w - 1] |= bg_cand[:, w - 1]
    visited |= frontier
    while np.any(frontier):
        nxt = np.zeros_like(frontier)
        nxt[1:, :] |= frontier[:-1, :]
        nxt[:-1, :] |= frontier[1:, :]
        nxt[:, 1:] |= frontier[:, :-1]
        nxt[:, :-1] |= frontier[:, 1:]
        frontier = nxt & bg_cand & (~visited)
        visited |= frontier
    arr[visited] = (0, 0, 0, 0)
    return Image.fromarray(arr, mode="RGBA")


# ==================== PIXELIZER & PERCEPTUAL CIELAB PALETTE ENGINE ====================

def rgb_to_lab_np(rgb_u8):
    import numpy as np

    rgb = np.asarray(rgb_u8, dtype=np.float32) / 255.0
    linear = np.where(rgb <= 0.04045, rgb / 12.92, np.power(np.maximum((rgb + 0.055) / 1.055, 0.0), 2.4))
    r, g, b = linear[..., 0], linear[..., 1], linear[..., 2]
    x = (r * 0.4124564 + g * 0.3575761 + b * 0.1804375) / 0.95047
    y = (r * 0.2126729 + g * 0.7151522 + b * 0.0721750) / 1.00000
    z = (r * 0.0193339 + g * 0.1191920 + b * 0.9503041) / 1.08883

    eps = 0.008856
    kappa = 903.3
    fx = np.where(x > eps, np.cbrt(np.maximum(x, 0.0)), (kappa * x + 16.0) / 116.0)
    fy = np.where(y > eps, np.cbrt(np.maximum(y, 0.0)), (kappa * y + 16.0) / 116.0)
    fz = np.where(z > eps, np.cbrt(np.maximum(z, 0.0)), (kappa * z + 16.0) / 116.0)

    L = 116.0 * fy - 16.0
    a = 500.0 * (fx - fy)
    b_ch = 200.0 * (fy - fz)
    return np.stack([L, a, b_ch], axis=-1)


def detect_grid_phase(rgb_arr, alpha_arr, target_size, alpha_cutoff=128):
    import numpy as np

    h, w = rgb_arr.shape[:2]
    period_x = max(2, int(round(w / float(target_size))))
    period_y = max(2, int(round(h / float(target_size))))

    lum = 0.299 * rgb_arr[..., 0] + 0.587 * rgb_arr[..., 1] + 0.114 * rgb_arr[..., 2]
    vis = (alpha_arr >= float(alpha_cutoff)).astype(np.float32)

    gx = np.abs(lum[:, 1:] - lum[:, :-1]) * (vis[:, 1:] * vis[:, :-1])
    gy = np.abs(lum[1:, :] - lum[:-1, :]) * (vis[1:, :] * vis[:-1, :])

    proj_x = np.sum(gx, axis=0)
    proj_y = np.sum(gy, axis=1)

    best_dx, best_sx = 0, -1.0
    xs = np.arange(len(proj_x))
    for dx in range(period_x):
        score = float(np.sum(proj_x[(xs - dx) % period_x == 0]))
        if score > best_sx:
            best_sx = score
            best_dx = dx

    best_dy, best_sy = 0, -1.0
    ys = np.arange(len(proj_y))
    for dy in range(period_y):
        score = float(np.sum(proj_y[(ys - dy) % period_y == 0]))
        if score > best_sy:
            best_sy = score
            best_dy = dy

    return best_dx, best_dy


def k_centroid_downscale(rgba_img, target_size, alpha_cutoff=128, auto_phase=True):
    import numpy as np
    from PIL import Image

    rgba = rgba_img.convert("RGBA")
    src_w = rgba.size[0]
    if target_size >= src_w:
        return rgba

    scale = min(6, max(2, src_w // target_size))
    if target_size * scale > 512:
        scale = max(2, 512 // target_size)
    work_size = target_size * scale

    if auto_phase and src_w >= target_size * 2:
        probe_size = min(src_w, max(work_size, 256))
        probe = rgba.resize((probe_size, probe_size), Image.Resampling.BILINEAR) if src_w != probe_size else rgba
        p_arr = np.asarray(probe, dtype=np.float32)
        dx, dy = detect_grid_phase(p_arr[..., :3], p_arr[..., 3], target_size, alpha_cutoff=alpha_cutoff)
        if dx > 0 or dy > 0:
            cropped = probe.crop((dx, dy, probe_size, probe_size))
            work = cropped.resize((work_size, work_size), Image.Resampling.BILINEAR)
        else:
            work = probe.resize((work_size, work_size), Image.Resampling.BILINEAR) if probe_size != work_size else probe
    else:
        work = rgba.resize((work_size, work_size), Image.Resampling.BILINEAR) if src_w != work_size else rgba

    arr = np.asarray(work, dtype=np.float32)
    n_sub = scale * scale

    rgb = arr[..., :3].reshape(target_size, scale, target_size, scale, 3)
    rgb = rgb.transpose(0, 2, 1, 3, 4).reshape(target_size, target_size, n_sub, 3)

    alpha = arr[..., 3].reshape(target_size, scale, target_size, scale)
    alpha = alpha.transpose(0, 2, 1, 3).reshape(target_size, target_size, n_sub)

    a_out = np.median(alpha, axis=2)
    vis = alpha >= float(alpha_cutoff)
    vis_cnt = np.sum(vis, axis=2)

    lum = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    lum_min_src = np.where(vis, lum, 999.0)
    lum_max_src = np.where(vis, lum, -999.0)

    min_idx = np.argmin(lum_min_src, axis=2)
    max_idx = np.argmax(lum_max_src, axis=2)
    gy, gx = np.meshgrid(np.arange(target_size), np.arange(target_size), indexing="ij")

    c0 = rgb[gy, gx, min_idx].copy()
    c1 = rgb[gy, gx, max_idx].copy()

    for _ in range(5):
        d0 = np.sum((rgb - c0[:, :, None, :]) ** 2, axis=-1)
        d1 = np.sum((rgb - c1[:, :, None, :]) ** 2, axis=-1)
        m0 = vis & (d0 <= d1)
        m1 = vis & (~m0)

        n0 = np.sum(m0, axis=2, keepdims=True).astype(np.float32)
        n1 = np.sum(m1, axis=2, keepdims=True).astype(np.float32)

        sum0 = np.sum(rgb * m0[..., None], axis=2)
        sum1 = np.sum(rgb * m1[..., None], axis=2)

        c0 = np.where(n0 > 0, sum0 / np.maximum(n0, 1.0), c0)
        c1 = np.where(n1 > 0, sum1 / np.maximum(n1, 1.0), c1)

    d0 = np.sum((rgb - c0[:, :, None, :]) ** 2, axis=-1)
    d1 = np.sum((rgb - c1[:, :, None, :]) ** 2, axis=-1)
    m0 = vis & (d0 <= d1)
    m1 = vis & (~m0)
    n0 = np.sum(m0, axis=2)
    n1 = np.sum(m1, axis=2)

    out_rgb = np.where((n0 >= n1)[..., None], c0, c1)

    c0_lum = 0.299 * c0[..., 0] + 0.587 * c0[..., 1] + 0.114 * c0[..., 2]
    c1_lum = 0.299 * c1[..., 0] + 0.587 * c1[..., 1] + 0.114 * c1[..., 2]
    dark_ratio = n0 / np.maximum(vis_cnt, 1).astype(np.float32)
    keep_ink = (vis_cnt > 0) & (c0_lum < 75.0) & (c1_lum > 135.0) & (dark_ratio >= 0.28)
    out_rgb[keep_ink] = c0[keep_ink]

    out_rgba = np.dstack([
        np.clip(out_rgb, 0, 255).astype(np.uint8),
        np.clip(a_out, 0, 255).astype(np.uint8)
    ])
    return Image.fromarray(out_rgba, mode="RGBA")


def crisp_grid_snap(rgba_img, target_size, alpha_cutoff=128):
    import numpy as np
    from PIL import Image

    rgba = rgba_img.convert("RGBA")
    src_w = rgba.size[0]
    if target_size >= src_w:
        return rgba

    scale = min(8, max(2, src_w // target_size))
    if target_size * scale > 512:
        scale = max(2, 512 // target_size)
    work_size = target_size * scale

    work = rgba.resize((work_size, work_size), Image.Resampling.BILINEAR) if src_w != work_size else rgba
    arr = np.asarray(work, dtype=np.float32)

    rgb = arr[..., :3].reshape(target_size, scale, target_size, scale, 3)
    rgb = rgb.transpose(0, 2, 1, 3, 4).reshape(target_size, target_size, scale * scale, 3)

    alpha = arr[..., 3].reshape(target_size, scale, target_size, scale)
    alpha = alpha.transpose(0, 2, 1, 3).reshape(target_size, target_size, scale * scale)

    a_out = np.median(alpha, axis=2)
    vis = alpha >= float(alpha_cutoff)
    vis_cnt = np.sum(vis, axis=2)

    center_idx = (scale * scale) // 2
    center_rgb = rgb[:, :, center_idx, :]
    center_vis = vis[:, :, center_idx]

    vis_f = vis[..., None].astype(np.float32)
    safe_cnt = np.maximum(vis_cnt, 1)[..., None].astype(np.float32)
    opaque_mean = np.sum(rgb * vis_f, axis=2) / safe_cnt

    out_rgb = np.where(center_vis[..., None], center_rgb, opaque_mean)

    lum = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    lum_vis = np.where(vis, lum, 999.0)
    min_idx = np.argmin(lum_vis, axis=2)
    gy, gx = np.meshgrid(np.arange(target_size), np.arange(target_size), indexing="ij")
    darkest_rgb = rgb[gy, gx, min_idx]
    darkest_lum = lum_vis[gy, gx, min_idx]

    center_lum = 0.299 * out_rgb[..., 0] + 0.587 * out_rgb[..., 1] + 0.114 * out_rgb[..., 2]
    near_dark_cnt = np.sum(vis & (lum <= (darkest_lum[..., None] + 40.0)), axis=2)
    dark_ratio = near_dark_cnt / np.maximum(vis_cnt, 1)

    ink_mask = (vis_cnt > 0) & (darkest_lum < 75.0) & (center_lum > 130.0) & (dark_ratio >= 0.28)
    out_rgb[ink_mask] = darkest_rgb[ink_mask]

    out_rgba = np.dstack([
        np.clip(out_rgb, 0, 255).astype(np.uint8),
        np.clip(a_out, 0, 255).astype(np.uint8)
    ])
    return Image.fromarray(out_rgba, mode="RGBA")


def pixeloe_contrast_downscale(rgba_img, target_size, alpha_cutoff=128):
    import numpy as np
    from PIL import Image, ImageFilter

    rgba = rgba_img.convert("RGBA")
    src_w = rgba.size[0]
    if target_size >= src_w:
        return rgba

    scale = 4 if target_size <= 128 else 2
    work_size = min(src_w, target_size * scale)
    scale = max(1, work_size // target_size)
    work_size = target_size * scale

    rgb_work = rgba.convert("RGB").resize((work_size, work_size), Image.Resampling.BILINEAR)
    alpha_work = rgba.split()[3].resize((work_size, work_size), Image.Resampling.BILINEAR)
    a_work_np = np.asarray(alpha_work, dtype=np.float32)

    if scale >= 2:
        patch = 3
        gray = rgb_work.convert("L")
        g_min = np.asarray(gray.filter(ImageFilter.MinFilter(patch)), dtype=np.float32) / 255.0
        g_max = np.asarray(gray.filter(ImageFilter.MaxFilter(patch)), dtype=np.float32) / 255.0
        g_med = np.asarray(gray.filter(ImageFilter.MedianFilter(patch)), dtype=np.float32) / 255.0

        bright_dist = np.maximum(0.0, g_max - g_med)
        dark_dist = np.maximum(0.0, g_med - g_min)
        denom = bright_dist + dark_dist + 1e-5
        w_bright = np.clip((bright_dist / denom) * (1.0 - g_med * 0.35), 0.0, 1.0)[..., None]

        eroded = np.asarray(rgb_work.filter(ImageFilter.MinFilter(patch)), dtype=np.float32)
        dilated = np.asarray(rgb_work.filter(ImageFilter.MaxFilter(patch)), dtype=np.float32)
        orig = np.asarray(rgb_work, dtype=np.float32)

        contrast_strength = np.clip((g_max - g_min) * 1.2, 0.0, 1.0)[..., None]
        expanded = eroded * (1.0 - w_bright) + dilated * w_bright
        blended = orig * (1.0 - contrast_strength * 0.45) + expanded * (contrast_strength * 0.45)
        opaque_mask = (a_work_np >= float(alpha_cutoff))[..., None]
        rgb_arr = np.clip(np.where(opaque_mask, blended, orig), 0, 255)
    else:
        rgb_arr = np.asarray(rgb_work, dtype=np.float32)

    if scale == 1:
        out_rgba = np.dstack([rgb_arr.astype(np.uint8), np.clip(a_work_np, 0, 255).astype(np.uint8)])
        return Image.fromarray(out_rgba, mode="RGBA")

    arr = rgb_arr.reshape(target_size, scale, target_size, scale, 3)
    arr = arr.transpose(0, 2, 1, 3, 4).reshape(target_size, target_size, scale * scale, 3)

    a_arr = a_work_np.reshape(target_size, scale, target_size, scale)
    a_arr = a_arr.transpose(0, 2, 1, 3).reshape(target_size, target_size, scale * scale)
    a_out = np.median(a_arr, axis=2)

    lum = 0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]
    vis = a_arr >= float(alpha_cutoff)
    vis_count = np.sum(vis, axis=2)

    lum_med = np.median(lum, axis=2)
    lum_mean = np.mean(lum, axis=2)

    lum_for_min = np.where(vis, lum, 999.0)
    lum_for_max = np.where(vis, lum, -999.0)
    lum_min_idx = np.argmin(lum_for_min, axis=2)
    lum_max_idx = np.argmax(lum_for_max, axis=2)

    vis_f = vis[..., None].astype(np.float32)
    safe_cnt = np.maximum(vis_count, 1)[..., None].astype(np.float32)
    opaque_mean_rgb = np.sum(arr * vis_f, axis=2) / safe_cnt
    med_rgb = np.where((vis_count > 0)[..., None], opaque_mean_rgb, np.median(arr, axis=2))

    gy, gx = np.meshgrid(np.arange(target_size), np.arange(target_size), indexing="ij")
    dark_rgb = arr[gy, gx, lum_min_idx]
    bright_rgb = arr[gy, gx, lum_max_idx]

    skew = lum_mean - lum_med
    has_vis = vis_count > 0
    out_rgb = med_rgb.copy()
    out_rgb[has_vis & (skew < -10.0)] = dark_rgb[has_vis & (skew < -10.0)]
    out_rgb[has_vis & (skew > 12.0)] = bright_rgb[has_vis & (skew > 12.0)]

    out_rgba = np.dstack([
        np.clip(out_rgb, 0, 255).astype(np.uint8),
        np.clip(a_out, 0, 255).astype(np.uint8)
    ])
    return Image.fromarray(out_rgba, mode="RGBA")


def map_to_palette_lab(rgba_img, palette_rgb, dither_mode="None (Clean)", alpha_cutoff=128):
    import numpy as np
    from PIL import Image

    rgba = rgba_img.convert("RGBA")
    arr = np.asarray(rgba, dtype=np.uint8).copy()
    h, w = arr.shape[:2]
    vis = arr[..., 3] >= int(alpha_cutoff)
    if not np.any(vis) or not palette_rgb:
        return rgba

    pal = np.asarray(palette_rgb, dtype=np.uint8).reshape(-1, 3)
    pal_lab = rgb_to_lab_np(pal)

    img_lab = rgb_to_lab_np(arr[..., :3])

    if dither_mode == "Ordered Bayer 2x2 (Subtle)":
        bayer = np.array([[-0.375, 0.125], [0.375, -0.125]], dtype=np.float32)
        tiled = np.tile(bayer, ((h + 1) // 2, (w + 1) // 2))[:h, :w]
        img_lab[..., 0] = np.clip(img_lab[..., 0] + tiled * 9.0, 0.0, 100.0)

    vis_lab = img_lab[vis]
    m = len(vis_lab)
    nearest_all = np.empty(m, dtype=np.int32)
    chunk = 4096
    for start in range(0, m, chunk):
        end = min(start + chunk, m)
        diff = vis_lab[start:end, None, :] - pal_lab[None, :, :]
        nearest_all[start:end] = np.argmin(np.sum(diff * diff, axis=-1), axis=-1)

    arr[vis, :3] = pal[nearest_all]
    return Image.fromarray(arr, mode="RGBA")


def quantize_lab_kmeans(rgba_img, num_colors, dither_mode="None (Clean)", alpha_cutoff=128):
    import numpy as np

    rgba = rgba_img.convert("RGBA")
    arr = np.asarray(rgba, dtype=np.uint8)
    vis = arr[..., 3] >= int(alpha_cutoff)
    if not np.any(vis) or num_colors < 2:
        return rgba

    vis_rgb = arr[vis, :3]
    unique_rgb = np.unique(vis_rgb, axis=0)
    if len(unique_rgb) <= num_colors:
        return rgba

    vis_lab = rgb_to_lab_np(vis_rgb)
    rng = np.random.default_rng(42)
    m = len(vis_lab)
    sample_lab = vis_lab[rng.choice(m, size=min(m, 4096), replace=False)] if m > 4096 else vis_lab

    centers = np.empty((num_colors, 3), dtype=np.float32)
    centers[0] = sample_lab[int(np.argmin(sample_lab[:, 0]))]
    min_d2 = np.sum((sample_lab - centers[0]) ** 2, axis=-1)
    for k in range(1, num_colors):
        idx = int(np.argmax(min_d2))
        centers[k] = sample_lab[idx]
        d2 = np.sum((sample_lab - centers[k]) ** 2, axis=-1)
        min_d2 = np.minimum(min_d2, d2)

    for _ in range(12):
        diff = sample_lab[:, None, :] - centers[None, :, :]
        labels = np.argmin(np.sum(diff * diff, axis=-1), axis=-1)
        counts = np.bincount(labels, minlength=num_colors).astype(np.float32)
        non_empty = counts > 0
        new_centers = centers.copy()
        if np.any(non_empty):
            s0 = np.bincount(labels, weights=sample_lab[:, 0], minlength=num_colors)
            s1 = np.bincount(labels, weights=sample_lab[:, 1], minlength=num_colors)
            s2 = np.bincount(labels, weights=sample_lab[:, 2], minlength=num_colors)
            stacked = np.stack([s0, s1, s2], axis=-1).astype(np.float32)
            new_centers[non_empty] = stacked[non_empty] / counts[non_empty, None]
        if np.allclose(centers, new_centers, atol=0.05):
            break
        centers = new_centers

    palette_rgb = []
    for k in range(num_colors):
        d2 = np.sum((vis_lab - centers[k]) ** 2, axis=-1)
        palette_rgb.append(vis_rgb[int(np.argmin(d2))].tolist())

    return map_to_palette_lab(rgba, palette_rgb, dither_mode=dither_mode, alpha_cutoff=alpha_cutoff)


def clean_and_polish_sprite(rgba_img, target_size, remove_bg_enabled, add_outline, auto_center, alpha_cutoff=128, outline_rgb=(12, 12, 16)):
    import numpy as np
    from PIL import Image

    arr = np.asarray(rgba_img.convert("RGBA")).copy()

    if remove_bg_enabled:
        alpha = arr[..., 3] >= int(alpha_cutoff)
        arr[..., 3] = np.where(alpha, 255, 0)
        arr[~alpha, :3] = 0

        padded = np.pad(alpha.astype(np.uint8), 1, mode="constant", constant_values=0)
        neighbors = (
            padded[:-2, 1:-1] + padded[2:, 1:-1] +
            padded[1:-1, :-2] + padded[1:-1, 2:]
        )
        stray = alpha & (neighbors == 0)
        arr[stray] = (0, 0, 0, 0)
        alpha = arr[..., 3] > 0

        if auto_center and np.any(alpha):
            ys, xs = np.where(alpha)
            y0, y1 = int(ys.min()), int(ys.max()) + 1
            x0, x1 = int(xs.min()), int(xs.max()) + 1
            cropped = Image.fromarray(arr[y0:y1, x0:x1], mode="RGBA")
            cw, ch = cropped.size
            pad = 2 if target_size >= 32 else 1
            max_dim = max(1, target_size - pad * 2)
            scale = min(max_dim / cw, max_dim / ch)
            if scale < 1.0 or scale > 1.35:
                nw = max(1, int(round(cw * scale)))
                nh = max(1, int(round(ch * scale)))
                cropped = cropped.resize((nw, nh), Image.Resampling.NEAREST)
            canvas = Image.new("RGBA", (target_size, target_size), (0, 0, 0, 0))
            ox = (target_size - cropped.size[0]) // 2
            oy = (target_size - cropped.size[1]) // 2
            canvas.paste(cropped, (ox, oy))
            arr = np.asarray(canvas).copy()
            alpha = arr[..., 3] > 0

        if add_outline and np.any(alpha):
            padded = np.pad(alpha.astype(np.uint8), 1, mode="constant", constant_values=0)
            adj = (
                padded[:-2, 1:-1] + padded[2:, 1:-1] +
                padded[1:-1, :-2] + padded[1:-1, 2:]
            ) > 0
            outline_mask = (~alpha) & adj
            arr[outline_mask] = (outline_rgb[0], outline_rgb[1], outline_rgb[2], 255)

    return Image.fromarray(arr, mode="RGBA")


def pick_darkest_color(palette_rgb, fallback=(12, 12, 16)):
    if not palette_rgb:
        return fallback
    darkest = min(palette_rgb, key=lambda c: 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2])
    return (int(darkest[0]), int(darkest[1]), int(darkest[2]))


def postprocess_pixel_art(img, cfg, gen_size, status_path, already_removed_bg=False):
    from PIL import Image, ImageOps

    bg_mode = cfg.get("bg_mode", "Remove BG (Smart AI - silueta)")
    downscale_mode = cfg.get("downscale_mode", "K-Centroid + Auto-Grid (Best)")
    palette_mode = cfg.get("palette_mode", "Auto Quantize (CIELAB)")
    dither_mode = cfg.get("dither_mode", "None (Clean)")
    active_palette = cfg.get("active_palette") or []
    target_size = int(cfg.get("target_size", 64))
    palette_count = int(cfg.get("palette_count", 16))
    alpha_cutoff = int(cfg.get("alpha_cutoff", 128))
    bw_mode = bool(cfg.get("bw_mode", False))
    add_outline = bool(cfg.get("add_outline", False))
    auto_center = bool(cfg.get("auto_center", True))
    remove_bg_enabled = (bg_mode != "Keep Background")

    if not already_removed_bg:
        if bg_mode == "Remove BG (Smart AI - silueta)":
            img = remove_bg_ai_fast(img, "silueta", status_path)
        elif bg_mode == "Remove BG (Fast AI - u2netp)":
            img = remove_bg_ai_fast(img, "u2netp", status_path)
        elif bg_mode == "Remove BG (Instant Flood-Fill)":
            write_status(status_path, "Removing background (instant flood-fill)...")
            img = remove_bg_floodfill(img)
        else:
            img = img.convert("RGBA")
    else:
        img = img.convert("RGBA")

    write_status(status_path, f"Pixelizing ({downscale_mode}) -> {target_size}x{target_size}...")
    if target_size < gen_size:
        if downscale_mode == "K-Centroid + Auto-Grid (Best)":
            try:
                img = k_centroid_downscale(img, target_size, alpha_cutoff=alpha_cutoff, auto_phase=True)
            except ImportError:
                img = img.resize((target_size, target_size), Image.Resampling.BOX)
        elif downscale_mode == "Crisp Grid Snap":
            try:
                img = crisp_grid_snap(img, target_size, alpha_cutoff=alpha_cutoff)
            except ImportError:
                img = img.resize((target_size, target_size), Image.Resampling.BOX)
        elif downscale_mode == "Contrast-Aware (PixelOE)":
            try:
                img = pixeloe_contrast_downscale(img, target_size, alpha_cutoff=alpha_cutoff)
            except ImportError:
                img = img.resize((target_size, target_size), Image.Resampling.BOX)
        elif downscale_mode == "Nearest Neighbor":
            img = img.resize((target_size, target_size), Image.Resampling.NEAREST)
        else:
            img = img.resize((target_size, target_size), Image.Resampling.BOX)

    if bw_mode:
        r, g, b, a = img.split()
        gray = ImageOps.autocontrast(ImageOps.grayscale(Image.merge("RGB", (r, g, b))), cutoff=3)
        img = Image.merge("RGBA", (gray, gray, gray, a))

    outline_rgb = (12, 12, 16)
    try:
        if palette_mode == "Active Aseprite Palette (CIELAB)" and len(active_palette) >= 2:
            write_status(status_path, f"Locking to Active Aseprite Palette ({len(active_palette)} colors, CIELAB)...")
            img = map_to_palette_lab(img, active_palette, dither_mode=dither_mode, alpha_cutoff=alpha_cutoff)
            outline_rgb = pick_darkest_color(active_palette, outline_rgb)
        elif palette_mode in BUILTIN_PALETTES:
            pal = BUILTIN_PALETTES[palette_mode]
            write_status(status_path, f"Locking to {palette_mode} (CIELAB)...")
            img = map_to_palette_lab(img, pal, dither_mode=dither_mode, alpha_cutoff=alpha_cutoff)
            outline_rgb = pick_darkest_color(pal, outline_rgb)
        else:
            if palette_count >= 2:
                write_status(status_path, f"Quantizing to {palette_count} colors (CIELAB K-Means)...")
                img = quantize_lab_kmeans(img, palette_count, dither_mode=dither_mode, alpha_cutoff=alpha_cutoff)
    except ImportError:
        pass

    try:
        img = clean_and_polish_sprite(
            img, target_size, remove_bg_enabled, add_outline, auto_center,
            alpha_cutoff=alpha_cutoff, outline_rgb=outline_rgb
        )
    except ImportError:
        pass

    return img


def run_retro_diffusion_cloud(cfg, out_path, status_path):
    api_key = (cfg.get("rd_api_key") or "").strip()
    if not api_key:
        raise ValueError(
            "Retro Diffusion API key is empty.\n"
            "Go to the 'Cloud & Setup' tab and paste your key from retrodiffusion.ai/app/devtools (starts with rdpk-)."
        )

    write_status(status_path, "Sending request to Retro Diffusion Cloud...")
    size = int(cfg.get("target_size", 64))
    remove_bg_flag = cfg.get("bg_mode", "Remove BG (Smart AI - silueta)") != "Keep Background"

    payload = {
        "prompt": cfg.get("prompt", ""),
        "prompt_style": cfg.get("rd_style", "rd_fast__default"),
        "width": size,
        "height": size,
        "num_images": 1,
        "remove_bg": remove_bg_flag
    }
    seed = int(cfg.get("seed", -1))
    if seed >= 0:
        payload["seed"] = seed

    headers = {
        "X-RD-Token": api_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": f"Aseprite-LocalSprite/{WORKER_VERSION}"
    }

    req = urllib.request.Request(
        "https://api.retrodiffusion.ai/v2/inferences",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST"
    )

    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            res_data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Retro Diffusion API Error ({e.code}):\n{body}")

    result_obj = res_data
    task_id = res_data.get("task_id") or res_data.get("id")
    if task_id and "base64_images" not in res_data:
        poll_url = f"https://api.retrodiffusion.ai/v2/inferences/tasks/{task_id}"
        for _ in range(90):
            time.sleep(2)
            poll_req = urllib.request.Request(poll_url, headers=headers, method="GET")
            try:
                with urllib.request.urlopen(poll_req, timeout=30) as presp:
                    task = json.loads(presp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", errors="replace")
                raise RuntimeError(f"Retro Diffusion Poll Error ({e.code}):\n{body}")

            status = task.get("status", "")
            write_status(status_path, f"Retro Diffusion Cloud: {status}...")
            if status in ("queued", "pending", "running"):
                continue
            elif status == "succeeded":
                result_obj = task.get("result") or task
                break
            else:
                err_detail = task.get("error") or json.dumps(task)
                raise RuntimeError(f"Retro Diffusion task failed:\n{err_detail}")
        else:
            raise TimeoutError("Retro Diffusion generation timed out after 3 minutes.")

    images = result_obj.get("base64_images") or []
    if not images:
        raise RuntimeError(f"No image returned by Retro Diffusion:\n{json.dumps(result_obj)}")

    write_status(status_path, "Saving sprite...")
    img_bytes = base64.b64decode(images[0])
    with open(out_path, "wb") as f:
        f.write(img_bytes)

    palette_mode = cfg.get("palette_mode", "Auto Quantize (CIELAB)")
    needs_post = (
        cfg.get("bw_mode", False)
        or cfg.get("add_outline", False)
        or palette_mode != "Auto Quantize (CIELAB)"
        or int(cfg.get("palette_count", 0)) >= 2
    )
    if needs_post:
        try:
            from PIL import Image
            img = Image.open(out_path)
            img = postprocess_pixel_art(img, cfg, size, status_path, already_removed_bg=True)
            img.save(out_path)
        except ImportError:
            pass


def get_or_load_pipeline(cfg, status_path, queue_dir):
    import torch
    from diffusers import (
        DiffusionPipeline,
        StableDiffusionXLPipeline,
        StableDiffusionPipeline,
        DPMSolverMultistepScheduler,
        DPMSolverSinglestepScheduler,
        EulerAncestralDiscreteScheduler,
        LCMScheduler,
    )

    model_mode = normalize_model_mode(cfg.get("model_mode"))
    model_path = (cfg.get("model_path") or "").strip()
    lora_path = (cfg.get("lora_path") or "").strip()
    models_dir = (cfg.get("models_dir") or "").strip()
    loras_dir = (cfg.get("loras_dir") or "").strip()
    legacy_models_dir = (cfg.get("legacy_models_dir") or "").strip()
    legacy_loras_dir = (cfg.get("legacy_loras_dir") or "").strip()
    lora_scale = float(cfg.get("lora_scale", 1.15))
    speed_preset = cfg.get("speed_preset", "High Quality (25 steps - Best)")
    precision_pref = cfg.get("precision_mode", "Auto (Safe Fallback)")

    resolved_model = model_path
    resolved_lora = lora_path

    if model_mode in ("Local SDXL", "Local SD 1.5"):
        if not resolved_model:
            search_dirs = [d for d in (models_dir, legacy_models_dir) if d]
            if model_mode == "Local SDXL":
                for d in search_dirs:
                    ds_light = os.path.join(d, "DreamShaperXL_Lightning-SFW.safetensors")
                    if os.path.isfile(ds_light):
                        resolved_model = ds_light
                        break
                if not resolved_model:
                    for d in search_dirs:
                        default_sdxl = os.path.join(d, "sd_xl_base_1.0.safetensors")
                        if os.path.isfile(default_sdxl):
                            resolved_model = default_sdxl
                            break
                if not resolved_model:
                    for d in search_dirs:
                        found = find_first_file(d)
                        if found:
                            resolved_model = found
                            break
            else:
                for d in search_dirs:
                    found = find_first_file(d)
                    if found:
                        resolved_model = found
                        break
        if not resolved_model or not os.path.isfile(resolved_model):
            raise FileNotFoundError(
                "No local model file found.\n"
                "Open 'Cloud & Setup' and click '2. Download Free Models', "
                "or select a .safetensors model in the 'Models' tab."
            )

        ckpt_arch = detect_checkpoint_arch(resolved_model)
        if ckpt_arch == "FLUX_OR_SD3":
            raise ValueError(
                f"Unsupported model architecture: '{os.path.basename(resolved_model)}' is a Flux/SD3 model.\n"
                "This extension currently supports SDXL and SD 1.5 checkpoints."
            )
        elif ckpt_arch == "SDXL" and model_mode != "Local SDXL":
            write_status(status_path, f"Auto-detected SDXL checkpoint ({os.path.basename(resolved_model)})...")
            model_mode = "Local SDXL"
        elif ckpt_arch == "SD15" and model_mode != "Local SD 1.5":
            write_status(status_path, f"Auto-detected SD 1.5 checkpoint ({os.path.basename(resolved_model)})...")
            model_mode = "Local SD 1.5"

        gen_size = 1024 if model_mode == "Local SDXL" else 512
        base_arch = "SDXL" if model_mode == "Local SDXL" else "SD15"
    else:
        resolved_model = "stabilityai/stable-diffusion-xl-base-1.0"
        gen_size = 1024
        base_arch = "SDXL"

    is_lightning = is_lightning_checkpoint(resolved_model) or ("Lightning" in speed_preset)
    # Never stack LCM-LoRA on top of a Lightning distilled model
    use_lcm = (not is_lightning) and ("Turbo" in speed_preset or "LCM" in speed_preset) and (base_arch == "SDXL")

    if resolved_lora and lora_scale > 0.0:
        if not os.path.isfile(resolved_lora):
            raise FileNotFoundError(f"LoRA file not found:\n{resolved_lora}")
        lora_arch = detect_lora_arch(resolved_lora)
        if lora_arch == "FLUX_OR_SD3":
            raise ValueError(
                f"Incompatible LoRA: '{os.path.basename(resolved_lora)}' is for Flux/SD3.\n"
                f"Your selected base model is {base_arch}. Choose a matching {base_arch} LoRA or set Style LoRA to (None)."
            )
        elif lora_arch in ("SDXL", "SD15") and lora_arch != base_arch:
            raise ValueError(
                f"LoRA / Model Mismatch: '{os.path.basename(resolved_lora)}' is an {lora_arch} LoRA, "
                f"but your base model ('{os.path.basename(resolved_model)}') is {base_arch}.\n"
                f"Fix: Go to the 'Models' tab and pick a {base_arch} LoRA, set Style LoRA to (None), or switch your base model to {lora_arch}."
            )

    dtype, gpu_info = detect_gpu_precision(precision_pref)
    write_gpu_info(queue_dir, gpu_info)

    mem_policy = get_memory_policy(cfg.get("memory_mode"))
    seq_offload = bool(mem_policy["sequential_offload"])

    prec_label = gpu_info["precision"]
    base_key = (model_mode, resolved_model, prec_label, gpu_info["device"], seq_offload)
    if PIPE_CACHE["base_key"] != base_key or PIPE_CACHE["pipe"] is None:
        if PIPE_CACHE["pipe"] is not None:
            unload_pipeline_only()

        def _load_single_file(cls, path, **kw):
            try:
                return cls.from_single_file(path, low_cpu_mem_usage=True, **kw)
            except TypeError:
                return cls.from_single_file(path, **kw)

        if model_mode == "Auto Online SDXL":
            write_status(status_path, f"Loading SDXL Base 1.0 ({prec_label})...")
            load_kwargs = {"torch_dtype": dtype, "use_safetensors": True, "low_cpu_mem_usage": True}
            if dtype in (torch.float16, torch.bfloat16):
                load_kwargs["variant"] = "fp16"
            pipe = DiffusionPipeline.from_pretrained(resolved_model, **load_kwargs)
        elif model_mode == "Local SDXL":
            write_status(status_path, f"Loading {os.path.basename(resolved_model)} ({prec_label})...")
            pipe = _load_single_file(
                StableDiffusionXLPipeline,
                resolved_model,
                torch_dtype=dtype,
                use_safetensors=resolved_model.lower().endswith(".safetensors"),
            )
        else:
            write_status(status_path, f"Loading {os.path.basename(resolved_model)} ({prec_label})...")
            pipe = _load_single_file(
                StableDiffusionPipeline,
                resolved_model,
                torch_dtype=dtype,
                use_safetensors=resolved_model.lower().endswith(".safetensors"),
                safety_checker=None,
            )

        if hasattr(pipe, "enable_vae_slicing"):
            pipe.enable_vae_slicing()
        if hasattr(pipe, "enable_vae_tiling"):
            pipe.enable_vae_tiling()
        if seq_offload and hasattr(pipe, "enable_attention_slicing"):
            pipe.enable_attention_slicing("auto")

        if gpu_info["device"] == "cuda":
            total_vram_gb = 0.0
            try:
                total_vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)
            except Exception:
                pass
            # If the whole model comfortably fits in GPU VRAM (e.g., SD 1.5 on 8 GB or SDXL on 12 GB+),
            # move weights directly to VRAM so System RAM drops dramatically!
            vram_needed_gb = 11.5 if base_arch == "SDXL" else 5.5
            if (not seq_offload) and total_vram_gb >= vram_needed_gb and dtype != torch.float32:
                try:
                    pipe.to("cuda")
                except RuntimeError:
                    pipe.enable_model_cpu_offload()
            elif seq_offload and hasattr(pipe, "enable_sequential_cpu_offload"):
                pipe.enable_sequential_cpu_offload()
            else:
                pipe.enable_model_cpu_offload()
        else:
            pipe.to("cpu")

        trim_process_memory()
        PIPE_CACHE["pipe"] = pipe
        PIPE_CACHE["base_key"] = base_key
        PIPE_CACHE["gen_size"] = gen_size
        PIPE_CACHE["lora_key"] = None
    else:
        pipe = PIPE_CACHE["pipe"]
        gen_size = PIPE_CACHE["gen_size"]
        write_status(status_path, f"Using warm cached model ({prec_label})...")

    lcm_local = ""
    for d in (loras_dir, legacy_loras_dir):
        if d:
            cand = os.path.join(d, "lcm-lora-sdxl.safetensors")
            if os.path.isfile(cand):
                lcm_local = cand
                break
    lcm_active = False
    lcm_source = ""
    if use_lcm:
        if lcm_local and os.path.isfile(lcm_local):
            lcm_active = True
            lcm_source = lcm_local
        elif model_mode == "Auto Online SDXL":
            lcm_active = True
            lcm_source = "latent-consistency/lcm-lora-sdxl"

    lora_key = (resolved_lora, round(lora_scale, 2), lcm_active, lcm_source)
    if PIPE_CACHE["lora_key"] != lora_key:
        try:
            pipe.unload_lora_weights()
        except Exception:
            pass

        adapter_names = []
        adapter_weights = []

        try:
            if lcm_active:
                write_status(status_path, "Applying 8-Step Turbo LCM-LoRA...")
                if os.path.isfile(lcm_source):
                    pipe.load_lora_weights(os.path.dirname(lcm_source), weight_name=os.path.basename(lcm_source), adapter_name="lcm")
                else:
                    pipe.load_lora_weights(lcm_source, adapter_name="lcm")
                adapter_names.append("lcm")
                adapter_weights.append(1.0)

            if resolved_lora and lora_scale > 0.0:
                write_status(status_path, f"Applying LoRA ({int(lora_scale*100)}%): {os.path.basename(resolved_lora)}...")
                pipe.load_lora_weights(os.path.dirname(resolved_lora), weight_name=os.path.basename(resolved_lora), adapter_name="pixel")
                adapter_names.append("pixel")
                adapter_weights.append(lora_scale)
            elif model_mode == "Auto Online SDXL" and lora_scale > 0.0 and not cfg.get("lora_explicit_none", False):
                write_status(status_path, "Loading Pixel Art XL LoRA...")
                pipe.load_lora_weights("nerijs/pixel-art-xl", weight_name="pixel-art-xl.safetensors", adapter_name="pixel")
                adapter_names.append("pixel")
                adapter_weights.append(lora_scale)

            if adapter_names:
                pipe.set_adapters(adapter_names, adapter_weights=adapter_weights)
        except ValueError as ve:
            msg = str(ve)
            if "target modules" in msg.lower() or "no matching" in msg.lower() or "not found in the base model" in msg.lower():
                lora_name = os.path.basename(resolved_lora) if resolved_lora else "selected LoRA"
                raise ValueError(
                    f"Incompatible LoRA '{lora_name}' for {base_arch} base model (layer mismatch).\n"
                    f"Fix: In the 'Models' tab, set Style LoRA to (None) or select a LoRA trained specifically for {base_arch}."
                ) from ve
            raise

        PIPE_CACHE["lora_key"] = lora_key

    # Pick optimal scheduler for the active model/preset
    if is_lightning:
        # Official DreamShaper XL Lightning scheduler: DPM++ SDE Karras
        pipe.scheduler = DPMSolverSinglestepScheduler.from_config(
            pipe.scheduler.config, use_karras_sigmas=True
        )
    elif lcm_active:
        pipe.scheduler = LCMScheduler.from_config(pipe.scheduler.config)
    elif speed_preset == "Creative (Euler a)":
        pipe.scheduler = EulerAncestralDiscreteScheduler.from_config(pipe.scheduler.config)
    else:
        pipe.scheduler = DPMSolverMultistepScheduler.from_config(pipe.scheduler.config, use_karras_sigmas=True)

    return pipe, gen_size, lcm_active, is_lightning, gpu_info


def run_local_diffusers(cfg, out_path, status_path, queue_dir):
    import torch

    pipe, gen_size, lcm_active, is_lightning, gpu_info = get_or_load_pipeline(cfg, status_path, queue_dir)

    device = gpu_info["device"]
    generator = None
    if int(cfg["seed"]) >= 0:
        generator = torch.Generator(device).manual_seed(int(cfg["seed"]))

    prompt = (cfg.get("prompt") or "").strip()
    neg_prompt = (cfg.get("negative_prompt") or "").strip()

    if cfg.get("smart_prompt", True):
        low_p = prompt.lower()
        if "pixel" not in low_p:
            prompt = "pixel, pixel art, " + prompt
        elif not low_p.startswith("pixel"):
            prompt = "pixel, " + prompt
        if "flat" not in low_p and "simple" not in low_p:
            prompt = prompt + ", simple flat shading, crisp clean outlines, centered full sprite"

    if cfg.get("bg_mode", "Keep Background") != "Keep Background":
        if "background" not in prompt.lower():
            if cfg.get("bw_mode", False):
                prompt = prompt + ", isolated on solid flat light blue background, no drop shadow"
            else:
                prompt = prompt + ", isolated on solid flat light gray background, no drop shadow"
        if "shadow" not in neg_prompt.lower():
            neg_prompt = neg_prompt + ", drop shadow, complex background, scenery, border, frame"

    total_steps = max(4, min(60, int(cfg.get("steps", 25))))
    cfg_scale = float(cfg.get("cfg", 7.0))

    # Protect DreamShaper XL Lightning from burned colors if user left SDXL 25-step/CFG 7 settings
    if is_lightning:
        if total_steps > 10:
            total_steps = 6
        if cfg_scale > 3.0:
            cfg_scale = 2.0
    elif lcm_active and cfg_scale > 3.0:
        cfg_scale = 2.0

    prec_short = gpu_info["precision"]
    if is_lightning:
        mode_tag = f"LIGHTNING SDE | {prec_short}"
    elif lcm_active:
        mode_tag = f"TURBO LCM | {prec_short}"
    else:
        mode_tag = f"DPM++ 2M | {prec_short}"
    write_status(status_path, f"Generating [{mode_tag}] ({total_steps} steps)...")

    def step_callback(pipe_obj, step_idx, timestep, callback_kwargs):
        write_status(status_path, f"Generating [{mode_tag}]: step {step_idx + 1}/{total_steps}...")
        return callback_kwargs

    mem_policy = get_memory_policy(cfg.get("memory_mode"))

    with torch.inference_mode():
        image = pipe(
            prompt=prompt,
            negative_prompt=neg_prompt,
            width=gen_size,
            height=gen_size,
            num_inference_steps=total_steps,
            guidance_scale=cfg_scale,
            generator=generator,
            callback_on_step_end=step_callback
        ).images[0]

    # Drop local reference and free SDXL/SD1.5 weights BEFORE loading ONNX rembg in Low-RAM modes
    del pipe
    if mem_policy["unload_before_rembg"]:
        write_status(status_path, "Freeing model RAM before background cutout...")
        unload_pipeline_only()

    image = postprocess_pixel_art(image, cfg, gen_size, status_path, already_removed_bg=False)
    image.save(out_path)

    if mem_policy["exit_after_job"]:
        unload_all_models()


def process_job(job_path, queue_dir):
    with open(job_path, "r", encoding="utf-8") as f:
        job = json.load(f)

    out_path = job["out_file"]
    err_path = job["err_file"]
    status_path = job["status_file"]
    log_path = job.get("log_file")
    done_path = out_path + ".done"

    for p in (out_path, err_path, done_path):
        if os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass

    t_start = time.time()
    mode = normalize_model_mode(job.get("model_mode"))
    model_bn = os.path.basename(job.get("model_path") or "") or "(auto)"
    lora_bn = "(none)" if job.get("lora_explicit_none") else (os.path.basename(job.get("lora_path") or "") or "(auto)")
    append_worker_log(
        f"[JOB] Start | engine={mode} | model={model_bn} | lora={lora_bn} | "
        f"size={job.get('target_size')}px | steps={job.get('steps')} | cfg={job.get('cfg')} | "
        f"mem={normalize_memory_mode(job.get('memory_mode'))}",
        log_path,
    )

    try:
        job["model_mode"] = mode
        if mode == "Retro Diffusion Cloud":
            run_retro_diffusion_cloud(job, out_path, status_path)
        else:
            run_local_diffusers(job, out_path, status_path, queue_dir)

        atomic_write(done_path, "OK")
        append_worker_log(f"[JOB] Completed in {time.time() - t_start:.1f}s -> {os.path.basename(out_path)}", log_path)
    except Exception as e:
        summary = f"{type(e).__name__}: {str(e).strip()}"
        full_trace = traceback.format_exc()
        atomic_write(err_path, summary + "\n\n--- Full Traceback ---\n" + full_trace)
        append_worker_log(f"[ERROR] {summary}\n{full_trace}", log_path)

    return get_memory_policy(job.get("memory_mode"))


def _win32_force_foreground(hwnd):
    """Restores a minimized window and reliably brings it to the foreground on Windows 10/11."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        import ctypes
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        SW_SHOWNORMAL = 1
        SW_RESTORE = 9

        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        else:
            user32.ShowWindow(hwnd, SW_SHOWNORMAL)

        fg_hwnd = user32.GetForegroundWindow()
        if fg_hwnd == hwnd:
            return

        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)
        cur_tid = kernel32.GetCurrentThreadId()

        attached_fg = False
        attached_tgt = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            if tgt_tid and tgt_tid != cur_tid and tgt_tid != fg_tid:
                attached_tgt = bool(user32.AttachThreadInput(cur_tid, tgt_tid, True))
            user32.BringWindowToTop(hwnd)
            ok = user32.SetForegroundWindow(hwnd)
            if not ok:
                # Minimal Alt-key unlock fallback if Windows Foreground Lock blocks activation
                VK_MENU = 0x12
                KEYEVENTF_KEYUP = 0x0002
                user32.keybd_event(VK_MENU, 0, 0, 0)
                user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
        finally:
            if attached_tgt:
                user32.AttachThreadInput(cur_tid, tgt_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
    except Exception:
        pass


def _win32_enum_windows_by_class(class_name):
    """Returns list of (hwnd, title) for top-level windows matching class_name."""
    results = []
    if sys.platform != "win32":
        return results
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        cls_buf = ctypes.create_unicode_buffer(256)
        title_buf = ctypes.create_unicode_buffer(512)
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd, _lparam):
            if user32.GetClassNameW(hwnd, cls_buf, 256) > 0 and cls_buf.value == class_name:
                tlen = user32.GetWindowTextW(hwnd, title_buf, 512)
                title = title_buf.value[:tlen] if tlen > 0 else ""
                results.append((hwnd, title))
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        pass
    return results


def _win32_open_folder_foreground(target):
    """Opens a folder via ShellExecuteW(SW_SHOWNORMAL) and restores/focuses the Explorer window so it never stays minimized."""
    import ctypes

    target = os.path.abspath(os.path.normpath(target))
    os.makedirs(target, exist_ok=True)
    folder_name = os.path.basename(target.rstrip("\\/")).lower()

    before = _win32_enum_windows_by_class("CabinetWClass")
    before_hwnds = {h for h, _ in before}

    try:
        ctypes.windll.user32.AllowSetForegroundWindow(0xFFFFFFFF)
    except Exception:
        pass

    SW_SHOWNORMAL = 1
    rc = ctypes.windll.shell32.ShellExecuteW(None, "open", target, None, None, SW_SHOWNORMAL)
    if rc <= 32:
        os.startfile(target)

    # Wait briefly for Explorer to create or activate the folder window, then restore & focus it
    deadline = time.time() + 0.75
    matched_existing = None
    while time.time() < deadline:
        time.sleep(0.03)
        current = _win32_enum_windows_by_class("CabinetWClass")
        for hwnd, title in current:
            if hwnd not in before_hwnds:
                _win32_force_foreground(hwnd)
                return
        if folder_name and matched_existing is None:
            for hwnd, title in current:
                t_low = title.lower()
                if t_low == folder_name or t_low.startswith(folder_name + " - ") or t_low.endswith("\\" + folder_name):
                    matched_existing = hwnd
                    break
        if matched_existing is not None and (deadline - time.time()) < 0.50:
            _win32_force_foreground(matched_existing)
            return

    if matched_existing is not None:
        _win32_force_foreground(matched_existing)


def _win32_open_file_foreground(target):
    import ctypes
    import subprocess

    target = os.path.abspath(os.path.normpath(target))
    try:
        ctypes.windll.user32.AllowSetForegroundWindow(0xFFFFFFFF)
    except Exception:
        pass
    SW_SHOWNORMAL = 1
    rc = ctypes.windll.shell32.ShellExecuteW(None, "open", target, None, None, SW_SHOWNORMAL)
    if rc <= 32:
        ext = os.path.splitext(target)[1].lower()
        if ext in (".log", ".txt"):
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = SW_SHOWNORMAL
            subprocess.Popen(["notepad.exe", target], startupinfo=si)
        else:
            os.startfile(target)


def execute_ui_command(cmd_obj):
    """Handles lightweight UI commands (open_folder, open_file, run_bat) via foreground native OS APIs."""
    import subprocess

    action = (cmd_obj.get("action") or "").strip().lower()
    target = os.path.normpath((cmd_obj.get("path") or "").strip())
    if not target:
        return

    if action == "open_folder":
        os.makedirs(target, exist_ok=True)
        if sys.platform == "win32":
            _win32_open_folder_foreground(target)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", target])
        else:
            subprocess.Popen(["xdg-open", target])
    elif action == "open_file":
        if os.path.exists(target):
            if sys.platform == "win32":
                _win32_open_file_foreground(target)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-t", target])
            else:
                subprocess.Popen(["xdg-open", target])
    elif action == "run_bat":
        if os.path.exists(target):
            work_dir = os.path.dirname(target) or None
            if sys.platform == "win32":
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                si.wShowWindow = 1  # SW_SHOWNORMAL
                creation_flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
                subprocess.Popen(["cmd.exe", "/c", target], cwd=work_dir, startupinfo=si, creationflags=creation_flags)
            else:
                subprocess.Popen(["sh", target], cwd=work_dir)


def main():
    if len(sys.argv) < 2:
        sys.exit(1)

    queue_dir = sys.argv[1]
    os.makedirs(queue_dir, exist_ok=True)

    hb_path = os.path.join(queue_dir, "heartbeat.txt")
    ver_path = os.path.join(queue_dir, "worker_version.txt")
    pid_path = os.path.join(queue_dir, "worker_pid.txt")
    stop_path = os.path.join(queue_dir, "stop.flag")

    my_pid = str(os.getpid())

    if os.path.exists(stop_path):
        try:
            os.remove(stop_path)
        except OSError:
            pass

    atomic_write(ver_path, WORKER_VERSION)
    atomic_write(pid_path, my_pid)
    append_worker_log(
        f"[WORKER] Started LocalSprite worker v{WORKER_VERSION} | PID={my_pid} | "
        f"Python={sys.version.split()[0]} | OS={sys.platform}"
    )
    stop_event = threading.Event()
    activity_state = {
        "last_active": time.time(),
        "idle_timeout": IDLE_TIMEOUT_SECONDS,
        "exit_when_idle": False,
    }

    def heartbeat_loop():
        while not stop_event.is_set():
            atomic_write(hb_path, str(int(time.time())))
            stop_event.wait(2.5)

    def command_loop():
        """Lightweight 120ms background command watcher using os.scandir."""
        while not stop_event.is_set():
            try:
                cmds = []
                with os.scandir(queue_dir) as it:
                    for entry in it:
                        if entry.name.startswith("cmd_") and entry.name.endswith(".json"):
                            cmds.append(entry.path)
                cmds.sort()
                for full_cf in cmds:
                    proc_cf = full_cf + ".processing"
                    try:
                        os.replace(full_cf, proc_cf)
                    except OSError:
                        continue
                    try:
                        with open(proc_cf, "r", encoding="utf-8") as fh:
                            cmd_obj = json.load(fh)
                        threading.Thread(target=execute_ui_command, args=(cmd_obj,), daemon=True).start()
                        activity_state["last_active"] = time.time()
                    except Exception:
                        pass
                    finally:
                        try:
                            os.remove(proc_cf)
                        except OSError:
                            pass
            except Exception:
                pass
            stop_event.wait(0.12)

    def probe_gpu_async():
        # Skip importing PyTorch (~500 MB RAM) at startup if gpu_info.json is already cached from an earlier run
        gpu_file = os.path.join(queue_dir, "gpu_info.json")
        if os.path.isfile(gpu_file):
            return
        try:
            _, startup_gpu_info = detect_gpu_precision("Auto (Safe Fallback)")
            write_gpu_info(queue_dir, startup_gpu_info)
            append_worker_log(f"[GPU] {startup_gpu_info.get('notice', 'Detected')}")
        except Exception:
            pass

    hb_thread = threading.Thread(target=heartbeat_loop, daemon=True)
    cmd_thread = threading.Thread(target=command_loop, daemon=True)
    gpu_thread = threading.Thread(target=probe_gpu_async, daemon=True)
    hb_thread.start()
    cmd_thread.start()
    gpu_thread.start()

    try:
        while True:
            if os.path.exists(stop_path):
                try:
                    os.remove(stop_path)
                except OSError:
                    pass
                break

            try:
                with open(pid_path, "r", encoding="utf-8") as pf:
                    if pf.read().strip() != my_pid:
                        break
            except OSError:
                pass

            jobs = []
            try:
                with os.scandir(queue_dir) as it:
                    for entry in it:
                        if entry.name.startswith("job_") and entry.name.endswith(".json"):
                            jobs.append(entry.path)
            except OSError:
                pass

            if jobs:
                jobs.sort()
                job_file = jobs[0]
                proc_file = job_file + ".processing"
                try:
                    os.replace(job_file, proc_file)
                except OSError:
                    time.sleep(0.05)
                    continue

                mem_policy = process_job(proc_file, queue_dir)
                try:
                    os.remove(proc_file)
                except OSError:
                    pass
                activity_state["last_active"] = time.time()
                if isinstance(mem_policy, dict):
                    activity_state["idle_timeout"] = int(mem_policy.get("idle_timeout", IDLE_TIMEOUT_SECONDS))
                    activity_state["exit_when_idle"] = bool(mem_policy.get("exit_after_job", False))
            else:
                if activity_state["exit_when_idle"]:
                    break
                if (time.time() - activity_state["last_active"]) > activity_state["idle_timeout"]:
                    break
                time.sleep(0.15)
    except Exception:
        append_worker_log(f"[WORKER] Unhandled worker crash:\n{traceback.format_exc()}")
        raise
    finally:
        stop_event.set()
        unload_all_models()
        append_worker_log(f"[WORKER] Stopped (PID={my_pid}, RAM & VRAM freed)")
        try:
            with open(pid_path, "r", encoding="utf-8") as pf:
                is_owner = (pf.read().strip() == my_pid)
        except OSError:
            is_owner = True
        if is_owner:
            for p in (hb_path, ver_path, pid_path):
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass


if __name__ == "__main__":
    main()
