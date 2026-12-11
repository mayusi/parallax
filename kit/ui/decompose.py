"""decompose.py — interactive UI layer splitter via SAM 3 / SAM 2.1 / deterministic heuristic (Parallax UI v9, Pillar 3).

Splits a painted hero UI piece (gauge, tarot card, emblem, relic panel) into clean interactive RGBA layers
(<piece>_<part>.png) + exact pixel & normalized bounding rects/centers (<piece>.anchors.json) + optional
inpainted empty wells (--inpaint-wells) + provenance sidecar (<piece>.decompose.json).

    python kit/ui/decompose.py <identity>/<piece> --from <painted.png> \\
        --parts frame,glass,well,emblem [--boxes <json>] [--inpaint-wells] \\
        [--backend auto|sam3|sam2|heuristic] [--full-canvas] [--min-area 24] [--art assets/ui/art]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np
from PIL import Image
from scipy import ndimage

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(HERE)
ROOT = os.path.dirname(KIT)

PART_PROMPTS: Dict[str, str] = {
    "frame": "ornate outer frame border bezel",
    "border": "outer border trim frame",
    "bezel": "metallic bezel housing rim",
    "housing": "outer mechanical housing casing",
    "glass": "glass lens specular sheen reflection pane",
    "lens": "circular glass lens crystal dome",
    "well": "dark recessed gauge slot well trough",
    "fill_well": "dark recessed fill bar well slot",
    "slot": "recessed dark interior slot well",
    "emblem": "central crest emblem medallion badge ornament",
    "crest": "ornamental crest emblem",
    "badge": "insignia badge icon medallion",
    "gem": "faceted glowing gemstone jewel",
    "needle": "gauge pointer indicator needle",
}

FRAME_ROLES = {"frame", "border", "bezel", "housing", "trim", "rim", "casing"}
WELL_ROLES = {"well", "fill_well", "slot", "cavity", "recess", "track", "trough", "bar_well"}
GLASS_ROLES = {"glass", "lens", "sheen", "glare", "highlight", "overlay", "pane", "dome", "crystal"}
EMBLEM_ROLES = {"emblem", "crest", "badge", "icon", "medallion", "gem", "jewel", "seal", "sigil", "ornament"}


def cache_root() -> str:
    return os.environ.get("ROBLOX_KIT_CACHE") or os.path.join(os.path.expanduser("~"), ".cache", "roblox-kit")


def models_root(override: Optional[str] = None) -> str:
    if override:
        return override
    return os.environ.get("KIT_MODELS") or os.path.join(cache_root(), "models")


def env_python(env_name: str) -> str:
    base = os.path.join(cache_root(), "envs", env_name)
    cand = os.path.join(base, "Scripts", "python.exe") if os.name == "nt" else os.path.join(base, "bin", "python")
    return cand if os.path.isfile(cand) else sys.executable


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_parts(raw: str) -> List[Tuple[str, str]]:
    """Parse 'frame,glass,well:dark gauge slot,emblem' -> [(part_name, text_prompt), ...]."""
    out: List[Tuple[str, str]] = []
    seen = set()
    for item in (raw or "").split(","):
        tok = item.strip()
        if not tok:
            continue
        if ":" in tok:
            name, prompt = tok.split(":", 1)
            name, prompt = name.strip(), prompt.strip()
        else:
            name = tok
            prompt = PART_PROMPTS.get(name.lower(), name.replace("_", " "))
        if not name or name in seen:
            continue
        seen.add(name)
        out.append((name, prompt or name))
    return out


def load_boxes(raw_boxes: Optional[str], width: int, height: int) -> Dict[str, Dict[str, Any]]:
    """Parse --boxes (path to JSON file OR inline JSON string) into normalized pixel hints per part.

    Accepts:
      {"frame": [x0, y0, x1, y1], ...}  (pixel ints OR 0..1 normalized floats)
      {"emblem": {"box": [...], "points": [[x, y]], "negatives": [[x, y]]}}
    """
    if not raw_boxes:
        return {}
    if os.path.isfile(raw_boxes):
        with open(raw_boxes, encoding="utf-8") as fh:
            data = json.load(fh)
    else:
        data = json.loads(raw_boxes)
    if not isinstance(data, dict):
        raise ValueError("--boxes must decode to a JSON object mapping part names to boxes/hints")

    def to_px_box(b: Sequence[float]) -> List[int]:
        if len(b) != 4:
            raise ValueError(f"box must have 4 values [x0, y0, x1, y1], got {b!r}")
        x0, y0, x1, y1 = [float(v) for v in b]
        if max(abs(x0), abs(y0), abs(x1), abs(y1)) <= 1.0 + 1e-6:
            x0, x1 = x0 * width, x1 * width
            y0, y1 = y0 * height, y1 * height
        ix0 = max(0, min(width - 1, int(round(min(x0, x1)))))
        iy0 = max(0, min(height - 1, int(round(min(y0, y1)))))
        ix1 = max(ix0 + 1, min(width, int(round(max(x0, x1)))))
        iy1 = max(iy0 + 1, min(height, int(round(max(y0, y1)))))
        return [ix0, iy0, ix1, iy1]

    def to_px_pts(pts: Sequence[Sequence[float]]) -> List[List[int]]:
        out_pts = []
        for p in pts:
            px, py = float(p[0]), float(p[1])
            if max(abs(px), abs(py)) <= 1.0 + 1e-6:
                px, py = px * width, py * height
            out_pts.append([max(0, min(width - 1, int(round(px)))), max(0, min(height - 1, int(round(py))))])
        return out_pts

    parsed: Dict[str, Dict[str, Any]] = {}
    for name, spec in data.items():
        if isinstance(spec, (list, tuple)):
            parsed[name] = {"box": to_px_box(spec)}
        elif isinstance(spec, dict):
            entry: Dict[str, Any] = {}
            if "box" in spec and spec["box"] is not None:
                entry["box"] = to_px_box(spec["box"])
            if "points" in spec and spec["points"]:
                entry["points"] = to_px_pts(spec["points"])
            if "negatives" in spec and spec["negatives"]:
                entry["negatives"] = to_px_pts(spec["negatives"])
            parsed[name] = entry
    return parsed


def _has_model(name: str, mroot: str) -> bool:
    folder = os.path.join(mroot, name)
    if not os.path.isdir(folder):
        return False
    return any(
        os.path.isfile(os.path.join(folder, f))
        for f in ("model.safetensors", "config.json", "model.pt")
    )


def _cuda_available() -> bool:
    if os.environ.get("KIT_FORCE_CPU") == "1":
        return False
    try:
        import torch  # noqa: PLC0415

        return bool(torch.cuda.is_available())
    except Exception:  # noqa: BLE001
        return False


def refine_mask(
    raw_mask: np.ndarray,
    src_alpha: np.ndarray,
    min_area: int = 24,
    alpha_threshold: int = 16,
) -> np.ndarray:
    """Clean a boolean part mask with cv2/scipy morphology while strictly respecting source alpha."""
    fg = src_alpha > alpha_threshold
    m = (np.asarray(raw_mask, dtype=bool) & fg).astype(np.uint8)
    if int(m.sum()) == 0:
        return np.zeros_like(fg, dtype=bool)

    k3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    closed = cv2.morphologyEx(m, cv2.MORPH_CLOSE, k3, iterations=1)
    opened = cv2.morphologyEx(closed, cv2.MORPH_OPEN, k3, iterations=1)
    # Keep closed if opening erased a thin valid stroke completely
    clean = opened if int(opened.sum()) >= max(8, int(m.sum() * 0.25)) else closed
    clean = (clean > 0) & fg

    # Drop tiny speckle islands below min_area (keep largest component always)
    labeled, n_comp = ndimage.label(clean)
    if n_comp > 1:
        sizes = ndimage.sum(clean, labeled, range(1, n_comp + 1))
        max_sz = float(np.max(sizes))
        keep = np.zeros_like(clean, dtype=bool)
        for cid, sz in enumerate(sizes, start=1):
            if sz >= min_area or sz == max_sz:
                keep |= labeled == cid
        clean = keep

    return clean & fg


def _rgb_to_lab_u8(rgb: np.ndarray) -> np.ndarray:
    """Convert uint8 RGB image (H, W, 3) to float32 CIE L*a*b* (L in 0..100, a/b in -128..127)."""
    lab = cv2.cvtColor(rgb.astype(np.uint8), cv2.COLOR_RGB2LAB).astype(np.float32)
    lab[..., 0] = lab[..., 0] * (100.0 / 255.0)
    lab[..., 1] = lab[..., 1] - 128.0
    lab[..., 2] = lab[..., 2] - 128.0
    return lab


def _segment_heuristic(
    rgba: np.ndarray,
    parts: Sequence[Tuple[str, str]],
    boxes: Dict[str, Dict[str, Any]],
    min_area: int = 24,
) -> Dict[str, Tuple[np.ndarray, float]]:
    """Deterministic Lab + connected-component + spatial topology UI part splitter (CPU, fast)."""
    H, W = rgba.shape[:2]
    rgb = rgba[..., :3]
    alpha = rgba[..., 3]
    fg = alpha > 16
    results: Dict[str, Tuple[np.ndarray, float]] = {}

    if int(fg.sum()) < 8:
        for name, _ in parts:
            results[name] = (np.zeros((H, W), dtype=bool), 0.0)
        return results

    # 1. Handle box-guided parts first
    unboxed: List[Tuple[str, str]] = []
    for name, prompt in parts:
        hint = boxes.get(name)
        if hint and "box" in hint:
            x0, y0, x1, y1 = hint["box"]
            box_mask = np.zeros((H, W), dtype=bool)
            box_mask[y0:y1, x0:x1] = True
            region = box_mask & fg
            # If points are given inside the box, pick connected component(s) matching color near points
            if hint.get("points") and int(region.sum()) > 0:
                lab = _rgb_to_lab_u8(rgb)
                pt_labs = np.array([lab[py, px] for px, py in hint["points"]], dtype=np.float32)
                d_pos = np.min(np.linalg.norm(lab[:, :, None, :] - pt_labs[None, None, :, :], axis=-1), axis=-1)
                if hint.get("negatives"):
                    neg_labs = np.array([lab[py, px] for px, py in hint["negatives"]], dtype=np.float32)
                    d_neg = np.min(np.linalg.norm(lab[:, :, None, :] - neg_labs[None, None, :, :], axis=-1), axis=-1)
                    region = region & (d_pos < d_neg)
                else:
                    region = region & (d_pos < 28.0)
            refined = refine_mask(region, alpha, min_area=min_area)
            conf = 0.92 if int(refined.sum()) > 0 else 0.0
            results[name] = (refined, conf)
        else:
            unboxed.append((name, prompt))

    if not unboxed:
        return results

    # 2. Cluster foreground pixels in Lab color space into distinct regions
    lab = _rgb_to_lab_u8(rgb)
    ys, xs = np.nonzero(fg)
    fg_lab = lab[ys, xs]  # (N, 3)

    # Number of clusters: at least len(unboxed), capped cleanly so over-fragmentation doesn't shatter solid parts
    n_fg = len(ys)
    k = max(len(unboxed), 4)
    k = min(k, max(1, n_fg // max(min_area, 16)), 8)

    if k <= 1:
        cluster_masks = [fg.copy()]
    else:
        cv2.setRNGSeed(42)
        criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 40, 0.25)
        # Weight L, a, b equally for vivid vs dark vs bright separation
        samples = np.ascontiguousarray(fg_lab, dtype=np.float32)
        _compact, labels, _centers = cv2.kmeans(
            samples, k, None, criteria, attempts=3, flags=cv2.KMEANS_PP_CENTERS
        )
        labels_flat = labels.ravel()
        cluster_masks = []
        for cid in range(k):
            cm = np.zeros((H, W), dtype=bool)
            sel = labels_flat == cid
            if int(sel.sum()) >= max(8, min_area // 2):
                cm[ys[sel], xs[sel]] = True
                cluster_masks.append(cm)

    if not cluster_masks:
        cluster_masks = [fg.copy()]

    # Compute spatial topology features for each cluster
    # Outer silhouette boundary band (pixels within ~6% of foreground diameter from exterior)
    fg_ys, fg_xs = ys, xs
    fg_w = max(1, int(fg_xs.max() - fg_xs.min() + 1))
    fg_h = max(1, int(fg_ys.max() - fg_ys.min() + 1))
    fg_cx = 0.5 * (fg_xs.min() + fg_xs.max())
    fg_cy = 0.5 * (fg_ys.min() + fg_ys.max())
    fg_diag = max(1.0, float(np.hypot(fg_w, fg_h)))

    # If the entire image is opaque (no transparent border), treat image edges as exterior
    if fg.all():
        pad_fg = np.pad(fg, 1, mode="constant", constant_values=False)
        dist_ext = ndimage.distance_transform_edt(pad_fg)[1:-1, 1:-1]
    else:
        dist_ext = ndimage.distance_transform_edt(fg)
    outer_band = fg & (dist_ext <= max(3.0, 0.05 * min(fg_w, fg_h)))

    feats: List[Dict[str, Any]] = []
    for idx, cm in enumerate(cluster_masks):
        cys, cxs = np.nonzero(cm)
        area = float(len(cys))
        clab = lab[cys, cxs]
        mean_l = float(np.mean(clab[:, 0]))
        mean_chroma = float(np.mean(np.hypot(clab[:, 1], clab[:, 2])))
        # Saturation in HSV-like ratio
        sat = mean_chroma / max(mean_l + 20.0, 1.0)
        boundary_touch = float((cm & outer_band).sum()) / max(float(outer_band.sum()), 1.0)
        span_ratio = float(
            ((cxs.max() - cxs.min() + 1) * (cys.max() - cys.min() + 1)) / max(float(fg_w * fg_h), 1.0)
        )
        cx, cy = float(np.mean(cxs)), float(np.mean(cys))
        center_dist = float(np.hypot(cx - fg_cx, cy - fg_cy)) / (0.5 * fg_diag)
        # Coolness (negative b* -> bluish/cyan glass sheen)
        cool_bonus = float(np.clip(-np.mean(clab[:, 2]) / 40.0, 0.0, 1.0))
        feats.append(
            {
                "idx": idx,
                "mask": cm,
                "area": area,
                "area_frac": area / max(float(n_fg), 1.0),
                "mean_l": mean_l,
                "mean_chroma": mean_chroma,
                "sat": sat,
                "boundary_touch": boundary_touch,
                "span_ratio": span_ratio,
                "center_dist": center_dist,
                "cool_bonus": cool_bonus,
            }
        )

    def role_score(part_name: str, f: Dict[str, Any]) -> float:
        low = part_name.lower()
        l_norm = f["mean_l"] / 100.0
        ch_norm = min(1.0, f["mean_chroma"] / 70.0)
        interior = 1.0 - min(1.0, f["boundary_touch"] * 2.5)
        if low in FRAME_ROLES or any(r in low for r in FRAME_ROLES):
            return 2.4 * f["boundary_touch"] + 1.2 * f["span_ratio"] + 0.6 * f["area_frac"]
        if low in WELL_ROLES or any(r in low for r in WELL_ROLES):
            return 2.2 * (1.0 - l_norm) + 1.1 * interior - 0.8 * ch_norm
        if low in GLASS_ROLES or any(r in low for r in GLASS_ROLES):
            return 2.0 * l_norm + 0.9 * interior + 0.5 * f["cool_bonus"] - 0.6 * ch_norm
        if low in EMBLEM_ROLES or any(r in low for r in EMBLEM_ROLES):
            return 2.2 * ch_norm + 0.8 * interior + 0.5 * (1.0 - min(1.0, f["center_dist"]))
        # Generic part name: prefer larger remaining cluster
        return 1.0 * f["area_frac"] + 0.3 * ch_norm

    # Assign semantic roles first (frame -> well -> emblem -> glass -> generic) for best exclusivity
    def priority(item: Tuple[str, str]) -> int:
        low = item[0].lower()
        if low in FRAME_ROLES or any(r in low for r in FRAME_ROLES):
            return 0
        if low in WELL_ROLES or any(r in low for r in WELL_ROLES):
            return 1
        if low in EMBLEM_ROLES or any(r in low for r in EMBLEM_ROLES):
            return 2
        if low in GLASS_ROLES or any(r in low for r in GLASS_ROLES):
            return 3
        return 4

    used_clusters: set[int] = set()
    for name, _prompt in sorted(unboxed, key=priority):
        avail = [f for f in feats if f["idx"] not in used_clusters]
        pool = avail if avail else feats
        best = max(pool, key=lambda f: role_score(name, f))
        used_clusters.add(best["idx"])
        refined = refine_mask(best["mask"], alpha, min_area=min_area)
        conf = float(np.clip(0.55 + 0.35 * (role_score(name, best) / 3.0), 0.35, 0.95))
        results[name] = (refined, round(conf, 3))

    return results


def _segment_sam3(
    src_path: str,
    rgba: np.ndarray,
    parts: Sequence[Tuple[str, str]],
    min_area: int = 24,
    models_dir: Optional[str] = None,
) -> Dict[str, Tuple[np.ndarray, float]]:
    """Run SAM 3 text-prompted segmentation via kit/gen/vision2.py in the trellis2 venv."""
    H, W = rgba.shape[:2]
    alpha = rgba[..., 3]
    tmp_dir = tempfile.mkdtemp(prefix="kit_ui_sam3_")
    try:
        out_png = os.path.join(tmp_dir, "parts.png")
        masks_npz = os.path.join(tmp_dir, "masks.npz")
        vision2 = os.path.join(KIT, "gen", "vision2.py")
        cmd = [env_python("trellis2"), vision2, "parts", src_path, "-o", out_png, "--masks", masks_npz, "--min", "0.35"]
        for _name, prompt in parts:
            cmd += ["--text", prompt]
        env = os.environ.copy()
        if models_dir:
            env["KIT_MODELS"] = models_dir
        res = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if res.returncode != 0 or not os.path.isfile(masks_npz):
            raise RuntimeError(f"SAM 3 failed (exit {res.returncode}): {(res.stdout or '')[-250:]} {(res.stderr or '')[-250:]}")
        data = np.load(masks_npz, allow_pickle=False)
        masks_arr = data["masks"]
        scores_arr = data["scores"]
        texts_arr = data["texts"]
        out: Dict[str, Tuple[np.ndarray, float]] = {}
        for name, prompt in parts:
            combined = np.zeros((H, W), dtype=bool)
            best_score = 0.0
            for m, s, t in zip(masks_arr, scores_arr, texts_arr):
                if str(t) == prompt:
                    combined |= m.astype(bool)
                    best_score = max(best_score, float(s))
            refined = refine_mask(combined, alpha, min_area=min_area)
            out[name] = (refined, round(best_score, 3))
        return out
    finally:
        import shutil

        shutil.rmtree(tmp_dir, ignore_errors=True)


def _segment_sam2(
    rgba: np.ndarray,
    parts: Sequence[Tuple[str, str]],
    boxes: Dict[str, Dict[str, Any]],
    min_area: int = 24,
) -> Dict[str, Tuple[np.ndarray, float]]:
    """Run SAM 2.1 box/point segmentation via kit/vision/run.py (auto-seeding missing boxes via heuristic)."""
    vision_dir = os.path.join(KIT, "vision")
    if vision_dir not in sys.path:
        sys.path.insert(0, vision_dir)
    import run as V  # noqa: PLC0415

    V.ensure("sam2.1-hiera-small")
    rgb_img = Image.fromarray(rgba[..., :3], "RGB")
    alpha = rgba[..., 3]

    # Seed any parts lacking explicit boxes/points with heuristic centroids/boxes
    missing_parts = [p for p in parts if p[0] not in boxes]
    seed_masks = _segment_heuristic(rgba, missing_parts, {}, min_area=min_area) if missing_parts else {}

    out: Dict[str, Tuple[np.ndarray, float]] = {}
    for name, _prompt in parts:
        hint = boxes.get(name, {})
        box = hint.get("box")
        pts = hint.get("points")
        negs = hint.get("negatives")
        if not box and not pts and name in seed_masks:
            sm = seed_masks[name][0]
            ys, xs = np.nonzero(sm)
            if len(xs) > 0:
                box = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
                pts = [[int(round(float(np.mean(xs)))), int(round(float(np.mean(ys))))]]
        if not box and not pts:
            out[name] = (np.zeros(alpha.shape, dtype=bool), 0.0)
            continue
        raw_m, score = V.mask(rgb_img, points=pts, negatives=negs, box=box)
        refined = refine_mask(raw_m, alpha, min_area=min_area)
        out[name] = (refined, round(float(score), 3))
    return out


def inpaint_wells_image(
    rgba: np.ndarray,
    well_mask: np.ndarray,
    use_qwen: bool = False,
) -> Image.Image:
    """Create a clean empty-well base plate by inpainting well_mask inside the piece silhouette."""
    rgb = rgba[..., :3].copy()
    alpha = rgba[..., 3].copy()
    mask_u8 = (well_mask.astype(np.uint8)) * 255
    if int(mask_u8.sum()) == 0:
        return Image.fromarray(rgba, "RGBA")

    if use_qwen:
        try:
            tmp_dir = tempfile.mkdtemp(prefix="kit_ui_inpaint_")
            try:
                src_p = os.path.join(tmp_dir, "src.png")
                out_p = os.path.join(tmp_dir, "out.png")
                Image.fromarray(rgb, "RGB").save(src_p)
                qwen_script = os.path.join(KIT, "gen", "qwen_edit.py")
                cmd = [
                    sys.executable,
                    qwen_script,
                    "edit",
                    src_p,
                    "--prompt",
                    "empty recessed dark gauge well interior, smooth clean socket background, keep outer frame identical",
                    "-o",
                    out_p,
                ]
                res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
                if res.returncode == 0 and os.path.isfile(out_p):
                    edited = np.asarray(Image.open(out_p).convert("RGB").resize((rgb.shape[1], rgb.shape[0]), Image.LANCZOS))
                    # Blend only inside the well mask to preserve outer frame pixels verbatim
                    m3 = (well_mask)[..., None]
                    blended = np.where(m3, edited, rgb)
                    return Image.fromarray(np.dstack([blended, alpha]), "RGBA")
            finally:
                import shutil

                shutil.rmtree(tmp_dir, ignore_errors=True)
        except Exception:  # noqa: BLE001 — fall through to fast OpenCV inpainting
            pass

    # Deterministic OpenCV Telea inpainting (dilate mask slightly to avoid dark rim fringe)
    k5 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    dilated = cv2.dilate(mask_u8, k5, iterations=1)
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    inpainted_bgr = cv2.inpaint(bgr, dilated, inpaintRadius=5, flags=cv2.INPAINT_TELEA)
    inpainted_rgb = cv2.cvtColor(inpainted_bgr, cv2.COLOR_BGR2RGB)
    # Apply only inside well mask & preserve exact source alpha
    out_rgb = np.where(well_mask[..., None], inpainted_rgb, rgb)
    return Image.fromarray(np.dstack([out_rgb, alpha]), "RGBA")


def decompose_piece(
    target: str,
    from_path: str,
    parts_spec: str,
    boxes_raw: Optional[str] = None,
    inpaint_wells: bool = False,
    backend: str = "auto",
    full_canvas: bool = False,
    min_area: int = 24,
    art_root: str = "assets/ui/art",
    models_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Programmatic API for interactive UI layer decomposition."""
    t0 = time.time()
    if "/" not in target:
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"decompose: target must be <identity>/<piece> (got {target!r})",
            "next_action": "python kit/ui/decompose.py <identity>/<piece> --from <painted.png> --parts frame,glass,well,emblem",
        }
    ident, piece = target.split("/", 1)
    ident, piece = ident.strip(), piece.strip()
    if not ident or not piece:
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"decompose: empty identity or piece name in {target!r}",
            "next_action": "python kit/ui/decompose.py <identity>/<piece> --from <painted.png> --parts frame,well",
        }
    if not from_path or not os.path.isfile(from_path):
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"decompose: --from image not found: {from_path}",
            "next_action": "pass an existing painted PNG to --from",
        }

    parts = parse_parts(parts_spec)
    if not parts:
        return {
            "schema": 1,
            "status": "fail",
            "summary": "decompose: --parts must name at least one interactive layer (e.g. frame,glass,well,emblem)",
            "next_action": f"python kit/ui/decompose.py {target} --from {from_path} --parts frame,glass,well,emblem",
        }

    with Image.open(from_path) as im:
        rgba = np.asarray(im.convert("RGBA"), dtype=np.uint8)
    H, W = rgba.shape[:2]

    try:
        boxes = load_boxes(boxes_raw, W, H)
    except Exception as exc:  # noqa: BLE001
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"decompose: invalid --boxes JSON: {exc}",
            "next_action": 'pass a JSON file or inline JSON like \'{"well": [40, 40, 200, 120]}\'',
        }

    mroot = models_root(models_dir)
    backend_used = backend
    part_masks: Dict[str, Tuple[np.ndarray, float]]

    if backend == "sam3":
        if not _has_model("sam3", mroot):
            return {
                "schema": 1,
                "status": "fail",
                "summary": "decompose: SAM 3 model is not cached locally",
                "next_action": "lune run kit vision setup sam3   (or pass --backend heuristic / sam2)",
            }
        try:
            part_masks = _segment_sam3(from_path, rgba, parts, min_area=min_area, models_dir=mroot)
        except Exception as exc:  # noqa: BLE001
            return {
                "schema": 1,
                "status": "fail",
                "summary": f"decompose: SAM 3 backend failed: {exc}",
                "next_action": "check CUDA / sam3 weights or pass --backend heuristic",
            }
    elif backend == "sam2":
        if not _has_model("sam2.1-hiera-small", mroot):
            return {
                "schema": 1,
                "status": "fail",
                "summary": "decompose: SAM 2.1 model is not cached locally",
                "next_action": "lune run kit vision setup sam2.1-hiera-small   (or pass --backend heuristic)",
            }
        try:
            part_masks = _segment_sam2(rgba, parts, boxes, min_area=min_area)
        except Exception as exc:  # noqa: BLE001
            return {
                "schema": 1,
                "status": "fail",
                "summary": f"decompose: SAM 2.1 backend failed: {exc}",
                "next_action": "check sam2.1 weights or pass --backend heuristic",
            }
    elif backend == "heuristic":
        part_masks = _segment_heuristic(rgba, parts, boxes, min_area=min_area)
    elif backend == "auto":
        part_masks = {}
        if _cuda_available() and _has_model("sam3", mroot) and not boxes:
            try:
                part_masks = _segment_sam3(from_path, rgba, parts, min_area=min_area, models_dir=mroot)
                backend_used = "sam3"
            except Exception:  # noqa: BLE001
                part_masks = {}
        if not part_masks and _cuda_available() and _has_model("sam2.1-hiera-small", mroot) and boxes:
            try:
                part_masks = _segment_sam2(rgba, parts, boxes, min_area=min_area)
                backend_used = "sam2"
            except Exception:  # noqa: BLE001
                part_masks = {}
        if not part_masks:
            part_masks = _segment_heuristic(rgba, parts, boxes, min_area=min_area)
            backend_used = "heuristic"
    else:
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"decompose: unsupported backend {backend!r} (choose auto|sam3|sam2|heuristic)",
            "next_action": "pass --backend auto|sam3|sam2|heuristic",
        }

    out_dir = os.path.join(art_root, ident)
    os.makedirs(out_dir, exist_ok=True)

    anchors_parts: Dict[str, Any] = {}
    outputs: Dict[str, str] = {}
    combined_wells = np.zeros((H, W), dtype=bool)

    for name, prompt in parts:
        mask, conf = part_masks.get(name, (np.zeros((H, W), dtype=bool), 0.0))
        part_file = f"{piece}_{name}.png"
        part_path = os.path.join(out_dir, part_file)

        # Build clean RGBA layer with strict alpha integrity (zero outside mask, source alpha inside)
        layer = np.zeros_like(rgba, dtype=np.uint8)
        layer[mask, :3] = rgba[mask, :3]
        layer[mask, 3] = rgba[mask, 3]

        ys, xs = np.nonzero(mask)
        if len(xs) > 0:
            x0, x1 = int(xs.min()), int(xs.max()) + 1
            y0, y1 = int(ys.min()), int(ys.max()) + 1
            bw, bh = x1 - x0, y1 - y0
            # Geometric center of bbox and centroid of mask
            cx = x0 + bw * 0.5
            cy = y0 + bh * 0.5
            area_px = int(len(xs))
            img_out = Image.fromarray(layer if full_canvas else layer[y0:y1, x0:x1], "RGBA")
            img_out.save(part_path)
            outputs[name] = part_path.replace("\\", "/")
            anchors_parts[name] = {
                "file": part_file,
                "prompt": prompt,
                "found": True,
                "pixel_rect": {"x": x0, "y": y0, "w": bw, "h": bh},
                "rect": [x0, y0, bw, bh],
                "norm_rect": {
                    "x": round(x0 / float(W), 6),
                    "y": round(y0 / float(H), 6),
                    "w": round(bw / float(W), 6),
                    "h": round(bh / float(H), 6),
                },
                "pixel_center": [round(cx, 2), round(cy, 2)],
                "norm_center": [round(cx / float(W), 6), round(cy / float(H), 6)],
                "area_px": area_px,
                "coverage": round(area_px / float(W * H), 6),
                "confidence": round(float(conf), 3),
                "layer_size": list(img_out.size),
            }
            if name.lower() in WELL_ROLES or any(r in name.lower() for r in WELL_ROLES):
                combined_wells |= mask
        else:
            # Write transparent 1x1 placeholder? Better: do not invent fake pixels; mark found=False
            anchors_parts[name] = {
                "file": None,
                "prompt": prompt,
                "found": False,
                "pixel_rect": None,
                "rect": None,
                "norm_rect": None,
                "pixel_center": None,
                "norm_center": None,
                "area_px": 0,
                "coverage": 0.0,
                "confidence": 0.0,
                "layer_size": None,
            }

    inpainted_path: Optional[str] = None
    if inpaint_wells and bool(combined_wells.any()):
        inpainted = inpaint_wells_image(rgba, combined_wells, use_qwen=(backend_used != "heuristic"))
        inpainted_path = os.path.join(out_dir, f"{piece}_inpainted.png")
        inpainted.save(inpainted_path)

    anchors_path = os.path.join(out_dir, f"{piece}.anchors.json")
    anchors_doc = {
        "schema": 1,
        "size": [W, H],
        "source": from_path.replace("\\", "/"),
        "parts": anchors_parts,
    }
    with open(anchors_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(anchors_doc, fh, indent=1)

    sidecar_path = os.path.join(out_dir, f"{piece}.decompose.json")
    sidecar_doc = {
        "schema": 1,
        "kind": "decompose",
        "identity": ident,
        "piece": piece,
        "from": from_path.replace("\\", "/"),
        "from_sha256": sha256_file(from_path),
        "backend": backend_used,
        "full_canvas": bool(full_canvas),
        "parts": [name for name, _ in parts],
        "found_count": sum(1 for v in anchors_parts.values() if v["found"]),
        "outputs": outputs,
        "anchors": anchors_path.replace("\\", "/"),
        "inpaint_wells": bool(inpaint_wells),
        "inpainted_base": inpainted_path.replace("\\", "/") if inpainted_path else None,
        "size": [W, H],
        "seconds": round(time.time() - t0, 2),
        "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    with open(sidecar_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(sidecar_doc, fh, indent=1)

    found_n = sidecar_doc["found_count"]
    return {
        "schema": 1,
        "status": "pass",
        "summary": (
            f"decompose: {ident}/{piece} split into {found_n}/{len(parts)} layer(s) "
            f"via {backend_used} ({W}x{H}; {sidecar_doc['seconds']:.2f}s)"
        ),
        "next_action": (
            f"inspect {anchors_path.replace(os.sep, '/')} and run kit/ui/relight.py "
            f"--piece {ident}/{piece} to harmonize screen lighting"
        ),
        "backend": backend_used,
        "outputs": outputs,
        "anchors": anchors_path.replace("\\", "/"),
        "sidecar": sidecar_path.replace("\\", "/"),
        "inpainted_base": sidecar_doc["inpainted_base"],
        "found_count": found_n,
    }


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Interactive UI layer splitter via SAM 3 / SAM 2.1 / deterministic heuristic (Parallax UI v9, Pillar 3)."
    )
    ap.add_argument("target", help="Target piece as <identity>/<piece>")
    ap.add_argument("--from", dest="from_path", required=True, help="Painted source PNG to decompose")
    ap.add_argument(
        "--parts",
        required=True,
        help="Comma-separated part names (optionally name:prompt), e.g. frame,glass,well,emblem",
    )
    ap.add_argument("--boxes", default=None, help="JSON file or inline JSON mapping part names to boxes/points")
    ap.add_argument("--inpaint-wells", action="store_true", help="Generate empty-well inpainted base plate")
    ap.add_argument(
        "--backend",
        default="auto",
        choices=["auto", "sam3", "sam2", "heuristic"],
        help="Segmentation backend (default: auto)",
    )
    ap.add_argument("--full-canvas", action="store_true", help="Save each part at full canvas size instead of tight bbox")
    ap.add_argument("--min-area", type=int, default=24, help="Minimum connected component area in px (default: 24)")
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
    res = decompose_piece(
        target=a.target,
        from_path=a.from_path,
        parts_spec=a.parts,
        boxes_raw=a.boxes,
        inpaint_wells=a.inpaint_wells,
        backend=a.backend,
        full_canvas=a.full_canvas,
        min_area=a.min_area,
        art_root=a.art,
        models_dir=a.models_dir,
    )
    print(json.dumps(res), flush=True)
    return 0 if res.get("status") == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
