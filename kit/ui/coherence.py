"""coherence.py — Anti-AI-Slop, Composition Craft & North Star Fidelity Critic (Parallax UI v9/v11).

    python kit/ui/coherence.py <Screen> [--specs assets/ui] [--art assets/ui/art] [--ui build/ui]
                                        [--refs assets/ui/refs] [--no-ml]

Automated craft critics:
  1. Anti-PIL / Flat-Primitive Detector: inspects hero/featured art PNGs for flat-histogram plateaus,
     zero micro-texture interiors, and uniform-width programmer-art line fingerprints.
  2. Cross-Piece Lighting Direction Coherence: estimates dominant shading light vector per piece
     (normal-proxy Lambertian regression + interior luminance gradient + bright/dark centroid) and flags
     pieces whose key light conflicts (> 75 deg spread).
  3. Reference Style Distance & Diffmap: compares the rendered screen against identity reference crops
     using CIE Lab color-distribution distance + patch texture similarity (+ local DINOv2/SigLIP 2 cosine
     when cached locally) and writes <ui>/<Screen>.diffmap.png + <ui>/<Screen>.coherence.json.
  4. Parallax UI v11 Composition Craft & North Star Target Fidelity (`check_composition_craft`):
     - Anti-Dashboard / Box-Slop Detector (`box_slop`)
     - Focal Dominance Ratio (`focal_dominance`)
     - Breathing Space / Negative Space (`breathing_space`)
     - Bare-Archetype Hero Ban (`bare_archetype`)
     - North Star Visual Target Fidelity (`target_fidelity` + `<ui>/<Screen>.target_diff.png`)
"""
import argparse
import json
import math
import os
import re
import sys
import time

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import binary_erosion, distance_transform_edt, gaussian_filter, laplace, sobel, uniform_filter

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import routes as R  # noqa: E402

LIGHT_MAX_SPREAD_DEG = 75.0
PIL_FLAG_THRESHOLD = 0.62

BOX_SLOP_MAX_PANELS = 3
BOX_SLOP_MAX_NESTING = 2
FOCAL_DOMINANCE_MIN_RATIO = 1.35
BREATHING_SPACE_MIN = 0.22

BOX_CONTAINER_TYPES = frozenset({"panel", "frame", "plate", "scroll", "canvas"})
ARCHETYPE_TYPES = frozenset({"radial", "skilltree", "card", "drum", "slider", "draggable", "inspect3d"})
ARCHETYPE_ART_SLOTS = (
    "ringArt",
    "wedgeArt",
    "hubArt",
    "nodeArt",
    "frameArt",
    "housingArt",
    "glassArt",
    "trackArt",
    "knobArt",
    "pedestalArt",
    "layers",
    "image",
    "art",
    "plate",
)
ATMOSPHERIC_PLATES = frozenset({"vignette", "grain", "glow", "burst", "rays", "halftone", "dots", "divider"})
INVENTORY_SCREEN_TYPES = frozenset({"inventory", "shop_grid"})
_DIM_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)%\s*(?:([+-])\s*(\d+(?:\.\d+)?))?\s*$")
_ANCHORS = {
    "topleft": (0.0, 0.0),
    "top": (0.5, 0.0),
    "topright": (1.0, 0.0),
    "left": (0.0, 0.5),
    "center": (0.5, 0.5),
    "right": (1.0, 0.5),
    "bottomleft": (0.0, 1.0),
    "bottom": (0.5, 1.0),
    "bottomright": (1.0, 1.0),
}
_SLOTS = {
    "topleft": (0.0, 0.0, 24.0, 54.0),
    "top": (0.5, 0.0, 0.0, 24.0),
    "topright": (1.0, 0.0, -24.0, 24.0),
    "left": (0.0, 0.5, 24.0, 0.0),
    "center": (0.5, 0.5, 0.0, 0.0),
    "right": (1.0, 0.5, -24.0, 0.0),
    "bottomleft": (0.0, 1.0, 24.0, -24.0),
    "bottom": (0.5, 1.0, 0.0, -24.0),
    "bottomright": (1.0, 1.0, -24.0, -24.0),
}


def emit(status, summary, next_action, **extra):
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra}))
    return 0 if status == "pass" else 1


def _load_rgba(img_or_path):
    if isinstance(img_or_path, Image.Image):
        return img_or_path.convert("RGBA")
    return Image.open(img_or_path).convert("RGBA")


def _luminance(rgb_f):
    return 0.2126 * rgb_f[:, :, 0] + 0.7152 * rgb_f[:, :, 1] + 0.0722 * rgb_f[:, :, 2]


def _ang_diff(a_deg, b_deg):
    """Shortest unsigned angular difference between two angles in degrees [0, 180]."""
    return abs((float(a_deg) - float(b_deg) + 180.0) % 360.0 - 180.0)


def _quadrant(deg):
    d = ((deg + 180.0) % 360.0) - 180.0
    if -157.5 <= d < -112.5:
        return "top-left"
    if -112.5 <= d < -67.5:
        return "top"
    if -67.5 <= d < -22.5:
        return "top-right"
    if -22.5 <= d < 22.5:
        return "right"
    if 22.5 <= d < 67.5:
        return "bottom-right"
    if 67.5 <= d < 112.5:
        return "bottom"
    if 112.5 <= d < 157.5:
        return "bottom-left"
    return "left"


# ---------------------------------------------------------------------------
# 1. Anti-PIL / Flat-Primitive Detector
# ---------------------------------------------------------------------------

def detect_flat_primitive(img_or_path, threshold=PIL_FLAG_THRESHOLD):
    """Inspect an art PNG for raw-PIL programmer-art fingerprints:
      - dominant flat histogram plateaus (top-4 quantized colors covering > 72% of opaque pixels)
      - near-zero interior micro-texture between edges (flat solid fills)
      - uniform-width geometric stroke lines with abrupt zero-falloff transitions
    Returns dict {flagged, pil_score, reasons, metrics}.
    """
    im = _load_rgba(img_or_path)
    arr = np.asarray(im, dtype=np.float32)
    rgb = arr[:, :, :3]
    alpha = arr[:, :, 3]
    opaque = alpha > 24
    n_op = int(opaque.sum())
    if n_op < 100:
        return {
            "flagged": False,
            "pil_score": 0.0,
            "reasons": [],
            "metrics": {"opaque_px": n_op},
        }

    # Quantized RGB color histogram (5-bit buckets: 32 levels per channel)
    q = (rgb[opaque] // 8).astype(np.int32)
    keys = q[:, 0] * 1024 + q[:, 1] * 32 + q[:, 2]
    _, counts = np.unique(keys, return_counts=True)
    probs = counts.astype(np.float64) / float(n_op)
    probs_sorted = np.sort(probs)[::-1]
    top4_share = float(probs_sorted[:4].sum())
    color_entropy = float(-np.sum(probs * np.log2(np.maximum(probs, 1e-12))))

    # Interior micro-texture (eroded away from alpha border so antialiased silhouette doesn't count as texture)
    h, w = opaque.shape
    erode_iters = max(2, min(4, min(h, w) // 24))
    interior = binary_erosion(opaque, iterations=erode_iters)
    if int(interior.sum()) < 48:
        interior = opaque

    lum = _luminance(rgb)
    gx = sobel(lum, axis=1) / 8.0
    gy = sobel(lum, axis=0) / 8.0
    gmag = np.hypot(gx, gy)
    lap = np.abs(laplace(lum))

    int_g = gmag[interior]
    flat_interior_share = float((int_g < 1.8).mean())
    # Measure micro-texture ONLY on non-step-edge interior pixels (so sharp PIL lines don't fake surface grain)
    non_edge = interior & (gmag < 20.0)
    if int(non_edge.sum()) >= 32:
        micro_texture = float(lap[non_edge].std() + 0.5 * gmag[non_edge].mean())
    else:
        micro_texture = float(lap[interior].std())

    # Uniform-line stroke fingerprint: crisp interior edges with nearly constant width and flat surroundings
    edge_px = interior & (gmag >= 22.0)
    uniform_line_score = 0.0
    if int(edge_px.sum()) >= 20:
        # Distance from non-edge gives half-thickness of drawn lines
        dt_edge = distance_transform_edt(edge_px)
        widths = dt_edge[edge_px]
        mean_w = float(widths.mean())
        cv_w = float(widths.std() / max(mean_w, 1e-4))
        if mean_w <= 3.5 and cv_w < 0.45 and flat_interior_share > 0.72:
            uniform_line_score = float(np.clip(1.0 - cv_w / 0.45, 0.0, 1.0))

    # Weighted programmer-art score in [0, 1]
    s_hist = float(np.clip((top4_share - 0.50) / 0.40, 0.0, 1.0))
    s_ent = float(np.clip((3.2 - color_entropy) / 2.2, 0.0, 1.0))
    s_flat = float(np.clip((flat_interior_share - 0.55) / 0.35, 0.0, 1.0))
    s_tex = float(np.clip((2.4 - micro_texture) / 2.2, 0.0, 1.0))

    pil_score = round(0.28 * s_hist + 0.22 * s_ent + 0.26 * s_flat + 0.16 * s_tex + 0.08 * uniform_line_score, 4)

    reasons = []
    if top4_share >= 0.72:
        reasons.append(f"flat histogram plateau ({top4_share * 100:.0f}% of pixels in top-4 buckets, entropy {color_entropy:.2f} bits)")
    if flat_interior_share >= 0.78 and micro_texture < 1.6:
        reasons.append(f"zero micro-texture interior ({flat_interior_share * 100:.0f}% flat fill, lap/grad energy {micro_texture:.2f})")
    if uniform_line_score >= 0.4:
        reasons.append("uniform-width geometric stroke lines over flat fills")

    flagged = pil_score >= threshold and len(reasons) >= 1
    return {
        "flagged": bool(flagged),
        "pil_score": pil_score,
        "reasons": reasons,
        "metrics": {
            "opaque_px": n_op,
            "top4_share": round(top4_share, 4),
            "color_entropy": round(color_entropy, 3),
            "flat_interior_share": round(flat_interior_share, 4),
            "micro_texture": round(micro_texture, 3),
            "uniform_line_score": round(uniform_line_score, 3),
        },
    }


# ---------------------------------------------------------------------------
# 2. Cross-Piece Lighting Direction Coherence
# ---------------------------------------------------------------------------

def estimate_light_direction(img_or_path):
    """Estimate the dominant 2D key-light direction from shading inside an art piece.
    Angle convention (screen coords: +x right, +y down):
      0 deg = right, -90 deg = top, -135 deg = top-left, 45 deg = bottom-right, 180 deg = left.
    Returns {angle_deg, quadrant, confidence, shading_std}.
    """
    im = _load_rgba(img_or_path)
    # Downscale large art to <= 256px for fast, stable macro-shading estimation
    if max(im.size) > 256:
        k = 256.0 / max(im.size)
        im = im.resize((max(16, int(im.width * k)), max(16, int(im.height * k))), Image.LANCZOS)
    arr = np.asarray(im, dtype=np.float32)
    opaque = arr[:, :, 3] > 64
    if int(opaque.sum()) < 100:
        return {"angle_deg": None, "quadrant": None, "confidence": 0.0, "shading_std": 0.0}

    lum = _luminance(arr[:, :, :3]) / 255.0
    erode_n = max(2, min(4, min(opaque.shape) // 20))
    interior = binary_erosion(opaque, iterations=erode_n)
    if int(interior.sum()) < 64:
        interior = opaque

    L_int = lum[interior]
    shading_std = float(L_int.std())
    if shading_std < 0.035:
        return {"angle_deg": None, "quadrant": None, "confidence": 0.0, "shading_std": round(shading_std, 4)}

    # Macro-smoothed luminance for shading gradient (ignores high-frequency micro-grain)
    L_fill = np.where(opaque, lum, float(L_int.mean()))
    sigma = max(1.8, min(opaque.shape) * 0.025)
    L_s = gaussian_filter(L_fill, sigma=sigma)

    # Estimator A: interior luminance gradient points TOWARD brighter side (the light source)
    gx = sobel(L_s, axis=1)
    gy = sobel(L_s, axis=0)
    vx_g = float(gx[interior].mean())
    vy_g = float(gy[interior].mean())
    mag_g = math.hypot(vx_g, vy_g)

    # Estimator B: bright-vs-dark centroid vector inside the piece
    ys, xs = np.nonzero(interior)
    p65 = float(np.percentile(L_int, 65))
    p35 = float(np.percentile(L_int, 35))
    hi = interior & (lum >= p65)
    lo = interior & (lum <= p35)
    if hi.any() and lo.any():
        hy, hx = np.nonzero(hi)
        ly, lx = np.nonzero(lo)
        span = max(1.0, math.hypot(xs.max() - xs.min(), ys.max() - ys.min()))
        vx_c = float((hx.mean() - lx.mean()) / span)
        vy_c = float((hy.mean() - ly.mean()) / span)
    else:
        vx_c, vy_c = 0.0, 0.0
    mag_c = math.hypot(vx_c, vy_c)

    # Estimator C: Lambertian dome-normal fit (distance-to-edge height proxy)
    dist = distance_transform_edt(opaque).astype(np.float32)
    h_dome = gaussian_filter(np.sqrt(np.maximum(dist, 0.0)), sigma=max(1.5, sigma))
    nx = -sobel(h_dome, axis=1)
    ny = -sobel(h_dome, axis=0)
    nlen = np.hypot(nx, ny) + 1e-5
    nx, ny = nx / nlen, ny / nlen
    A_mat = np.stack([nx[interior], ny[interior], np.ones(int(interior.sum()), dtype=np.float32)], axis=1)
    try:
        coef, _, _, _ = np.linalg.lstsq(A_mat, L_s[interior], rcond=None)
        vx_n, vy_n = float(coef[0]), float(coef[1])
    except np.linalg.LinAlgError:
        vx_n, vy_n = 0.0, 0.0
    mag_n = math.hypot(vx_n, vy_n)

    # Combine normalized directional vectors weighted by their signal strength
    vx, vy, w_tot = 0.0, 0.0, 0.0
    if mag_g > 1e-5:
        vx += (vx_g / mag_g) * 0.40
        vy += (vy_g / mag_g) * 0.40
        w_tot += 0.40
    if mag_c > 0.02:
        vx += (vx_c / mag_c) * 0.35
        vy += (vy_c / mag_c) * 0.35
        w_tot += 0.35
    if mag_n > 0.01:
        vx += (vx_n / mag_n) * 0.25
        vy += (vy_n / mag_n) * 0.25
        w_tot += 0.25

    if w_tot < 1e-5 or math.hypot(vx, vy) < 1e-4:
        return {"angle_deg": None, "quadrant": None, "confidence": 0.0, "shading_std": round(shading_std, 4)}

    # Agreement across estimators + shading contrast yields calibrated confidence
    agreement = math.hypot(vx, vy) / max(w_tot, 1e-5)
    contrast_factor = min(1.0, shading_std / 0.14)
    strength_factor = min(1.0, (mag_c * 3.5 + mag_n * 4.0))
    confidence = round(float(np.clip(agreement * contrast_factor * max(0.35, strength_factor), 0.0, 1.0)), 3)
    angle_deg = round(math.degrees(math.atan2(vy, vx)), 1)
    return {
        "angle_deg": angle_deg,
        "quadrant": _quadrant(angle_deg),
        "confidence": confidence,
        "shading_std": round(shading_std, 4),
    }


def check_lighting_coherence(piece_paths, expected_angle=None, max_spread_deg=LIGHT_MAX_SPREAD_DEG, min_confidence=0.25):
    """Estimate key-light angles across multiple pieces and flag conflicts (> max_spread_deg).
    `piece_paths`: list of (piece_name, path_or_Image).
    """
    estimates = []
    for name, src in piece_paths:
        est = estimate_light_direction(src)
        estimates.append({"piece": name, **est})

    confident = [e for e in estimates if e["angle_deg"] is not None and e["confidence"] >= min_confidence]
    if len(confident) < 2 and expected_angle is None:
        return {
            "coherent": True,
            "consensus_deg": confident[0]["angle_deg"] if confident else None,
            "max_spread_deg": 0.0,
            "conflicts": [],
            "pieces": estimates,
        }

    # Circular mean consensus angle
    if confident:
        s_sin = sum(math.sin(math.radians(e["angle_deg"])) * e["confidence"] for e in confident)
        s_cos = sum(math.cos(math.radians(e["angle_deg"])) * e["confidence"] for e in confident)
        consensus = round(math.degrees(math.atan2(s_sin, s_cos)), 1)
    else:
        consensus = float(expected_angle)

    ref_angle = float(expected_angle) if expected_angle is not None else consensus
    max_spread = 0.0
    for i in range(len(confident)):
        for j in range(i + 1, len(confident)):
            d = _ang_diff(confident[i]["angle_deg"], confident[j]["angle_deg"])
            if d > max_spread:
                max_spread = d

    conflicts = []
    if max_spread > max_spread_deg or expected_angle is not None:
        for e in confident:
            dev = _ang_diff(e["angle_deg"], ref_angle)
            # Flag pieces deviating beyond half the max spread threshold when pairwise spread > max_spread_deg,
            # or directly > max_spread_deg from expected_angle
            limit = max_spread_deg if expected_angle is not None else (max_spread_deg * 0.5)
            if (expected_angle is not None and dev > max_spread_deg) or (max_spread > max_spread_deg and dev >= limit):
                conflicts.append({
                    "piece": e["piece"],
                    "angle_deg": e["angle_deg"],
                    "quadrant": e["quadrant"],
                    "ref_deg": round(ref_angle, 1),
                    "delta_deg": round(dev, 1),
                })

    coherent = (max_spread <= max_spread_deg) and (len(conflicts) == 0)
    return {
        "coherent": bool(coherent),
        "consensus_deg": consensus,
        "expected_deg": expected_angle,
        "max_spread_deg": round(max_spread, 1),
        "conflicts": conflicts,
        "pieces": estimates,
    }


# ---------------------------------------------------------------------------
# 3. Reference Style Distance & Diffmap
# ---------------------------------------------------------------------------

def _rgb_to_lab(rgb_u8):
    try:
        import cv2  # noqa: PLC0415
        return cv2.cvtColor(rgb_u8, cv2.COLOR_RGB2Lab).astype(np.float32)
    except ImportError:
        # Pure-NumPy fallback sRGB -> CIE Lab (D65)
        f = rgb_u8.astype(np.float32) / 255.0
        lin = np.where(f <= 0.04045, f / 12.92, ((f + 0.055) / 1.055) ** 2.4)
        X = (0.4124564 * lin[..., 0] + 0.3575761 * lin[..., 1] + 0.1804375 * lin[..., 2]) / 0.95047
        Y = (0.2126729 * lin[..., 0] + 0.7151522 * lin[..., 1] + 0.0721750 * lin[..., 2]) / 1.00000
        Z = (0.0193339 * lin[..., 0] + 0.1191920 * lin[..., 1] + 0.9503041 * lin[..., 2]) / 1.08883
        def _f(t):
            return np.where(t > 0.008856, np.cbrt(np.maximum(t, 0.0)), 7.787 * t + 16.0 / 116.0)
        fx, fy, fz = _f(X), _f(Y), _f(Z)
        L = (116.0 * fy - 16.0) * (255.0 / 100.0)
        a = (500.0 * (fx - fy)) + 128.0
        b = (200.0 * (fy - fz)) + 128.0
        return np.stack([L, a, b], axis=-1).astype(np.float32)


def _try_local_ml_cosine(screen_im, ref_ims):
    """Optionally compute local cached SigLIP 2 / DINOv2 cosine similarity without any network access."""
    try:
        import torch  # noqa: PLC0415
        from transformers import AutoImageProcessor, AutoModel  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return None
    for model_id in ("google/siglip2-base-patch16-224", "facebook/dinov2-small", "facebook/dinov2-base"):
        try:
            proc = AutoImageProcessor.from_pretrained(model_id, local_files_only=True)
            mdl = AutoModel.from_pretrained(model_id, local_files_only=True)
            mdl.eval()
            with torch.no_grad():
                def _embed(im):
                    inp = proc(images=im.convert("RGB"), return_tensors="pt")
                    if hasattr(mdl, "get_image_features"):
                        v = mdl.get_image_features(**inp)
                    else:
                        out = mdl(**inp)
                        v = out.last_hidden_state.mean(dim=1)
                    v = v / v.norm(dim=-1, keepdim=True).clamp(min=1e-6)
                    return v[0].cpu().numpy()
                s_vec = _embed(screen_im)
                sims = [float(np.dot(s_vec, _embed(r))) for r in ref_ims]
                return {"backend": model_id, "mean_cosine": round(float(np.mean(sims)), 4), "max_cosine": round(float(np.max(sims)), 4)}
        except Exception:  # noqa: BLE001
            continue
    return None


def reference_style_check(screen_img, ref_imgs, diffmap_out=None, use_ml=True):
    """Compare rendered screen against reference crop(s) via CIE Lab color distribution + texture energy
    (+ optional local DINOv2/SigLIP 2 cosine) and optionally save a visual diffmap PNG."""
    s_im = screen_img.convert("RGB") if isinstance(screen_img, Image.Image) else Image.open(screen_img).convert("RGB")
    refs = []
    for r in ref_imgs:
        if isinstance(r, Image.Image):
            refs.append(r.convert("RGB"))
        elif isinstance(r, str) and os.path.isfile(r):
            refs.append(Image.open(r).convert("RGB"))
    if not refs:
        return {"available": False, "lab_distance": None, "texture_distance": None, "ml_similarity": None, "diffmap": None}

    # Resize working copies for consistent distribution statistics
    sw, sh = 480, max(120, int(round(480 * s_im.height / max(1, s_im.width))))
    s_small = np.asarray(s_im.resize((sw, sh), Image.LANCZOS), dtype=np.uint8)
    s_lab = _rgb_to_lab(s_small)
    s_lum = s_lab[:, :, 0]
    s_tex = np.hypot(sobel(s_lum, axis=1) / 8.0, sobel(s_lum, axis=0) / 8.0)

    qs = np.linspace(5, 95, 16)
    s_q = np.stack([np.percentile(s_lab[:, :, c], qs) for c in range(3)], axis=0)
    s_tq = np.percentile(s_tex, qs)

    ref_lab_list = []
    ref_tex_list = []
    lab_dists = []
    tex_dists = []
    for rim in refs:
        rw, rh = 480, max(120, int(round(480 * rim.height / max(1, rim.width))))
        r_small = np.asarray(rim.resize((rw, rh), Image.LANCZOS), dtype=np.uint8)
        r_lab = _rgb_to_lab(r_small)
        r_lum = r_lab[:, :, 0]
        r_tex = np.hypot(sobel(r_lum, axis=1) / 8.0, sobel(r_lum, axis=0) / 8.0)
        ref_lab_list.append(r_lab.reshape(-1, 3))
        ref_tex_list.append(r_tex.ravel())
        r_q = np.stack([np.percentile(r_lab[:, :, c], qs) for c in range(3)], axis=0)
        r_tq = np.percentile(r_tex, qs)
        lab_dists.append(float(np.mean(np.abs(s_q - r_q)) / 255.0))
        tex_dists.append(float(np.mean(np.abs(s_tq - r_tq)) / 64.0))

    lab_dist = round(float(min(lab_dists)), 4)
    tex_dist = round(float(min(tex_dists)), 4)
    ml_sim = _try_local_ml_cosine(s_im, refs[:4]) if use_ml else None

    saved_diff = None
    if diffmap_out:
        all_ref_lab = np.concatenate(ref_lab_list, axis=0)
        ref_mean = all_ref_lab.mean(axis=0)
        ref_std = np.maximum(all_ref_lab.std(axis=0), 12.0)
        all_ref_tex = np.concatenate(ref_tex_list, axis=0)
        ref_tex_mean = float(all_ref_tex.mean())
        ref_tex_std = max(4.0, float(all_ref_tex.std()))

        # Compute spatial patch deviation heatmap (24 x 14 grid)
        gx_n, gy_n = 24, max(8, int(round(24 * sh / max(1, sw))))
        heat = np.zeros((gy_n, gx_n), dtype=np.float32)
        for iy in range(gy_n):
            y0, y1 = int(iy * sh / gy_n), max(int((iy + 1) * sh / gy_n), int(iy * sh / gy_n) + 1)
            for ix in range(gx_n):
                x0, x1 = int(ix * sw / gx_n), max(int((ix + 1) * sw / gx_n), int(ix * sw / gx_n) + 1)
                patch_lab = s_lab[y0:y1, x0:x1]
                p_mean = patch_lab.mean(axis=(0, 1))
                p_tex = float(s_tex[y0:y1, x0:x1].mean())
                d_col = float(np.linalg.norm((p_mean - ref_mean) / ref_std))
                d_tx = abs(p_tex - ref_tex_mean) / ref_tex_std
                heat[iy, ix] = np.clip((0.65 * d_col + 0.35 * d_tx) / 2.6, 0.0, 1.0)

        heat_up = np.asarray(
            Image.fromarray((heat * 255.0).astype(np.uint8), "L").resize((sw, sh), Image.BICUBIC),
            dtype=np.float32,
        ) / 255.0
        # Blue -> Cyan -> Amber -> Red perceptual colormap
        cmap = np.zeros((sh, sw, 3), dtype=np.float32)
        cmap[:, :, 0] = np.clip((heat_up - 0.35) * 1.85, 0.0, 1.0) * 255.0
        cmap[:, :, 1] = np.clip(1.0 - np.abs(heat_up - 0.5) * 2.1, 0.0, 1.0) * 235.0
        cmap[:, :, 2] = np.clip((0.65 - heat_up) * 1.85, 0.0, 1.0) * 255.0
        blend = np.clip(s_small.astype(np.float32) * 0.45 + cmap * 0.55, 0, 255).astype(np.uint8)

        # Side-by-side diagnostic canvas: [Screen | Style Diffmap]
        bar_h = 26
        canvas = Image.new("RGB", (sw * 2 + 8, sh + bar_h), (24, 24, 28))
        canvas.paste(Image.fromarray(s_small, "RGB"), (0, bar_h))
        canvas.paste(Image.fromarray(blend, "RGB"), (sw + 8, bar_h))
        dr = ImageDraw.Draw(canvas)
        dr.text((8, 6), "Rendered Screen", fill=(235, 235, 235))
        dr.text((sw + 16, 6), f"Ref Style Diffmap (Lab={lab_dist:.3f}, Tex={tex_dist:.3f}; blue=match, red=off-ref)", fill=(255, 210, 130))
        os.makedirs(os.path.dirname(os.path.abspath(diffmap_out)), exist_ok=True)
        canvas.save(diffmap_out)
        saved_diff = diffmap_out.replace("\\", "/")

    return {
        "available": True,
        "refs_compared": len(refs),
        "lab_distance": lab_dist,
        "texture_distance": tex_dist,
        "ml_similarity": ml_sim,
        "diffmap": saved_diff,
    }


# ---------------------------------------------------------------------------
# 4. Parallax UI v11 Composition Craft & North Star Target Fidelity
# ---------------------------------------------------------------------------

def _parse_dim(val, parent_span):
    """Resolve a spec dimension (number, '50%', '100%-24') into desktop pixels."""
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        m = _DIM_RE.match(val)
        if m:
            pct = float(m.group(1))
            off = float(m.group(3)) if m.group(3) else 0.0
            if m.group(2) == "-":
                off = -off
            return parent_span * (pct / 100.0) + off
        try:
            return float(val.strip())
        except ValueError:
            return None
    return None


def _parse_anchor(anchor):
    if isinstance(anchor, str):
        return _ANCHORS.get(anchor.strip().lower(), (0.0, 0.0))
    if isinstance(anchor, (list, tuple)) and len(anchor) == 2:
        try:
            return (float(anchor[0]), float(anchor[1]))
        except (TypeError, ValueError):
            return (0.0, 0.0)
    return (0.0, 0.0)


def _default_archetype_size(node):
    """Fallback intrinsic size for archetypes/controls that omit explicit [w, h]."""
    ntype = str(node.get("type") or "").lower()
    if ntype == "radial":
        r = node.get("radius")
        span = float(r) * 2.0 + 80.0 if isinstance(r, (int, float)) else 280.0
        return span, span
    if ntype == "drum":
        digits = int(node.get("digits") or 4)
        ts = float(node.get("textSize") or 28)
        return max(120.0, digits * ts * 0.95 + 40.0), max(44.0, ts * 1.8)
    if ntype == "slider":
        return 260.0, 44.0
    if ntype == "card":
        return 240.0, 340.0
    if ntype == "skilltree":
        return 480.0, 320.0
    if ntype == "inspect3d":
        return 360.0, 400.0
    if ntype == "draggable":
        return 140.0, 140.0
    return None


def _resolve_layout_tree(spec, vp_w=1920.0, vp_h=1080.0):
    """Recursively resolve approximate desktop pixel boxes for every node in spec['root']."""
    root = (spec or {}).get("root")
    if not isinstance(root, dict):
        return None, False
    has_explicit_layout = False

    def walk(node, path, px, py, pw, ph, is_root=False, forced_xy=None, forced_wh=None):
        nonlocal has_explicit_layout
        name = str(node.get("name") or "?")
        cur_path = f"{path}.{name}" if path else name
        ntype = str(node.get("type") or "").lower()

        w = h = None
        explicit_size = False
        sz = node.get("size")
        if isinstance(sz, (list, tuple)) and len(sz) == 2:
            rw = _parse_dim(sz[0], pw)
            rh = _parse_dim(sz[1], ph)
            if rw is not None and rh is not None:
                w, h = max(0.0, rw), max(0.0, rh)
                explicit_size = True
                if not is_root:
                    has_explicit_layout = True
        if (w is None or h is None) and forced_wh is not None:
            w, h = forced_wh
            explicit_size = True
            has_explicit_layout = True
        if w is None or h is None:
            if is_root:
                w, h = vp_w, vp_h
            else:
                arch_sz = _default_archetype_size(node)
                if arch_sz is not None:
                    w, h = arch_sz
                    explicit_size = True
                    has_explicit_layout = True
                elif ntype in ("label", "button") and isinstance(node.get("text"), str) and node["text"].strip():
                    ts = float(node.get("textSize") or 20)
                    w = min(pw, max(64.0, len(node["text"]) * ts * 0.58))
                    h = max(24.0, ts * 1.45)
                else:
                    w, h = 0.0, 0.0

        # Resolve position
        if is_root:
            x, y = 0.0, 0.0
        elif forced_xy is not None:
            x, y = forced_xy
        else:
            pos = node.get("pos")
            slot = node.get("slot")
            if isinstance(pos, (list, tuple)) and len(pos) == 2:
                rx = _parse_dim(pos[0], pw)
                ry = _parse_dim(pos[1], ph)
                ax, ay = _parse_anchor(node.get("anchor"))
                x = px + (rx if rx is not None else 0.0) - ax * w
                y = py + (ry if ry is not None else 0.0) - ay * h
                has_explicit_layout = True
            elif isinstance(slot, str) and slot.strip().lower() in _SLOTS:
                ax, ay, ox, oy = _SLOTS[slot.strip().lower()]
                x = px + pw * ax + ox - ax * w
                y = py + ph * ay + oy - ay * h
                has_explicit_layout = True
            else:
                x, y = px, py

        # Lay out children (respecting layout.grid / layout.dir when present)
        raw_children = [c for c in (node.get("children") or []) if isinstance(c, dict)]
        layout = node.get("layout") if isinstance(node.get("layout"), dict) else None
        pad = float(node.get("padding") or 0.0) if isinstance(node.get("padding"), (int, float)) else 0.0
        gap = float(layout.get("gap") or 8.0) if (layout and isinstance(layout.get("gap"), (int, float))) else 8.0

        child_entries = []
        child_pw = max(1.0, w - 2.0 * pad) if w > 0 else pw
        child_ph = max(1.0, h - 2.0 * pad) if h > 0 else ph

        grid_spec = layout.get("grid") if layout else None
        dir_spec = str(layout.get("dir") or "").lower() if layout else ""
        if isinstance(grid_spec, (list, tuple)) and len(grid_spec) == 2:
            gw = _parse_dim(grid_spec[0], child_pw) or 200.0
            gh = _parse_dim(grid_spec[1], child_ph) or 200.0
            cols = max(1, int((child_pw + gap) // max(1.0, gw + gap)))
            has_explicit_layout = True
            for idx, c in enumerate(raw_children):
                col = idx % cols
                row = idx // cols
                cx = x + pad + col * (gw + gap)
                cy = y + pad + row * (gh + gap)
                fxy = None if isinstance(c.get("pos"), (list, tuple)) else (cx, cy)
                fwh = None if isinstance(c.get("size"), (list, tuple)) else (gw, gh)
                child_entries.append(walk(c, cur_path, x + pad, y + pad, child_pw, child_ph, False, fxy, fwh))
        elif dir_spec in ("horizontal", "vertical"):
            cursor = 0.0
            has_explicit_layout = True
            for c in raw_children:
                fxy = None
                if not isinstance(c.get("pos"), (list, tuple)):
                    fxy = (x + pad + cursor, y + pad) if dir_spec == "horizontal" else (x + pad, y + pad + cursor)
                ce = walk(c, cur_path, x + pad, y + pad, child_pw, child_ph, False, fxy, None)
                child_entries.append(ce)
                cursor += (ce["w"] if dir_spec == "horizontal" else ce["h"]) + gap
        else:
            for c in raw_children:
                child_entries.append(walk(c, cur_path, x + pad, y + pad, child_pw, child_ph, False, None, None))

        # If a container omitted size, infer bounding union of explicitly sized children
        if not explicit_size and not is_root:
            sized_kids = [ce for ce in child_entries if ce["w"] > 0 and ce["h"] > 0]
            if sized_kids:
                x0 = min(ce["x"] for ce in sized_kids)
                y0 = min(ce["y"] for ce in sized_kids)
                x1 = max(ce["x"] + ce["w"] for ce in sized_kids)
                y1 = max(ce["y"] + ce["h"] for ce in sized_kids)
                x, y, w, h = x0, y0, max(0.0, x1 - x0), max(0.0, y1 - y0)

        # Clamped visible area within viewport
        cx0 = max(0.0, min(vp_w, x))
        cy0 = max(0.0, min(vp_h, y))
        cx1 = max(0.0, min(vp_w, x + w))
        cy1 = max(0.0, min(vp_h, y + h))
        vis_area = max(0.0, cx1 - cx0) * max(0.0, cy1 - cy0)
        return {
            "node": node,
            "path": cur_path,
            "type": ntype,
            "x": x,
            "y": y,
            "w": w,
            "h": h,
            "area": vis_area if vis_area > 0 else max(0.0, w * h),
            "explicit_size": explicit_size,
            "is_root": is_root,
            "children": child_entries,
        }

    tree = walk(root, "", 0.0, 0.0, vp_w, vp_h, is_root=True)
    return tree, has_explicit_layout


def _is_bordered_container(entry, vp_w=1920.0, vp_h=1080.0):
    """Return True if a container node renders a visible bordered box/panel/plate."""
    if entry["type"] not in BOX_CONTAINER_TYPES:
        return False
    node = entry["node"]
    if node.get("visible") is False:
        return False
    if str(node.get("chrome") or "").strip().lower() == "none":
        return False

    stroke_val = node.get("stroke") or node.get("strokeGradient")
    stroke_w = node.get("strokeWidth")
    stroke_a = node.get("strokeAlpha")
    has_stroke = bool(stroke_val or (isinstance(stroke_w, (int, float)) and stroke_w > 0)) and not (
        isinstance(stroke_a, (int, float)) and stroke_a >= 0.95
    )

    plate_val = node.get("plate")
    plate_name = str(plate_val).split("/")[-1].lower() if isinstance(plate_val, str) else ""
    has_box_plate = bool(plate_val) and (plate_name not in ATMOSPHERIC_PLATES) and not any(
        plate_name.startswith(ap + "_") for ap in ATMOSPHERIC_PLATES
    )

    style_val = str(node.get("style") or "").strip().lower()
    has_box_style = style_val in ("card", "glass", "panel", "box", "frame", "window", "primary", "secondary")
    has_rarity = bool(node.get("rarity"))

    trans = node.get("transparency")
    alpha = node.get("alpha")
    is_transparent = (isinstance(trans, (int, float)) and trans >= 0.92) or (
        isinstance(alpha, (int, float)) and alpha <= 0.08
    )
    has_fill = bool(
        node.get("color") or node.get("background") or node.get("bg") or node.get("gradient") or node.get("backgroundColor")
    ) and not is_transparent

    # Borderless full-screen canvas/backdrop is not a dashboard panel box
    full_bleed = entry["is_root"] or (entry["w"] >= 0.94 * vp_w and entry["h"] >= 0.94 * vp_h)
    if full_bleed and not has_stroke and not has_box_plate and not has_box_style:
        return False

    # Tiny decorative hairline/caret/pip marks (e.g. 2x10 compass caret) are not panel boxes
    if entry["explicit_size"] and not entry["children"] and (min(entry["w"], entry["h"]) <= 12.0 or entry["area"] < 900.0):
        return False

    return bool(has_stroke or has_box_plate or has_box_style or has_rarity or has_fill)


def _is_backdrop_node(entry, vp_w=1920.0, vp_h=1080.0):
    """Identify full-bleed atmospheric backdrop/vignette/wallpaper layers (not foreground UI regions)."""
    node = entry["node"]
    ntype = entry["type"]
    name = str(node.get("name") or "").lower()
    if ntype in ("vignette", "texture"):
        return True
    if ntype == "plate":
        pname = str(node.get("plate") or "").split("/")[-1].lower()
        if pname in ATMOSPHERIC_PLATES or any(pname.startswith(ap + "_") for ap in ATMOSPHERIC_PLATES):
            return True
    vp_area = vp_w * vp_h
    if entry["area"] >= 0.85 * vp_area and ntype in ("image", "plate"):
        return True
    if entry["area"] >= 0.85 * vp_area and re.search(r"(^|_)(bg|backdrop|background|wallpaper|vignette|atmosphere|rays|grain)$", name):
        return True
    return False


def _has_authored_art(val):
    """Return True if an art-slot property supplies at least one non-empty asset reference."""
    if isinstance(val, str):
        return bool(val.strip())
    if isinstance(val, dict):
        return any(_has_authored_art(v) for v in val.values())
    if isinstance(val, list):
        return any(_has_authored_art(v) for v in val)
    return False


def compute_target_fidelity(desktop_img, target_path, diff_out=None, use_ml=True):
    """Compute North Star visual target fidelity (0..1) via CIE Lab palette distribution + spatial
    luminance-mass correlation (+ optional cached SigLIP 2 / DINOv2 cosine), and optionally save
    `<Screen>.target_diff.png`."""
    if desktop_img is None or not target_path or not os.path.isfile(target_path):
        return {
            "available": False,
            "target_path": target_path,
            "score": None,
            "lab_similarity": None,
            "spatial_correlation": None,
            "ml_similarity": None,
            "target_diff": None,
        }
    if isinstance(desktop_img, str):
        if not os.path.isfile(desktop_img):
            return {
                "available": False,
                "target_path": target_path,
                "score": None,
                "lab_similarity": None,
                "spatial_correlation": None,
                "ml_similarity": None,
                "target_diff": None,
            }
        prev_im = Image.open(desktop_img).convert("RGB")
    else:
        prev_im = desktop_img.convert("RGB")
    targ_im = Image.open(target_path).convert("RGB")

    sw = 480
    sh = max(120, int(round(sw * prev_im.height / max(1, prev_im.width))))
    p_small = np.asarray(prev_im.resize((sw, sh), Image.LANCZOS), dtype=np.uint8)
    t_small = np.asarray(targ_im.resize((sw, sh), Image.LANCZOS), dtype=np.uint8)

    p_lab = _rgb_to_lab(p_small)
    t_lab = _rgb_to_lab(t_small)

    # 1. CIE Lab palette distribution similarity (16-quantile Earth Mover proxy across L, a, b)
    qs = np.linspace(5, 95, 16)
    p_q = np.stack([np.percentile(p_lab[:, :, c], qs) for c in range(3)], axis=0)
    t_q = np.stack([np.percentile(t_lab[:, :, c], qs) for c in range(3)], axis=0)
    lab_dist = float(np.mean(np.abs(p_q - t_q)) / 255.0)
    lab_sim = float(np.clip(math.exp(-4.5 * lab_dist), 0.0, 1.0))

    # 2. Spatial luminance-mass correlation (macro 32x18 visual weight map)
    gx_n, gy_n = 32, max(12, int(round(32 * sh / max(1, sw))))
    p_lum_grid = np.asarray(
        Image.fromarray(np.clip(p_lab[:, :, 0], 0, 255).astype(np.uint8), "L").resize((gx_n, gy_n), Image.BILINEAR),
        dtype=np.float32,
    )
    t_lum_grid = np.asarray(
        Image.fromarray(np.clip(t_lab[:, :, 0], 0, 255).astype(np.uint8), "L").resize((gx_n, gy_n), Image.BILINEAR),
        dtype=np.float32,
    )
    p_mass = gaussian_filter(p_lum_grid, sigma=1.2)
    t_mass = gaussian_filter(t_lum_grid, sigma=1.2)

    p_flat = p_mass.ravel()
    t_flat = t_mass.ravel()
    p_std = float(p_flat.std())
    t_std = float(t_flat.std())
    if p_std < 1e-3 and t_std < 1e-3:
        corr = 1.0 - min(1.0, abs(float(p_flat.mean() - t_flat.mean())) / 255.0)
    elif p_std < 1e-3 or t_std < 1e-3:
        corr = 0.0
    else:
        corr = float(np.corrcoef(p_flat, t_flat)[0, 1])
        if not math.isfinite(corr):
            corr = 0.0
    corr_01 = float(np.clip((corr + 1.0) * 0.5, 0.0, 1.0))
    mass_l1 = 1.0 - min(1.0, float(np.mean(np.abs(p_mass - t_mass)) / 255.0))
    spatial_sim = float(np.clip(0.70 * corr_01 + 0.30 * mass_l1, 0.0, 1.0))

    # 3. Optional local cached SigLIP 2 / DINOv2 cosine
    ml_sim = _try_local_ml_cosine(prev_im, [targ_im]) if use_ml else None
    if ml_sim is not None:
        ml_score = float(np.clip(ml_sim["mean_cosine"], 0.0, 1.0))
        score = round(0.40 * lab_sim + 0.30 * spatial_sim + 0.30 * ml_score, 4)
    else:
        score = round(0.55 * lab_sim + 0.45 * spatial_sim, 4)

    saved_diff = None
    if diff_out:
        delta = np.linalg.norm(p_lab - t_lab, axis=-1)
        delta_s = gaussian_filter(delta, sigma=2.0)
        heat = np.clip(delta_s / 90.0, 0.0, 1.0)
        cmap = np.zeros((sh, sw, 3), dtype=np.float32)
        cmap[:, :, 0] = np.clip((heat - 0.35) * 1.85, 0.0, 1.0) * 255.0
        cmap[:, :, 1] = np.clip(1.0 - np.abs(heat - 0.5) * 2.1, 0.0, 1.0) * 235.0
        cmap[:, :, 2] = np.clip((0.65 - heat) * 1.85, 0.0, 1.0) * 255.0
        blend = np.clip(p_small.astype(np.float32) * 0.45 + cmap * 0.55, 0, 255).astype(np.uint8)

        bar_h = 28
        gap = 6
        canvas = Image.new("RGB", (sw * 3 + gap * 2, sh + bar_h), (20, 20, 24))
        canvas.paste(Image.fromarray(t_small, "RGB"), (0, bar_h))
        canvas.paste(Image.fromarray(p_small, "RGB"), (sw + gap, bar_h))
        canvas.paste(Image.fromarray(blend, "RGB"), ((sw + gap) * 2, bar_h))
        dr = ImageDraw.Draw(canvas)
        dr.text((8, 7), "North Star Visual Target", fill=(235, 225, 195))
        dr.text((sw + gap + 8, 7), "Compiled Desktop Preview", fill=(235, 235, 235))
        dr.text(
            ((sw + gap) * 2 + 8, 7),
            f"Target Fidelity={score:.3f} (Lab={lab_sim:.2f}, Spatial={spatial_sim:.2f})",
            fill=(255, 210, 130),
        )
        os.makedirs(os.path.dirname(os.path.abspath(diff_out)), exist_ok=True)
        canvas.save(diff_out)
        saved_diff = diff_out.replace("\\", "/")

    return {
        "available": True,
        "target_path": target_path.replace("\\", "/"),
        "score": score,
        "lab_similarity": round(lab_sim, 4),
        "lab_distance": round(lab_dist, 4),
        "spatial_correlation": round(spatial_sim, 4),
        "pearson_r": round(corr, 4),
        "ml_similarity": ml_sim,
        "target_diff": saved_diff,
    }


def _estimate_pixel_calm_share(desktop_img):
    """Estimate fraction of visually calm (low-gradient, low-variance) area on a rendered desktop image."""
    if desktop_img is None:
        return None
    if isinstance(desktop_img, str):
        if not os.path.isfile(desktop_img):
            return None
        im = Image.open(desktop_img).convert("RGB")
    else:
        im = desktop_img.convert("RGB")
    arr = np.asarray(im.resize((320, 180), Image.LANCZOS), dtype=np.float32)
    lum = _luminance(arr)
    gmag = np.hypot(sobel(lum, axis=1) / 8.0, sobel(lum, axis=0) / 8.0)
    mean_l = uniform_filter(lum, size=9)
    mean_l2 = uniform_filter(lum * lum, size=9)
    local_std = np.sqrt(np.maximum(mean_l2 - mean_l * mean_l, 0.0))
    calm = (gmag < 4.5) & (local_std < 10.0)
    return round(float(calm.mean()), 4)


def check_composition_craft(spec, desktop_img=None, identity=None, target_diff_out=None, use_ml=True):
    """Run all 5 Parallax UI v11 human-craft composition checks on a screen spec (+ optional preview & identity):
      1. Anti-Dashboard / Box-Slop Detector (`box_slop`)
      2. Focal Dominance Ratio (`focal_dominance`)
      3. Breathing Space / Negative Space (`breathing_space`)
      4. Bare-Archetype Hero Ban (`bare_archetype`)
      5. North Star Visual Target Fidelity (`target_fidelity`)
    """
    spec = spec or {}
    quality = str(spec.get("quality") or "prop").strip().lower()
    is_hero = quality in ("hero", "aaa")
    screen_type = str(spec.get("screen_type") or "").strip().lower()
    is_inventory = screen_type in INVENTORY_SCREEN_TYPES
    ident_name = spec.get("identity") or (identity.get("name") if isinstance(identity, dict) else None) or "<identity>"

    vp_w, vp_h = 1920.0, 1080.0
    tree, has_explicit_layout = _resolve_layout_tree(spec, vp_w=vp_w, vp_h=vp_h)

    # --- 1. Anti-Dashboard / Box-Slop Detector ---
    bordered_containers = []
    max_nesting_depth = 0
    max_sibling_bordered = 0

    def walk_boxes(entry, b_depth):
        nonlocal max_nesting_depth, max_sibling_bordered
        if entry is None:
            return
        is_box = _is_bordered_container(entry, vp_w, vp_h)
        cur_depth = b_depth + 1 if is_box else b_depth
        if is_box:
            bordered_containers.append({"node": entry["path"], "type": entry["type"], "depth": cur_depth})
            if cur_depth > max_nesting_depth:
                max_nesting_depth = cur_depth
        sib_boxes = sum(1 for c in entry["children"] if _is_bordered_container(c, vp_w, vp_h))
        if sib_boxes > max_sibling_bordered:
            max_sibling_bordered = sib_boxes
        for c in entry["children"]:
            walk_boxes(c, cur_depth)

    walk_boxes(tree, 0)
    bordered_count = len(bordered_containers)
    box_reasons = []
    if bordered_count > BOX_SLOP_MAX_PANELS:
        box_reasons.append(
            f"{bordered_count} bordered panel containers (>= {BOX_SLOP_MAX_PANELS + 1} boxed dashboard grid)"
        )
    if max_nesting_depth > BOX_SLOP_MAX_NESTING:
        box_reasons.append(
            f"bordered container nesting depth {max_nesting_depth} (> {BOX_SLOP_MAX_NESTING})"
        )
    box_flagged = len(box_reasons) > 0
    box_passed = (not box_flagged) or (not is_hero) or is_inventory
    box_slop = {
        "passed": bool(box_passed),
        "flagged": bool(box_flagged),
        "exempt_inventory": bool(is_inventory),
        "bordered_count": bordered_count,
        "max_nesting_depth": max_nesting_depth,
        "max_sibling_bordered": max_sibling_bordered,
        "containers": bordered_containers,
        "reasons": box_reasons,
    }

    # --- 2. Focal Dominance Ratio ---
    top_regions = []
    if tree is not None:
        container = tree
        # Unwrap a single full-screen or large outer wrapper box so we inspect the competing regions inside it
        for _ in range(2):
            non_bg = [
                c for c in container["children"]
                if c["node"].get("visible") is not False and not _is_backdrop_node(c, vp_w, vp_h)
            ]
            if len(non_bg) == 1 and non_bg[0]["children"] and non_bg[0]["area"] >= 0.60 * vp_w * vp_h:
                container = non_bg[0]
            else:
                break
        for c in container["children"]:
            if c["node"].get("visible") is False or _is_backdrop_node(c, vp_w, vp_h):
                continue
            if c["area"] >= 1600.0:
                top_regions.append({
                    "node": c["path"],
                    "type": c["type"],
                    "area": round(c["area"], 1),
                    "viewport_share": round(c["area"] / (vp_w * vp_h), 4),
                })
        top_regions.sort(key=lambda r: -r["area"])

    if len(top_regions) >= 2:
        dom_ratio = round(top_regions[0]["area"] / max(top_regions[1]["area"], 1.0), 3)
        tot_area = sum(r["area"] for r in top_regions)
        largest_share = round(top_regions[0]["area"] / max(tot_area, 1.0), 4)
        dom_flagged = dom_ratio < FOCAL_DOMINANCE_MIN_RATIO
        dom_passed = (not dom_flagged) or (not is_hero) or is_inventory
    else:
        dom_ratio = None
        largest_share = 1.0 if len(top_regions) == 1 else None
        dom_flagged = False
        dom_passed = True

    focal_dominance = {
        "passed": bool(dom_passed),
        "flagged": bool(dom_flagged),
        "ratio": dom_ratio,
        "min_ratio": FOCAL_DOMINANCE_MIN_RATIO,
        "largest_share": largest_share,
        "regions": top_regions[:8],
    }

    # --- 3. Breathing Space / Negative Space ---
    gw, gh = 192, 108
    occ = np.zeros((gh, gw), dtype=bool)
    rasterized_any = False

    def walk_occ(entry):
        nonlocal rasterized_any
        if entry is None or entry["node"].get("visible") is False:
            return
        if not entry["is_root"] and not _is_backdrop_node(entry, vp_w, vp_h):
            is_box = _is_bordered_container(entry, vp_w, vp_h)
            is_leaf_visual = (entry["type"] not in BOX_CONTAINER_TYPES) and (entry["w"] > 0 and entry["h"] > 0)
            if is_box or is_leaf_visual:
                x0 = max(0, min(gw, int(round(entry["x"] * gw / vp_w))))
                y0 = max(0, min(gh, int(round(entry["y"] * gh / vp_h))))
                x1 = max(0, min(gw, int(round((entry["x"] + entry["w"]) * gw / vp_w))))
                y1 = max(0, min(gh, int(round((entry["y"] + entry["h"]) * gh / vp_h))))
                if x1 > x0 and y1 > y0:
                    occ[y0:y1, x0:x1] = True
                    rasterized_any = True
        for c in entry["children"]:
            walk_occ(c)

    walk_occ(tree)
    pixel_calm = _estimate_pixel_calm_share(desktop_img)
    if has_explicit_layout and rasterized_any:
        layout_breathing = round(1.0 - float(occ.mean()), 4)
        breath_val = layout_breathing
        breath_flagged = breath_val < BREATHING_SPACE_MIN
        breath_passed = (not breath_flagged) or (not is_hero) or is_inventory
    else:
        layout_breathing = None
        breath_val = pixel_calm
        breath_flagged = False
        breath_passed = True

    breathing_space = {
        "passed": bool(breath_passed),
        "flagged": bool(breath_flagged),
        "breathing_space": breath_val,
        "layout_breathing": layout_breathing,
        "pixel_calm_share": pixel_calm,
        "min_required": BREATHING_SPACE_MIN,
    }

    # --- 4. Bare-Archetype Hero Ban ---
    bare_violations = []
    archetypes_checked = 0

    def walk_archetypes(entry):
        nonlocal archetypes_checked
        if entry is None or entry["node"].get("visible") is False:
            return
        if entry["type"] in ARCHETYPE_TYPES:
            archetypes_checked += 1
            node = entry["node"]
            has_art = any(_has_authored_art(node.get(slot)) for slot in ARCHETYPE_ART_SLOTS)
            if not has_art:
                bare_violations.append({
                    "node": entry["path"],
                    "type": entry["type"],
                    "fix": f"lune run kit ui archetype-art {ident_name} --archetype {entry['type']}",
                })
        for c in entry["children"]:
            walk_archetypes(c)

    walk_archetypes(tree)
    bare_flagged = len(bare_violations) > 0
    bare_passed = (not bare_flagged) or (not is_hero)
    bare_archetype = {
        "passed": bool(bare_passed),
        "flagged": bool(bare_flagged),
        "archetypes_checked": archetypes_checked,
        "violations": bare_violations,
    }

    # --- 5. North Star Visual Target Fidelity ---
    vt_path = None
    if isinstance(identity, dict):
        direction = identity.get("direction")
        if isinstance(direction, dict) and isinstance(direction.get("visual_target"), str):
            vt_path = direction["visual_target"]
        elif isinstance(identity.get("visual_target"), str):
            vt_path = identity["visual_target"]
    target_fidelity = compute_target_fidelity(desktop_img, vt_path, diff_out=target_diff_out, use_ml=use_ml)

    failures = []
    fixes = []
    if not box_slop["passed"]:
        failures.append("box_slop: " + "; ".join(box_slop["reasons"]))
        fixes.append("replace boxed dashboard sub-panels with a borderless hero stage (<= 3 bordered containers, nesting depth <= 2)")
    if not focal_dominance["passed"]:
        failures.append(
            f"focal_dominance: largest visual region is {dom_ratio}x the 2nd-largest (< {FOCAL_DOMINANCE_MIN_RATIO}x)"
        )
        fixes.append("establish one dominant hero focal region (>= 1.35x the 2nd-largest visual region)")
    if not breathing_space["passed"]:
        failures.append(f"breathing_space: {breath_val} calm negative space (< {BREATHING_SPACE_MIN})")
        fixes.append("remove wall-to-wall widget chrome so >= 22% of the hero screen breathes")
    if not bare_archetype["passed"]:
        offenders = ", ".join(f"{v['node']} ({v['type']})" for v in bare_violations[:4])
        failures.append(f"bare_archetype: {len(bare_violations)} bare archetype(s) without authored art slots ({offenders})")
        for v in bare_violations:
            if v["fix"] not in fixes:
                fixes.append(v["fix"])

    overall_passed = bool(
        box_slop["passed"] and focal_dominance["passed"] and breathing_space["passed"] and bare_archetype["passed"]
    )
    return {
        "passed": overall_passed,
        "quality": quality,
        "screen_type": screen_type or None,
        "box_slop": box_slop,
        "focal_dominance": focal_dominance,
        "breathing_space": breathing_space,
        "bare_archetype": bare_archetype,
        "target_fidelity": target_fidelity,
        "failures": failures,
        "fixes": fixes,
    }


# ---------------------------------------------------------------------------
# Full Screen Coherence Runner + CLI
# ---------------------------------------------------------------------------

def _is_hero_or_featured(node_path, piece_ref, spec):
    """Determine if a piece belongs to hero/focus or is a non-plate featured art piece."""
    hero_path = spec.get("hero") if isinstance(spec.get("hero"), str) else spec.get("focus")
    if hero_path and (node_path == hero_path or node_path.startswith(hero_path + ".") or hero_path.endswith("." + node_path)):
        return True
    # Also treat any bespoke art piece (non-plate furniture) as featured when quality is hero/aaa
    piece_name = piece_ref.split("/", 1)[1] if "/" in piece_ref else piece_ref
    if piece_name in R.PLATES:
        return False
    return True


def analyze_screen(screen, specs="assets/ui", art="assets/ui/art", ui="build/ui", refs_root=None, use_ml=True):
    """Run all coherence checks for <Screen> and return a structured report dict."""
    spec_path = os.path.join(specs, f"{screen}.json")
    if not os.path.isfile(spec_path):
        return None, f"coherence: no spec at {spec_path}"
    with open(spec_path, encoding="utf-8") as fh:
        spec = json.load(fh)
    ident_name = spec.get("identity")
    ident = None
    if ident_name:
        ip = os.path.join(specs, "identities", f"{ident_name}.json")
        if os.path.isfile(ip):
            with open(ip, encoding="utf-8") as fh:
                ident = json.load(fh)

    # Collect unique art pieces referenced by the spec
    seen = {}
    for node_path, idn, piece in R.pieces_of(spec):
        if piece is None:
            continue
        key = f"{idn}/{piece}"
        png_path = os.path.join(art, idn, f"{piece}.png")
        if not os.path.isfile(png_path):
            alt_png = os.path.join(ui, "art", idn, f"{piece}.png")
            if os.path.isfile(alt_png):
                png_path = alt_png
        if os.path.isfile(png_path):
            seen[key] = (node_path, png_path)

    # 1. Anti-PIL check on hero / featured pieces
    pil_results = []
    pil_flags = []
    for piece_ref, (node_path, png_path) in sorted(seen.items()):
        featured = _is_hero_or_featured(node_path, piece_ref, spec)
        res = detect_flat_primitive(png_path)
        entry = {"piece": piece_ref, "node": node_path, "featured": featured, **res}
        pil_results.append(entry)
        if featured and res["flagged"]:
            pil_flags.append(entry)

    # 2. Cross-piece lighting direction coherence
    expected_light = None
    if isinstance(ident, dict) and isinstance(ident.get("lighting"), dict):
        ang = ident["lighting"].get("angle")
        if isinstance(ang, (int, float)):
            # Convert identity lighting.angle (-45 = top-left) to screen vector (-135 = top-left)
            expected_light = ((float(ang) - 90.0 + 180.0) % 360.0) - 180.0
    lighting = check_lighting_coherence(
        [(k, v[1]) for k, v in sorted(seen.items())],
        expected_angle=expected_light,
    )

    # 3. Reference style distance & diffmap
    screen_img = None
    for cand in (os.path.join(ui, f"{screen}.desktop.png"), os.path.join(ui, f"{screen}.png")):
        if os.path.isfile(cand):
            screen_img = cand
            break
    ref_paths = []
    if isinstance(ident, dict):
        for r in ident.get("references") or []:
            if isinstance(r, dict) and r.get("image") and os.path.isfile(r["image"]):
                ref_paths.append(r["image"])
    if not ref_paths and ident_name:
        rdir = os.path.join(refs_root or os.path.join(specs, "refs"), ident_name)
        if os.path.isdir(rdir):
            for fn in sorted(os.listdir(rdir)):
                if fn.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                    ref_paths.append(os.path.join(rdir, fn))

    diffmap_out = os.path.join(ui, f"{screen}.diffmap.png") if (screen_img and ref_paths) else None
    if screen_img and ref_paths:
        style = reference_style_check(screen_img, ref_paths, diffmap_out=diffmap_out, use_ml=use_ml)
    else:
        style = {"available": False, "lab_distance": None, "texture_distance": None, "ml_similarity": None, "diffmap": None}

    # 4. Parallax UI v11 Composition Craft & North Star Visual Target Fidelity
    target_diff_out = os.path.join(ui, f"{screen}.target_diff.png")
    composition = check_composition_craft(
        spec,
        desktop_img=screen_img,
        identity=ident,
        target_diff_out=target_diff_out,
        use_ml=use_ml,
    )

    passed = (len(pil_flags) == 0) and bool(lighting["coherent"]) and bool(composition["passed"])
    report = {
        "schema": 1,
        "screen": screen,
        "status": "pass" if passed else "fail",
        "pieces_checked": len(seen),
        "pil_flags": pil_flags,
        "pil_results": pil_results,
        "lighting": lighting,
        "style": style,
        "composition": composition,
        "target_fidelity": composition["target_fidelity"],
        "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    return report, None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("screen")
    ap.add_argument("--specs", default="assets/ui")
    ap.add_argument("--art", default="assets/ui/art")
    ap.add_argument("--ui", default="build/ui")
    ap.add_argument("--refs", default=None)
    ap.add_argument("--no-ml", action="store_true", help="skip local DINOv2/SigLIP2 check (Lab + texture only)")
    a = ap.parse_args(argv)
    report, err = analyze_screen(
        a.screen, specs=a.specs, art=a.art, ui=a.ui, refs_root=a.refs, use_ml=not a.no_ml
    )
    if err:
        return emit("fail", err, f"check {a.specs}/{a.screen}.json")
    os.makedirs(a.ui, exist_ok=True)
    out_json = os.path.join(a.ui, f"{a.screen}.coherence.json")
    with open(out_json, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, indent=1)
    parts = [f"{report['pieces_checked']} piece(s)"]
    if report["pil_flags"]:
        names = ", ".join(p["piece"] for p in report["pil_flags"][:3])
        parts.append(f"ANTI-PIL FAIL: {len(report['pil_flags'])} flat-primitive piece(s) ({names})")
    else:
        parts.append("anti-PIL ok")
    if not report["lighting"]["coherent"]:
        parts.append(f"LIGHTING CONFLICT: {report['lighting']['max_spread_deg']} deg spread (> {LIGHT_MAX_SPREAD_DEG} deg)")
    else:
        parts.append(f"lighting ok (spread {report['lighting']['max_spread_deg']} deg)")
    if report["style"].get("available"):
        parts.append(f"ref Lab dist {report['style']['lab_distance']}")
    comp = report.get("composition") or {}
    if comp and not comp.get("passed", True):
        parts.append("COMPOSITION FAIL: " + "; ".join(comp.get("failures") or []))
    elif comp:
        parts.append("composition ok")
    tf = comp.get("target_fidelity") or {}
    if tf.get("available"):
        parts.append(f"target fidelity {tf['score']:.3f}")
    summary = f"coherence {a.screen}: " + "; ".join(parts)
    if report["status"] == "pass":
        next_act = (f"inspect {report['style']['diffmap']} and proceed to look/judge"
                    if report["style"].get("diffmap") else "proceed to look/judge")
    else:
        fixes = []
        if report["pil_flags"]:
            fixes.append(f"replace flat PIL piece(s) ({report['pil_flags'][0]['piece']}) via svg / paint / render / typecraft")
        if not report["lighting"]["coherent"]:
            fixes.append(f"harmonize key-light angle across pieces (kit ui relight {a.screen})")
        for fx in comp.get("fixes") or []:
            if fx not in fixes:
                fixes.append(fx)
        next_act = "; ".join(fixes)
    return emit(
        report["status"],
        summary,
        next_act,
        report=out_json.replace("\\", "/"),
        pil_flags=len(report["pil_flags"]),
        lighting_spread=report["lighting"]["max_spread_deg"],
        diffmap=report["style"].get("diffmap"),
        composition_passed=bool(comp.get("passed", True)),
        box_slop=not bool((comp.get("box_slop") or {}).get("passed", True)),
        bare_archetypes=len((comp.get("bare_archetype") or {}).get("violations") or []),
        target_fidelity=tf.get("score"),
        target_diff=tf.get("target_diff"),
    )


if __name__ == "__main__":
    raise SystemExit(main())
