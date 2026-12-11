"""coherence.py — Anti-AI-Slop & Cross-Piece Craft Critic (Parallax UI v9, Pillar 5).

    python kit/ui/coherence.py <Screen> [--specs assets/ui] [--art assets/ui/art] [--ui build/ui]
                                        [--refs assets/ui/refs] [--no-ml]

Three automated craft critics:
  1. Anti-PIL / Flat-Primitive Detector: inspects hero/featured art PNGs for flat-histogram plateaus,
     zero micro-texture interiors, and uniform-width programmer-art line fingerprints.
  2. Cross-Piece Lighting Direction Coherence: estimates dominant shading light vector per piece
     (normal-proxy Lambertian regression + interior luminance gradient + bright/dark centroid) and flags
     pieces whose key light conflicts (> 75 deg spread).
  3. Reference Style Distance & Diffmap: compares the rendered screen against identity reference crops
     using CIE Lab color-distribution distance + patch texture similarity (+ local DINOv2/SigLIP 2 cosine
     when cached locally) and writes <ui>/<Screen>.diffmap.png + <ui>/<Screen>.coherence.json.
"""
import argparse
import json
import math
import os
import sys
import time

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import binary_erosion, distance_transform_edt, gaussian_filter, laplace, sobel

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import routes as R  # noqa: E402

LIGHT_MAX_SPREAD_DEG = 75.0
PIL_FLAG_THRESHOLD = 0.62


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

    passed = (len(pil_flags) == 0) and bool(lighting["coherent"])
    report = {
        "schema": 1,
        "screen": screen,
        "status": "pass" if passed else "fail",
        "pieces_checked": len(seen),
        "pil_flags": pil_flags,
        "pil_results": pil_results,
        "lighting": lighting,
        "style": style,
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
        next_act = "; ".join(fixes)
    return emit(
        report["status"],
        summary,
        next_act,
        report=out_json.replace("\\", "/"),
        pil_flags=len(report["pil_flags"]),
        lighting_spread=report["lighting"]["max_spread_deg"],
        diffmap=report["style"].get("diffmap"),
    )


if __name__ == "__main__":
    raise SystemExit(main())
