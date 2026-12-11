"""paint.py — structure-locked 2D UI illustration & ornament painter (Parallax UI v9, Pillar 3).

NEVER blind text-to-image: requires --layout <wireframe_or_silhouette.png> OR --from <base_picture.png>,
plus identity palette guidance from assets/ui/identities/<id>.json.

    python kit/ui/paint.py <identity>/<piece> --prompt "<art direction>" \\
        --layout <wireframe_or_silhouette.png> [--from <base_picture.png>] \\
        [--engine qwen|flux|animagine|sdxl] [--style-refs <dir_or_pngs>] \\
        [--identity <id>] [--identities assets/ui/identities] \\
        [--candidates 3] [--seed 1] [--steps N] [--strength 0.65] \\
        [--cutout] [--upscale] [--size 1024] [--dry-run] [--art assets/ui/art]

Engines (all local, offline, cached under ~/.cache/roblox-kit/models or $KIT_MODELS):
  - qwen:      Qwen-Image-Edit-2511 via kit/gen/qwen_edit.py (`edit` route with layout/base guide)
  - flux:      FLUX.2 Klein 4B (flux2-klein-4b) conditioned on layout/base guide
  - animagine: Animagine XL 4.0 (animagine-xl-4.0) img2img / ControlNet guided
  - sdxl:      SDXL Base 1.0 + ControlNet Depth (sdxl-base-1.0 + controlnet-depth-sdxl)

Post-processing & scoring:
  - Optional BiRefNet transparent cutout (--cutout) via kit/vision/run.py
  - Optional Real-ESRGAN x4plus upscale (--upscale) via kit/vision/upscale.py
  - Multi-candidate scoring via SigLIP 2 style similarity against --style-refs, CIE L*a*b* palette
    distance against identity tokens, and layout silhouette/edge fidelity.
  - Saves <piece>.png, <piece>_candidates.png contact sheet, and <piece>.paint.json sidecar.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(HERE)
ROOT = os.path.dirname(KIT)

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")

ENGINE_MODELS: Dict[str, List[str]] = {
    "qwen": ["qwen-image-edit"],
    "flux": ["flux2-klein-4b"],
    "animagine": ["animagine-xl-4.0"],
    "sdxl": ["sdxl-base-1.0", "controlnet-depth-sdxl"],
}


def emit(status: str, summary: str, next_action: str, **extra: Any) -> int:
    """Emit a single Parallax schema-1 JSON line and return exit code."""
    payload = {
        "schema": 1,
        "status": status,
        "summary": summary,
        "next_action": next_action,
        **extra,
    }
    print(json.dumps(payload), flush=True)
    return 0 if status == "pass" else 1


def cache_root() -> str:
    return os.environ.get("ROBLOX_KIT_CACHE") or os.path.join(os.path.expanduser("~"), ".cache", "roblox-kit")


def models_root(override: Optional[str] = None) -> str:
    if override:
        return override
    return os.environ.get("KIT_MODELS") or os.path.join(cache_root(), "models")


def env_python(env_name: str) -> str:
    """Return python executable for a kit virtualenv (~/.cache/roblox-kit/envs/<env_name>) or sys.executable."""
    base = os.path.join(cache_root(), "envs", env_name)
    cand = os.path.join(base, "Scripts", "python.exe") if os.name == "nt" else os.path.join(base, "bin", "python")
    return cand if os.path.isfile(cand) else sys.executable


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def hex_to_rgb(color: str) -> Optional[Tuple[int, int, int]]:
    """Parse #rgb or #rrggbb hex string into (R, G, B) ints 0..255."""
    if not isinstance(color, str):
        return None
    s = color.strip()
    if not s.startswith("#"):
        return None
    h = s[1:]
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return None
    try:
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    except ValueError:
        return None


def rgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """Convert sRGB array (..., 3) in [0, 255] (or float [0, 255]) to CIE L*a*b* (D65)."""
    arr = np.asarray(rgb, dtype=np.float64) / 255.0
    arr = np.clip(arr, 0.0, 1.0)
    lin = np.where(arr <= 0.04045, arr / 12.92, np.power((arr + 0.055) / 1.055, 2.4))
    # sRGB -> XYZ (D65)
    r, g, b = lin[..., 0], lin[..., 1], lin[..., 2]
    x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    y = (0.2126729 * r + 0.7151522 * g + 0.0721750 * b) / 1.00000
    z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883

    eps = 216.0 / 24389.0
    kappa = 24389.0 / 27.0

    def f(t: np.ndarray) -> np.ndarray:
        return np.where(t > eps, np.cbrt(np.maximum(t, 0.0)), (kappa * t + 16.0) / 116.0)

    fx, fy, fz = f(x), f(y), f(z)
    L = 116.0 * fy - 16.0
    a = 500.0 * (fx - fy)
    b_ch = 200.0 * (fy - fz)
    return np.stack([L, a, b_ch], axis=-1)


def load_identity_palette(
    identity: str,
    identities_dir: str = "assets/ui/identities",
) -> Tuple[List[str], Dict[str, Any]]:
    """Load identity JSON and extract unique hex palette tokens + full identity dict."""
    path = os.path.join(identities_dir, f"{identity}.json")
    if not os.path.isfile(path):
        return [], {}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return [], {}

    found: List[str] = []
    seen = set()

    def collect(obj: Any) -> None:
        if isinstance(obj, str):
            rgb = hex_to_rgb(obj)
            if rgb is not None:
                norm = f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"
                if norm not in seen:
                    seen.add(norm)
                    found.append(norm)
        elif isinstance(obj, dict):
            for v in obj.values():
                collect(v)
        elif isinstance(obj, list):
            for v in obj:
                collect(v)

    if isinstance(data.get("tokens"), dict):
        collect(data["tokens"])
    if isinstance(data.get("palette"), (dict, list)):
        collect(data["palette"])
    return found, data


def build_effective_prompt(
    prompt: str,
    palette_hex: Sequence[str],
    identity_data: Optional[Dict[str, Any]] = None,
    has_layout: bool = True,
) -> str:
    """Compose structure-locked art-direction prompt enriched with identity palette & material cues."""
    parts = [prompt.strip()]
    if has_layout:
        parts.append("strictly follow the input layout silhouette and structural framing, flat front orthographic UI asset")
    if identity_data:
        mat = identity_data.get("material")
        if isinstance(mat, str) and mat.strip():
            parts.append(f"surface craft: {mat.strip()}")
        lighting = identity_data.get("lighting")
        if isinstance(lighting, dict) and "angle" in lighting:
            parts.append(f"consistent key light from {lighting['angle']} degrees")
    if palette_hex:
        swatches = ", ".join(palette_hex[:8])
        parts.append(f"harmonized color palette: {swatches}")
    parts.append("clean studio game UI art, tactile craft detail, no random text, no watermarks")
    return ", ".join(p for p in parts if p)


def resolve_style_refs(raw_refs: Optional[Sequence[str]]) -> List[str]:
    """Expand directories and comma-separated file lists into sorted existing image paths."""
    if not raw_refs:
        return []
    out: List[str] = []
    seen = set()
    for entry in raw_refs:
        if not entry:
            continue
        for token in str(entry).split(","):
            tok = token.strip()
            if not tok:
                continue
            if os.path.isdir(tok):
                for fn in sorted(os.listdir(tok)):
                    full = os.path.join(tok, fn)
                    if os.path.isfile(full) and fn.lower().endswith(IMAGE_EXTS):
                        ap = os.path.abspath(full)
                        if ap not in seen:
                            seen.add(ap)
                            out.append(ap)
            elif os.path.isfile(tok):
                ap = os.path.abspath(tok)
                if ap not in seen:
                    seen.add(ap)
                    out.append(ap)
    return out


def _model_present(name: str, mroot: str) -> bool:
    folder = os.path.join(mroot, name)
    if not os.path.isdir(folder):
        return False
    # Check standard marker files per model family
    markers = (
        "model_index.json",
        "config.json",
        "qwen-image-edit-2511-Q4_K_M.gguf",
        "animagine-xl-4.0-opt.safetensors",
        "model.safetensors",
        "model.pt",
        "RealESRGAN_x4plus.pth",
    )
    if any(os.path.isfile(os.path.join(folder, mk)) for mk in markers):
        return True
    # Also accept any non-empty directory with safetensors/gguf/pth weights
    for _root, _dirs, files in os.walk(folder):
        for fn in files:
            if fn.endswith((".safetensors", ".gguf", ".pth", ".pt", ".bin")):
                return True
    return False


def check_engine_cached(engine: str, mroot: Optional[str] = None) -> Tuple[bool, List[str], str]:
    """Check whether all local models for `engine` exist in the cache directory.

    Returns (ok, missing_models, setup_next_action).
    """
    root = models_root(mroot)
    needed = list(ENGINE_MODELS.get(engine, []))
    missing = [m for m in needed if not _model_present(m, root)]
    if engine == "qwen":
        # Check sd-cpp binary too if qwen is present
        tools_dir = os.path.join(os.path.dirname(root), "tools", "sd-cpp")
        exe = os.path.join(tools_dir, "sd-cli.exe" if os.name == "nt" else "sd-cli")
        if not os.path.isfile(exe):
            # Also allow sd-cpp inside models root for custom test fixtures
            alt_exe = os.path.join(root, "sd-cpp", "sd-cli.exe" if os.name == "nt" else "sd-cli")
            if not os.path.isfile(alt_exe):
                missing.append("sd-cpp")
    if missing:
        setup_cmd = f"lune run kit vision setup {' '.join(missing)}"
        return False, missing, setup_cmd
    return True, [], ""


def palette_delta_e(img: Image.Image, palette_hex: Sequence[str]) -> Dict[str, float]:
    """Compute CIE76 Lab distance from foreground pixels of `img` to nearest color in `palette_hex`.

    Returns dict with mean_delta_e, p90_delta_e, and palette_score in (0, 1].
    """
    rgbs = [c for c in (hex_to_rgb(h) for h in palette_hex) if c is not None]
    if not rgbs:
        return {"mean_delta_e": 0.0, "p90_delta_e": 0.0, "palette_score": 1.0}

    small = img.copy()
    small.thumbnail((128, 128), Image.BILINEAR)
    rgba = np.asarray(small.convert("RGBA"), dtype=np.float64)
    alpha = rgba[..., 3]
    fg = alpha > 128
    if int(fg.sum()) < 16:
        pixels = rgba[..., :3].reshape(-1, 3)
    else:
        pixels = rgba[..., :3][fg]

    pix_lab = rgb_to_lab(pixels)  # (N, 3)
    pal_lab = rgb_to_lab(np.asarray(rgbs, dtype=np.float64))  # (K, 3)
    # Pairwise Euclidean distance in CIE Lab
    diff = pix_lab[:, None, :] - pal_lab[None, :, :]
    dists = np.sqrt(np.sum(diff * diff, axis=-1))  # (N, K)
    min_d = dists.min(axis=1)
    mean_de = float(np.mean(min_d))
    p90_de = float(np.percentile(min_d, 90))
    # Smooth exponential score: ΔE=0 -> 1.0, ΔE=25 -> ~0.57, ΔE=50 -> ~0.33
    score = float(math.exp(-mean_de / 45.0))
    return {
        "mean_delta_e": round(mean_de, 3),
        "p90_delta_e": round(p90_de, 3),
        "palette_score": round(score, 4),
    }


def layout_fidelity(cand: Image.Image, layout: Optional[Image.Image]) -> float:
    """Measure structural/silhouette fidelity between candidate and layout guide in [0, 1]."""
    if layout is None:
        return 1.0
    sz = (128, 128)
    c_rgba = np.asarray(cand.convert("RGBA").resize(sz, Image.BILINEAR), dtype=np.float32)
    l_rgba = np.asarray(layout.convert("RGBA").resize(sz, Image.BILINEAR), dtype=np.float32)

    # Edge magnitude maps (structure alignment)
    c_gray = 0.2126 * c_rgba[..., 0] + 0.7152 * c_rgba[..., 1] + 0.0722 * c_rgba[..., 2]
    l_gray = 0.2126 * l_rgba[..., 0] + 0.7152 * l_rgba[..., 1] + 0.0722 * l_rgba[..., 2]

    def grad_mag(g: np.ndarray) -> np.ndarray:
        gx = np.abs(np.diff(g, axis=1, prepend=g[:, :1]))
        gy = np.abs(np.diff(g, axis=0, prepend=g[:1, :]))
        m = np.hypot(gx, gy)
        # Soft blur so 1-2px painterly edge shifts still score cleanly
        blur = np.asarray(
            Image.fromarray(np.clip(m, 0, 255).astype(np.uint8), "L").filter(ImageFilter.GaussianBlur(1.5)),
            dtype=np.float32,
        )
        return blur

    ce = grad_mag(c_gray).ravel()
    le = grad_mag(l_gray).ravel()
    denom = float(np.linalg.norm(ce) * np.linalg.norm(le))
    edge_cos = float(np.dot(ce, le) / denom) if denom > 1e-6 else 0.5

    # Silhouette IoU when layout has meaningful transparency or non-uniform foreground
    l_alpha = l_rgba[..., 3]
    c_alpha = c_rgba[..., 3]
    if float((l_alpha < 128).mean()) > 0.05 and float((c_alpha < 128).mean()) > 0.05:
        lm = l_alpha > 128
        cm = c_alpha > 128
        inter = float((lm & cm).sum())
        union = float((lm | cm).sum())
        iou = inter / max(union, 1.0)
        return round(float(np.clip(0.55 * iou + 0.45 * edge_cos, 0.0, 1.0)), 4)

    return round(float(np.clip(edge_cos, 0.0, 1.0)), 4)


def _fallback_style_feature(img: Image.Image) -> np.ndarray:
    """Compact deterministic Lab color + luminance gradient histogram for offline/CI fallback scoring."""
    small = img.convert("RGB").resize((96, 96), Image.BILINEAR)
    arr = np.asarray(small, dtype=np.float64)
    lab = rgb_to_lab(arr)
    h_l, _ = np.histogram(lab[..., 0], bins=16, range=(0.0, 100.0))
    h_a, _ = np.histogram(lab[..., 1], bins=16, range=(-110.0, 110.0))
    h_b, _ = np.histogram(lab[..., 2], bins=16, range=(-110.0, 110.0))
    gx = np.diff(lab[..., 0], axis=1, prepend=lab[:, :1, 0])
    gy = np.diff(lab[..., 0], axis=0, prepend=lab[:1, :, 0])
    mag = np.hypot(gx, gy)
    h_g, _ = np.histogram(mag, bins=16, range=(0.0, 50.0))
    vec = np.concatenate([h_l, h_a, h_b, h_g]).astype(np.float64)
    norm = float(np.linalg.norm(vec))
    return vec / max(norm, 1e-9)


def compute_style_similarities(
    candidates: Sequence[Image.Image],
    style_ref_paths: Sequence[str],
    use_siglip: bool = True,
) -> Tuple[List[Optional[float]], str]:
    """Compute mean style similarity for each candidate against `style_ref_paths`.

    Uses SigLIP 2 (kit/vision/run.py) when cached & enabled; falls back to deterministic Lab+edge cosine.
    Returns (list_of_scores, scorer_name).
    """
    if not style_ref_paths:
        return [None for _ in candidates], "none"

    ref_imgs = []
    for p in style_ref_paths:
        if os.path.isfile(p):
            with Image.open(p) as im:
                ref_imgs.append(im.convert("RGB"))
    if not ref_imgs:
        return [None for _ in candidates], "none"

    if use_siglip and os.environ.get("KIT_PAINT_NO_SIGLIP") != "1":
        try:
            vision_dir = os.path.join(KIT, "vision")
            if vision_dir not in sys.path:
                sys.path.insert(0, vision_dir)
            import run as V  # noqa: PLC0415

            V.ensure("siglip2-base")
            embs = V.embed(list(candidates) + ref_imgs)
            c_embs = embs[: len(candidates)]
            r_embs = embs[len(candidates) :]
            sims = (c_embs @ r_embs.T).mean(axis=1)
            # Cosine similarity is typically in [0, 1] for images; clamp cleanly
            return [round(float(np.clip(s, -1.0, 1.0)), 4) for s in sims], "siglip2"
        except Exception:  # noqa: BLE001 — graceful offline/CI fallback
            pass

    ref_vecs = np.stack([_fallback_style_feature(im) for im in ref_imgs], axis=0)
    scores: List[Optional[float]] = []
    for cand in candidates:
        cv = _fallback_style_feature(cand)
        sim = float(np.mean(ref_vecs @ cv))
        scores.append(round(float(np.clip(sim, 0.0, 1.0)), 4))
    return scores, "fallback_lab_hist"


def score_candidates(
    candidates: Sequence[Image.Image],
    seeds: Sequence[int],
    palette_hex: Sequence[str],
    layout_img: Optional[Image.Image] = None,
    style_ref_paths: Sequence[str] = (),
    use_siglip: bool = True,
) -> Tuple[int, List[Dict[str, Any]], str]:
    """Score all candidates and return (best_index, per_candidate_metrics, style_scorer)."""
    style_sims, scorer = compute_style_similarities(candidates, style_ref_paths, use_siglip=use_siglip)
    metrics: List[Dict[str, Any]] = []
    for idx, (cand, seed) in enumerate(zip(candidates, seeds)):
        pal = palette_delta_e(cand, palette_hex)
        lay = layout_fidelity(cand, layout_img)
        ssim = style_sims[idx]
        if ssim is not None:
            style_norm = float(np.clip((ssim + 1.0) * 0.5, 0.0, 1.0)) if scorer == "siglip2" else float(ssim)
            total = 0.45 * style_norm + 0.35 * pal["palette_score"] + 0.20 * lay
        else:
            total = 0.60 * pal["palette_score"] + 0.40 * lay
        metrics.append(
            {
                "index": idx,
                "seed": int(seed),
                "score": round(float(total), 4),
                "style_similarity": ssim,
                "palette_delta_e": pal["mean_delta_e"],
                "palette_p90_delta_e": pal["p90_delta_e"],
                "palette_score": pal["palette_score"],
                "layout_score": lay,
            }
        )
    best_idx = max(range(len(metrics)), key=lambda i: (metrics[i]["score"], -i)) if metrics else 0
    return best_idx, metrics, scorer


def make_contact_sheet(
    candidates: Sequence[Image.Image],
    metrics: Sequence[Dict[str, Any]],
    selected_idx: int,
    out_path: str,
    title: str = "",
    thumb_size: int = 320,
) -> str:
    """Save a labeled contact sheet PNG highlighting the winning candidate."""
    if not candidates:
        raise ValueError("make_contact_sheet requires at least one candidate image")
    pad = 16
    header_h = 34
    label_h = 54
    n = len(candidates)
    cols = min(4, n)
    rows = (n + cols - 1) // cols
    cell_w = thumb_size + pad
    cell_h = thumb_size + label_h + pad
    sheet_w = cols * cell_w + pad
    sheet_h = header_h + rows * cell_h + pad

    sheet = Image.new("RGB", (sheet_w, sheet_h), (22, 24, 28))
    draw = ImageDraw.Draw(sheet)
    draw.text((pad, 10), (title or "PAINT CANDIDATES")[:120], fill=(235, 235, 240))

    for i, (im, m) in enumerate(zip(candidates, metrics)):
        r, c = divmod(i, cols)
        x0 = pad + c * cell_w
        y0 = header_h + r * cell_h
        # Checkerboard backing for RGBA transparency clarity
        bg = Image.new("RGBA", (thumb_size, thumb_size), (40, 42, 48, 255))
        fg = im.convert("RGBA")
        fg.thumbnail((thumb_size, thumb_size), Image.LANCZOS)
        ox = (thumb_size - fg.width) // 2
        oy = (thumb_size - fg.height) // 2
        bg.alpha_composite(fg, (ox, oy))
        sheet.paste(bg.convert("RGB"), (x0, y0))

        is_sel = i == selected_idx
        border_col = (72, 224, 140) if is_sel else (70, 74, 84)
        border_w = 4 if is_sel else 1
        draw.rectangle([x0, y0, x0 + thumb_size - 1, y0 + thumb_size - 1], outline=border_col, width=border_w)

        tag = " [SELECTED]" if is_sel else ""
        line1 = f"#{i + 1} seed={m['seed']} score={m['score']:.3f}{tag}"
        ssim = m.get("style_similarity")
        s_txt = f"style={ssim:.2f} " if ssim is not None else ""
        line2 = f"{s_txt}dE={m['palette_delta_e']:.1f} lay={m['layout_score']:.2f}"
        draw.text((x0 + 4, y0 + thumb_size + 6), line1[:46], fill=(72, 224, 140) if is_sel else (225, 225, 230))
        draw.text((x0 + 4, y0 + thumb_size + 26), line2[:46], fill=(165, 170, 182))

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    sheet.save(out_path)
    return out_path


def _flatten_rgb(im: Image.Image, bg: Tuple[int, int, int] = (245, 245, 245)) -> Image.Image:
    if im.mode in ("RGBA", "LA", "P"):
        rgba = im.convert("RGBA")
        canvas = Image.new("RGB", rgba.size, bg)
        canvas.paste(rgba, mask=rgba.getchannel("A"))
        return canvas
    return im.convert("RGB")


def _fit_size_16(w: int, h: int, target: int) -> Tuple[int, int]:
    scale = target / max(w, h, 1)
    nw = max(256, int(round(w * scale / 16.0)) * 16)
    nh = max(256, int(round(h * scale / 16.0)) * 16)
    return nw, nh


def _layout_depth_map(guide: Image.Image, size: Tuple[int, int]) -> Image.Image:
    """Create a clean structural depth conditioning image from a wireframe/silhouette guide."""
    from scipy.ndimage import distance_transform_edt

    g = guide.convert("RGBA").resize(size, Image.BILINEAR)
    arr = np.asarray(g, dtype=np.float32)
    alpha = arr[..., 3]
    gray = 0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]
    if float((alpha < 128).mean()) > 0.05:
        mask = alpha > 128
        dist = distance_transform_edt(mask)
        if dist.max() > 0:
            dist = np.clip(dist / max(float(dist.max()) * 0.4, 1.0), 0.0, 1.0)
        depth = np.where(mask, 0.35 + 0.45 * dist + 0.20 * (gray / 255.0), 0.0)
    else:
        # Invert dark wireframe lines on light bg or preserve relief greybox luminance
        depth = gray / 255.0
    u8 = np.clip(depth * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(np.stack([u8, u8, u8], axis=-1), "RGB")


def _run_qwen_candidates(
    guide_path: str,
    prompt: str,
    seeds: Sequence[int],
    size: int,
    steps: Optional[int],
    tmp_dir: str,
) -> List[Image.Image]:
    """Generate candidates via kit/gen/qwen_edit.py (`edit` route)."""
    qwen_script = os.path.join(KIT, "gen", "qwen_edit.py")
    imgs: List[Image.Image] = []
    for idx, seed in enumerate(seeds):
        out_png = os.path.join(tmp_dir, f"qwen_{idx}_{seed}.png")
        cmd = [
            sys.executable,
            qwen_script,
            "edit",
            guide_path,
            "--prompt",
            prompt,
            "--seed",
            str(seed),
            "--res",
            str(size),
            "-o",
            out_png,
        ]
        if steps is not None:
            cmd += ["--steps", str(steps)]
        res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if res.returncode != 0 or not os.path.isfile(out_png):
            tail = (res.stdout or "")[-300:] + " " + (res.stderr or "")[-300:]
            raise RuntimeError(f"qwen_edit failed (exit {res.returncode}): {tail.strip()}")
        with Image.open(out_png) as im:
            imgs.append(im.convert("RGB"))
    return imgs


def _run_diffusers_worker(payload: Dict[str, Any], tmp_dir: str) -> List[Image.Image]:
    """Run local offline diffusers pipeline (flux / animagine / sdxl) in the diffusers venv."""
    worker_script = os.path.join(tmp_dir, "_paint_diffusers_worker.py")
    payload_path = os.path.join(tmp_dir, "_paint_payload.json")
    with open(payload_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh)

    code = r'''
import gc, json, os, sys
os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
import torch
from PIL import Image

with open(sys.argv[1], encoding="utf-8") as fh:
    cfg = json.load(fh)

engine = cfg["engine"]
mroot = cfg["models_root"]
prompt = cfg["prompt"]
seeds = cfg["seeds"]
w, h = cfg["width"], cfg["height"]
steps = cfg["steps"]
strength = float(cfg["strength"])
guide = Image.open(cfg["guide_path"]).convert("RGB").resize((w, h), Image.LANCZOS)
depth_img = Image.open(cfg["depth_path"]).convert("RGB").resize((w, h), Image.LANCZOS) if cfg.get("depth_path") else None
out_paths = cfg["out_paths"]
dev = "cuda" if torch.cuda.is_available() and os.environ.get("KIT_FORCE_CPU") != "1" else "cpu"
dtype = torch.bfloat16 if (engine == "flux" and dev == "cuda") else (torch.float16 if dev == "cuda" else torch.float32)

if engine == "flux":
    from diffusers import Flux2KleinPipeline
    folder = os.path.join(mroot, "flux2-klein-4b")
    enc = Flux2KleinPipeline.from_pretrained(folder, transformer=None, vae=None, torch_dtype=dtype, local_files_only=True).to(dev)
    with torch.no_grad():
        embeds = enc.encode_prompt(prompt, device=dev)[0]
    del enc
    gc.collect()
    if dev == "cuda":
        torch.cuda.empty_cache()
    pipe = Flux2KleinPipeline.from_pretrained(folder, text_encoder=None, tokenizer=None, torch_dtype=dtype, local_files_only=True).to(dev)
    pipe.set_progress_bar_config(disable=True)
    for seed, outp in zip(seeds, out_paths):
        gen = torch.Generator(dev).manual_seed(int(seed))
        with torch.no_grad():
            img = pipe(prompt_embeds=embeds, image=[guide], width=w, height=h,
                       num_inference_steps=steps or 4, guidance_scale=1.0, generator=gen).images[0]
        img.convert("RGB").save(outp)
elif engine == "animagine":
    from diffusers import AutoencoderKL, ControlNetModel, StableDiffusionXLControlNetImg2ImgPipeline, StableDiffusionXLImg2ImgPipeline
    folder = os.path.join(mroot, "animagine-xl-4.0")
    cn_dir = os.path.join(mroot, "controlnet-depth-sdxl")
    vae_dir = os.path.join(mroot, "sdxl-vae-fp16-fix")
    vae = AutoencoderKL.from_pretrained(vae_dir, torch_dtype=dtype, local_files_only=True) if os.path.isdir(vae_dir) else None
    kw = {"torch_dtype": dtype, "local_files_only": True}
    if vae is not None:
        kw["vae"] = vae
    if depth_img is not None and os.path.isdir(cn_dir):
        cn = ControlNetModel.from_pretrained(cn_dir, torch_dtype=dtype, variant="fp16" if dev == "cuda" else None, local_files_only=True)
        pipe = StableDiffusionXLControlNetImg2ImgPipeline.from_pretrained(folder, controlnet=cn, **kw).to(dev)
    else:
        pipe = StableDiffusionXLImg2ImgPipeline.from_pretrained(folder, **kw).to(dev)
    pipe.set_progress_bar_config(disable=True)
    neg = "lowres, blurry, watermark, text, signature, jpeg artifacts, sloppy geometry"
    for seed, outp in zip(seeds, out_paths):
        gen = torch.Generator(dev).manual_seed(int(seed))
        call_kw = dict(prompt=prompt, negative_prompt=neg, image=guide, strength=strength,
                       num_inference_steps=steps or 24, guidance_scale=6.0, generator=gen)
        if depth_img is not None and isinstance(pipe, StableDiffusionXLControlNetImg2ImgPipeline):
            call_kw["control_image"] = depth_img
            call_kw["controlnet_conditioning_scale"] = 0.65
        with torch.no_grad():
            img = pipe(**call_kw).images[0]
        img.convert("RGB").save(outp)
elif engine == "sdxl":
    from diffusers import AutoencoderKL, ControlNetModel, StableDiffusionXLControlNetPipeline, StableDiffusionXLControlNetImg2ImgPipeline
    sdxl_dir = os.path.join(mroot, "sdxl-base-1.0")
    cn_dir = os.path.join(mroot, "controlnet-depth-sdxl")
    vae_dir = os.path.join(mroot, "sdxl-vae-fp16-fix")
    variant = "fp16" if dev == "cuda" else None
    cn = ControlNetModel.from_pretrained(cn_dir, torch_dtype=dtype, variant=variant, local_files_only=True)
    vae = AutoencoderKL.from_pretrained(vae_dir, torch_dtype=dtype, local_files_only=True) if os.path.isdir(vae_dir) else None
    kw = {"controlnet": cn, "torch_dtype": dtype, "variant": variant, "local_files_only": True}
    if vae is not None:
        kw["vae"] = vae
    use_i2i = bool(cfg.get("has_from"))
    cls = StableDiffusionXLControlNetImg2ImgPipeline if use_i2i else StableDiffusionXLControlNetPipeline
    pipe = cls.from_pretrained(sdxl_dir, **kw).to(dev)
    pipe.set_progress_bar_config(disable=True)
    neg = "blurry, low quality, watermark, random text, jpeg artifacts, muddy lighting"
    for seed, outp in zip(seeds, out_paths):
        gen = torch.Generator(dev).manual_seed(int(seed))
        if use_i2i:
            call_kw = dict(prompt=prompt, negative_prompt=neg, image=guide, control_image=depth_img or guide,
                           strength=strength, controlnet_conditioning_scale=0.7,
                           num_inference_steps=steps or 24, guidance_scale=6.5, generator=gen)
        else:
            call_kw = dict(prompt=prompt, negative_prompt=neg, image=depth_img or guide,
                           width=w, height=h, controlnet_conditioning_scale=0.75,
                           num_inference_steps=steps or 24, guidance_scale=6.5, generator=gen)
        with torch.no_grad():
            img = pipe(**call_kw).images[0]
        img.convert("RGB").save(outp)
else:
    raise ValueError(f"unsupported diffusers engine: {engine}")
'''
    with open(worker_script, "w", encoding="utf-8") as fh:
        fh.write(code)

    py = env_python("diffusers")
    res = subprocess.run([py, worker_script, payload_path], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0:
        tail = (res.stdout or "")[-400:] + " " + (res.stderr or "")[-400:]
        raise RuntimeError(f"diffusers ({payload['engine']}) failed: {tail.strip()}")
    out_imgs: List[Image.Image] = []
    for p in payload["out_paths"]:
        with Image.open(p) as im:
            out_imgs.append(im.convert("RGB"))
    return out_imgs


def apply_cutout(img: Image.Image) -> Tuple[Image.Image, bool]:
    """Run BiRefNet cutout via kit/vision/run.py, returning (RGBA image, used_birefnet)."""
    vision_dir = os.path.join(KIT, "vision")
    if vision_dir not in sys.path:
        sys.path.insert(0, vision_dir)
    import run as V  # noqa: PLC0415

    mask = V.cutout(img.convert("RGB"))
    rgba = img.convert("RGBA")
    alpha = Image.fromarray(np.clip(mask * 255.0, 0, 255).astype(np.uint8), "L")
    rgba.putalpha(alpha)
    return rgba, True


def apply_upscale(img: Image.Image, factor: int = 2) -> Tuple[Image.Image, Dict[str, Any]]:
    """Run Real-ESRGAN x4plus upscale via kit/vision/upscale.py."""
    vision_dir = os.path.join(KIT, "vision")
    if vision_dir not in sys.path:
        sys.path.insert(0, vision_dir)
    import upscale as U  # noqa: PLC0415

    out, info = U.upscale(img, x=factor, kind="quality")
    return out, info


def paint_piece(
    target: str,
    prompt: str,
    layout_path: Optional[str] = None,
    from_path: Optional[str] = None,
    engine: str = "qwen",
    style_refs: Optional[Sequence[str]] = None,
    identity_override: Optional[str] = None,
    identities_dir: str = "assets/ui/identities",
    candidates: int = 3,
    seed: int = 1,
    steps: Optional[int] = None,
    strength: float = 0.65,
    cutout: bool = False,
    upscale: bool = False,
    upscale_factor: int = 2,
    size: int = 1024,
    dry_run: bool = False,
    art_root: str = "assets/ui/art",
    models_dir: Optional[str] = None,
    generator_fn: Optional[Callable[[str, Image.Image, Sequence[int]], List[Image.Image]]] = None,
    use_siglip: bool = True,
) -> Dict[str, Any]:
    """Core programmatic API for structure-locked UI painting.

    `generator_fn` allows deterministic dependency injection in unit tests without GPU.
    Returns a Parallax result dict (with schema, status, summary, next_action, ...).
    """
    t0 = time.time()
    if "/" not in target:
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"paint: target must be <identity>/<piece> (got {target!r})",
            "next_action": "python kit/ui/paint.py <identity>/<piece> --prompt \"...\" --layout <guide.png>",
        }
    ident, piece = target.split("/", 1)
    ident = ident.strip()
    piece = piece.strip()
    if not ident or not piece:
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"paint: empty identity or piece name in {target!r}",
            "next_action": "python kit/ui/paint.py <identity>/<piece> --prompt \"...\" --layout <guide.png>",
        }

    if not prompt or not prompt.strip():
        return {
            "schema": 1,
            "status": "fail",
            "summary": "paint: --prompt is required (provide concise art direction)",
            "next_action": f"python kit/ui/paint.py {target} --prompt \"<art direction>\" --layout <guide.png>",
        }

    # STRICT GUARD: NEVER blind prompt-only!
    if not layout_path and not from_path:
        return {
            "schema": 1,
            "status": "fail",
            "summary": "paint: blind prompt-only generation is disallowed — requires --layout <wireframe/silhouette.png> or --from <base.png>",
            "next_action": f"python kit/ui/paint.py {target} --prompt \"{prompt[:48]}\" --layout <wireframe_or_silhouette.png>",
        }

    if layout_path and not os.path.isfile(layout_path):
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"paint: --layout file not found: {layout_path}",
            "next_action": "pass an existing wireframe/silhouette PNG to --layout",
        }
    if from_path and not os.path.isfile(from_path):
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"paint: --from file not found: {from_path}",
            "next_action": "pass an existing base picture PNG to --from",
        }
    if engine not in ENGINE_MODELS:
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"paint: unsupported engine {engine!r} (choose from {', '.join(ENGINE_MODELS)})",
            "next_action": f"python kit/ui/paint.py {target} --engine qwen --layout <guide.png> --prompt \"...\"",
        }

    id_name = identity_override or ident
    palette_hex, id_data = load_identity_palette(id_name, identities_dir=identities_dir)
    resolved_refs = resolve_style_refs(style_refs)
    effective_prompt = build_effective_prompt(prompt, palette_hex, id_data, has_layout=bool(layout_path))

    layout_img = None
    if layout_path:
        with Image.open(layout_path) as im:
            layout_img = im.convert("RGBA")
    from_img = None
    if from_path:
        with Image.open(from_path) as im:
            from_img = im.convert("RGBA")
    guide_img = from_img if from_img is not None else layout_img
    assert guide_img is not None
    w, h = _fit_size_16(guide_img.width, guide_img.height, int(size))
    n_cands = max(1, int(candidates))
    seeds = [int(seed) + k for k in range(n_cands)]

    cached_ok, missing_models, setup_cmd = check_engine_cached(engine, mroot=models_dir)
    layout_hash = sha256_file(layout_path) if layout_path else None
    from_hash = sha256_file(from_path) if from_path else None

    out_dir = os.path.join(art_root, ident)
    out_png = os.path.join(out_dir, f"{piece}.png")
    sheet_png = os.path.join(out_dir, f"{piece}_candidates.png")
    sidecar_json = os.path.join(out_dir, f"{piece}.paint.json")

    if dry_run:
        return {
            "schema": 1,
            "status": "pass",
            "dry_run": True,
            "summary": (
                f"paint dry-run OK: {ident}/{piece} via {engine} ({w}x{h}, {n_cands} candidates, "
                f"{len(palette_hex)} identity tokens, {len(resolved_refs)} style ref(s), "
                f"cached={'yes' if cached_ok else 'no'})"
            ),
            "next_action": (
                setup_cmd
                if not cached_ok
                else f"re-run without --dry-run to paint {out_png.replace(os.sep, '/')}"
            ),
            "target": f"{ident}/{piece}",
            "engine": engine,
            "model_cached": cached_ok,
            "missing_models": missing_models,
            "size": [w, h],
            "seeds": seeds,
            "layout": layout_path.replace("\\", "/") if layout_path else None,
            "layout_sha256": layout_hash,
            "from": from_path.replace("\\", "/") if from_path else None,
            "from_sha256": from_hash,
            "identity": id_name,
            "palette_tokens": palette_hex,
            "style_refs": [p.replace("\\", "/") for p in resolved_refs],
            "effective_prompt": effective_prompt,
            "planned_outputs": {
                "image": out_png.replace("\\", "/"),
                "contact_sheet": sheet_png.replace("\\", "/"),
                "sidecar": sidecar_json.replace("\\", "/"),
            },
            "cutout": bool(cutout),
            "upscale": bool(upscale),
        }

    # Live run: verify cached model unless custom generator_fn was injected
    if generator_fn is None and not cached_ok:
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"paint: engine '{engine}' is missing cached local model(s): {', '.join(missing_models)}",
            "next_action": setup_cmd,
            "engine": engine,
            "missing_models": missing_models,
        }

    # Generate candidate images
    if generator_fn is not None:
        cand_imgs = list(generator_fn(effective_prompt, guide_img, seeds))
    else:
        tmp_dir = tempfile.mkdtemp(prefix="kit_ui_paint_")
        try:
            flat_guide = _flatten_rgb(guide_img).resize((w, h), Image.LANCZOS)
            guide_tmp = os.path.join(tmp_dir, "guide.png")
            flat_guide.save(guide_tmp)
            if engine == "qwen":
                cand_imgs = _run_qwen_candidates(guide_tmp, effective_prompt, seeds, size, steps, tmp_dir)
            else:
                depth_tmp = None
                if layout_img is not None:
                    depth_tmp = os.path.join(tmp_dir, "depth.png")
                    _layout_depth_map(layout_img, (w, h)).save(depth_tmp)
                out_paths = [os.path.join(tmp_dir, f"cand_{k}_{s}.png") for k, s in enumerate(seeds)]
                payload = {
                    "engine": engine,
                    "models_root": models_root(models_dir),
                    "prompt": effective_prompt,
                    "seeds": seeds,
                    "width": w,
                    "height": h,
                    "steps": steps,
                    "strength": strength,
                    "guide_path": guide_tmp,
                    "depth_path": depth_tmp,
                    "has_from": bool(from_path),
                    "out_paths": out_paths,
                }
                cand_imgs = _run_diffusers_worker(payload, tmp_dir)
        except Exception as exc:  # noqa: BLE001
            return {
                "schema": 1,
                "status": "fail",
                "summary": f"paint: {engine} generation failed: {exc}",
                "next_action": "check local model weights and GPU memory, or try --engine qwen / --dry-run",
                "engine": engine,
            }
        finally:
            import shutil

            shutil.rmtree(tmp_dir, ignore_errors=True)

    if not cand_imgs:
        return {
            "schema": 1,
            "status": "fail",
            "summary": "paint: generator returned zero candidate images",
            "next_action": "re-run with --candidates 3 and verify engine logs",
        }

    # Score & pick winner
    best_idx, cand_metrics, style_scorer = score_candidates(
        cand_imgs,
        seeds[: len(cand_imgs)],
        palette_hex=palette_hex,
        layout_img=layout_img or from_img,
        style_ref_paths=resolved_refs,
        use_siglip=use_siglip,
    )
    winner = cand_imgs[best_idx]

    # Optional BiRefNet cutout & Real-ESRGAN upscale
    cutout_done = False
    upscale_info: Optional[Dict[str, Any]] = None
    if cutout:
        try:
            winner, cutout_done = apply_cutout(winner)
        except Exception as exc:  # noqa: BLE001
            return {
                "schema": 1,
                "status": "fail",
                "summary": f"paint: --cutout (BiRefNet) failed: {exc}",
                "next_action": "lune run kit vision setup birefnet   (or re-run without --cutout)",
            }
    if upscale:
        try:
            winner, upscale_info = apply_upscale(winner, factor=upscale_factor)
        except Exception as exc:  # noqa: BLE001
            return {
                "schema": 1,
                "status": "fail",
                "summary": f"paint: --upscale (Real-ESRGAN) failed: {exc}",
                "next_action": "lune run kit vision setup realesrgan-x4plus   (or re-run without --upscale)",
            }

    os.makedirs(out_dir, exist_ok=True)
    winner.save(out_png)
    make_contact_sheet(
        cand_imgs,
        cand_metrics,
        best_idx,
        sheet_png,
        title=f"PAINT {ident}/{piece} ({engine}) — {prompt[:64]}",
    )

    best_m = cand_metrics[best_idx]
    sidecar = {
        "schema": 1,
        "kind": "paint",
        "identity": id_name,
        "piece": piece,
        "engine": engine,
        "prompt": prompt,
        "effective_prompt": effective_prompt,
        "layout": layout_path.replace("\\", "/") if layout_path else None,
        "layout_sha256": layout_hash,
        "from": from_path.replace("\\", "/") if from_path else None,
        "from_sha256": from_hash,
        "style_refs": [p.replace("\\", "/") for p in resolved_refs],
        "style_scorer": style_scorer,
        "palette_tokens": palette_hex,
        "candidates": cand_metrics,
        "selected_index": best_idx,
        "selected_seed": best_m["seed"],
        "scores": best_m,
        "cutout": cutout_done,
        "upscale": upscale_info is not None,
        "upscale_info": upscale_info,
        "size": list(winner.size),
        "contact_sheet": sheet_png.replace("\\", "/"),
        "seconds": round(time.time() - t0, 2),
        "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    with open(sidecar_json, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(sidecar, fh, indent=1)

    return {
        "schema": 1,
        "status": "pass",
        "summary": (
            f"paint: {ident}/{piece}.png {winner.size[0]}x{winner.size[1]} via {engine} "
            f"(picked #{best_idx + 1}/{len(cand_imgs)}, score={best_m['score']:.3f}, "
            f"dE={best_m['palette_delta_e']:.1f}, lay={best_m['layout_score']:.2f}; {sidecar['seconds']:.1f}s)"
        ),
        "next_action": (
            f"LOOK at {sheet_png.replace(os.sep, '/')} and {out_png.replace(os.sep, '/')}; "
            f"then split layers with kit/ui/decompose.py {ident}/{piece} --from {out_png.replace(os.sep, '/')}"
        ),
        "out": out_png.replace("\\", "/"),
        "contact_sheet": sheet_png.replace("\\", "/"),
        "sidecar": sidecar_json.replace("\\", "/"),
        "scores": best_m,
        "selected_index": best_idx,
        "style_scorer": style_scorer,
    }


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Structure-locked 2D UI illustration & ornament painter (Parallax UI v9, Pillar 3)."
    )
    ap.add_argument("target", help="Target piece as <identity>/<piece>")
    ap.add_argument("--prompt", required=True, help="Art direction prompt")
    ap.add_argument("--layout", default=None, help="Wireframe, silhouette, or greybox layout PNG guide")
    ap.add_argument("--from", dest="from_path", default=None, help="Base picture PNG to repaint/elevate")
    ap.add_argument(
        "--engine",
        default="qwen",
        choices=list(ENGINE_MODELS.keys()),
        help="Local painting engine (default: qwen)",
    )
    ap.add_argument(
        "--style-refs",
        action="append",
        default=None,
        help="Directory or comma-separated PNG paths of style references (repeatable)",
    )
    ap.add_argument("--identity", default=None, help="Identity name for palette tokens (defaults to target prefix)")
    ap.add_argument("--identities", default="assets/ui/identities", help="Identity JSON directory")
    ap.add_argument("--candidates", type=int, default=3, help="Number of seeded candidates to score (default: 3)")
    ap.add_argument("--seed", type=int, default=1, help="Base RNG seed")
    ap.add_argument("--steps", type=int, default=None, help="Inference steps override")
    ap.add_argument("--strength", type=float, default=0.65, help="Denoise strength for img2img engines")
    ap.add_argument("--cutout", action="store_true", help="Apply BiRefNet transparent cutout to winner")
    ap.add_argument("--upscale", action="store_true", help="Apply Real-ESRGAN x4plus upscale to winner")
    ap.add_argument("--upscale-factor", type=int, default=2, choices=[2, 4], help="Upscale factor (default: 2)")
    ap.add_argument("--size", type=int, default=1024, help="Longest side target resolution (default: 1024)")
    ap.add_argument("--dry-run", action="store_true", help="Validate inputs, wiring & cache without GPU")
    ap.add_argument("--art", default="assets/ui/art", help="Output art root directory")
    ap.add_argument("--models-dir", default=None, help="Override local Tier 4 models cache directory")
    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    ap = build_parser()
    a = ap.parse_args(argv)
    res = paint_piece(
        target=a.target,
        prompt=a.prompt,
        layout_path=a.layout,
        from_path=a.from_path,
        engine=a.engine,
        style_refs=a.style_refs,
        identity_override=a.identity,
        identities_dir=a.identities,
        candidates=a.candidates,
        seed=a.seed,
        steps=a.steps,
        strength=a.strength,
        cutout=a.cutout,
        upscale=a.upscale,
        upscale_factor=a.upscale_factor,
        size=a.size,
        dry_run=a.dry_run,
        art_root=a.art,
        models_dir=a.models_dir,
    )
    print(json.dumps(res), flush=True)
    return 0 if res.get("status") == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
