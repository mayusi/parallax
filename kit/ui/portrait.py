"""portrait.py — Parallax UI v10 3D-to-2D Character, Weapon & Prop UI Portrait Studio.

Bridges Parallax's 3D model pipeline (``assets/models/``, ``build/models/``, ``assets/rigs/``,
or explicit ``.blend`` / ``.glb`` / ``.gltf`` / ``.obj`` / ``.fbx`` files) into lit, rim-wrapped,
stylized 2D UI portraits, inventory thumbnails, and vector weapon HUD icons.

Renders transparently in headless Blender Cycles via ``portrait_blender.py`` using a dedicated
telephoto/orthographic framing solver + 3-point hero rim studio rig, then post-processes into
one of 5 UI art styles (``raw``, ``cel``, ``painterly``, ``etched_icon``, ``silhouette``) and
writes ``<piece>.png`` + ``<piece>_raw.png`` + ``<piece>.portrait.json``.

CLI:
    python kit/ui/portrait.py <identity>/<piece>
        --model <blend|glb|gltf|obj|fbx|asset_name>
        [--shot bust|hero|side_icon|isometric|closeup]
        [--style raw|cel|painterly|etched_icon|silhouette]
        [--rim #hex]
        [--key-angle -45]
        [--fov 35]
        [--size 1024]
        [--samples 48]
        [--depth]
        [--dry-run]
        [--art assets/ui/art]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(HERE)
ROOT = os.path.dirname(KIT)
if KIT not in sys.path:
    sys.path.insert(0, KIT)

SHOTS = ("bust", "hero", "side_icon", "isometric", "closeup")
STYLES = ("raw", "cel", "painterly", "etched_icon", "silhouette")
MODEL_EXTS = (".blend", ".glb", ".gltf", ".obj", ".fbx")


# --------------------------------------------------------------------------- Pure-stdlib math (shared with Blender)
def _vec_add(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _vec_sub(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _vec_scale(a: tuple[float, float, float], s: float) -> tuple[float, float, float]:
    return (a[0] * s, a[1] * s, a[2] * s)


def _vec_dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _vec_cross(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _vec_norm(a: tuple[float, float, float]) -> tuple[float, float, float]:
    ln = math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])
    if ln < 1e-9:
        return (0.0, 0.0, 1.0)
    return (a[0] / ln, a[1] / ln, a[2] / ln)


def hex_to_rgb255(hex_str: str | None, default: tuple[int, int, int] = (102, 204, 255)) -> tuple[int, int, int]:
    if not isinstance(hex_str, str):
        return default
    s = hex_str.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        return default
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except ValueError:
        return default


def hex_to_linear_rgb(hex_str: str | None, default: tuple[float, float, float] = (0.14, 0.60, 1.0)) -> tuple[float, float, float]:
    """Convert sRGB #rrggbb hex string into linear RGB floats for Cycles light tinting."""
    r, g, b = hex_to_rgb255(hex_str, default=(int(default[0] * 255), int(default[1] * 255), int(default[2] * 255)))

    def _srgb_to_lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return (_srgb_to_lin(r / 255.0), _srgb_to_lin(g / 255.0), _srgb_to_lin(b / 255.0))


def compute_shot_framing(
    bbox_min: list[float] | tuple[float, float, float],
    bbox_max: list[float] | tuple[float, float, float],
    shot: str = "hero",
    fov: float = 35.0,
    key_angle: float = -45.0,
    padding: float | None = None,
) -> dict[str, Any]:
    """Compute deterministic studio camera & 3-point rig placement from a 3D bounding box.

    Pure-Python (zero Blender dependency) so ``--dry-run``, unit tests, and ``portrait_blender.py``
    all share the exact same framing mathematics.

    Shot presets:
      - ``bust``: upper-45% telephoto crop (z in [55%, 100%]), slight 3/4 yaw
      - ``hero``: full-height dynamic 3/4 portrait
      - ``side_icon``: crisp orthographic broadside profile for weapon/prop HUD icons
      - ``isometric``: true 3/4 elevated orthographic inventory card shot
      - ``closeup``: dramatic telephoto detail crop on upper focal zone
    """
    shot_key = (shot or "hero").strip().lower()
    if shot_key not in SHOTS:
        raise ValueError(f"Unknown shot '{shot}' (expected one of {', '.join(SHOTS)})")

    x0, y0, z0 = float(bbox_min[0]), float(bbox_min[1]), float(bbox_min[2])
    x1, y1, z1 = float(bbox_max[0]), float(bbox_max[1]), float(bbox_max[2])
    dx = max(1e-4, x1 - x0)
    dy = max(1e-4, y1 - y0)
    dz = max(1e-4, z1 - z0)
    full_span = math.sqrt(dx * dx + dy * dy + dz * dz)

    eff_fov = max(10.0, min(90.0, float(fov)))

    if shot_key == "bust":
        projection = "PERSP"
        z_frac = (0.55, 1.00)
        azimuth = 18.0
        elevation = 6.0
        eff_fov = min(eff_fov, 32.0)
        pad = float(padding) if padding is not None else 1.16
    elif shot_key == "hero":
        projection = "PERSP"
        z_frac = (0.00, 1.00)
        azimuth = 28.0
        elevation = 8.0
        pad = float(padding) if padding is not None else 1.18
    elif shot_key == "side_icon":
        projection = "ORTHO"
        z_frac = (0.00, 1.00)
        # Automatically frame the broadest horizontal silhouette (along X -> camera at -Y; along Y -> camera at +X)
        azimuth = 0.0 if dx >= dy else 90.0
        elevation = 0.0
        pad = float(padding) if padding is not None else 1.14
    elif shot_key == "isometric":
        projection = "ORTHO"
        z_frac = (0.00, 1.00)
        azimuth = 45.0
        elevation = 35.2643897  # atan(1 / sqrt(2)) true isometric elevation
        pad = float(padding) if padding is not None else 1.16
    else:  # closeup
        projection = "PERSP"
        z_frac = (0.58, 0.96)
        azimuth = -22.0
        elevation = 12.0
        eff_fov = min(eff_fov, 28.0)
        pad = float(padding) if padding is not None else 1.08

    z_lo = z0 + dz * z_frac[0]
    z_hi = z0 + dz * z_frac[1]
    crop_cx = (x0 + x1) * 0.5
    crop_cy = (y0 + y1) * 0.5
    crop_cz = (z_lo + z_hi) * 0.5
    target = (crop_cx, crop_cy, crop_cz)

    # Camera direction from target to camera: az=0 puts camera on -Y looking toward +Y
    az_r = math.radians(azimuth)
    el_r = math.radians(elevation)
    to_cam = _vec_norm((
        math.sin(az_r) * math.cos(el_r),
        -math.cos(az_r) * math.cos(el_r),
        math.sin(el_r),
    ))
    cam_fwd = _vec_scale(to_cam, -1.0)
    world_up = (0.0, 0.0, 1.0)
    cam_right = _vec_norm(_vec_cross(cam_fwd, world_up))
    cam_up = _vec_norm(_vec_cross(cam_right, cam_fwd))

    # Project all 8 corners of the cropped focus volume into camera basis
    corners = [
        (cx_, cy_, cz_)
        for cx_ in (x0, x1)
        for cy_ in (y0, y1)
        for cz_ in (z_lo, z_hi)
    ]
    half_w = max(abs(_vec_dot(_vec_sub(p, target), cam_right)) for p in corners)
    half_h = max(abs(_vec_dot(_vec_sub(p, target), cam_up)) for p in corners)
    half_d = max(abs(_vec_dot(_vec_sub(p, target), to_cam)) for p in corners)

    # For bust/closeup on tall narrow subjects, keep horizontal framing proportionate to cropped height
    if shot_key in ("bust", "closeup"):
        crop_h = max(1e-4, z_hi - z_lo)
        half_w = min(half_w, max(crop_h * 0.62, min(dx, dy) * 0.60))

    crop_span = max(1e-3, max(half_w * 2.0, half_h * 2.0))
    ortho_scale: float | None = None
    if projection == "ORTHO":
        ortho_scale = round(crop_span * pad, 6)
        distance = max(half_d * 2.5 + full_span * 1.4, ortho_scale * 1.8)
    else:
        tan_half = math.tan(math.radians(eff_fov) * 0.5)
        fit_half = max(half_w, half_h) * pad
        distance = fit_half / max(1e-4, tan_half) + half_d * 0.85

    cam_loc = _vec_add(target, _vec_scale(to_cam, distance))
    clip_start = max(1e-4, min(0.05, distance * 0.01))
    clip_end = max(100.0, (distance + full_span * 4.0) * 4.0)

    # Camera-relative 3-point hero rim studio rig (key_angle=-45 deg -> upper-left key from camera POV)
    kr = math.radians(float(key_angle))
    span_l = max(0.25, full_span)
    key_pos = _vec_add(
        target,
        _vec_add(
            _vec_scale(cam_right, math.sin(kr) * span_l * 1.65),
            _vec_add(
                _vec_scale(cam_up, math.cos(kr) * span_l * 1.35),
                _vec_scale(to_cam, span_l * 1.45),
            ),
        ),
    )
    fill_pos = _vec_add(
        target,
        _vec_add(
            _vec_scale(cam_right, -math.sin(kr) * span_l * 1.55),
            _vec_add(
                _vec_scale(cam_up, span_l * 0.35),
                _vec_scale(to_cam, span_l * 1.35),
            ),
        ),
    )
    rim_pos = _vec_add(
        target,
        _vec_add(
            _vec_scale(cam_right, -math.sin(kr) * span_l * 1.15),
            _vec_add(
                _vec_scale(cam_up, span_l * 1.10),
                _vec_scale(to_cam, -span_l * 1.55),
            ),
        ),
    )

    return {
        "shot": shot_key,
        "projection": projection,
        "fov": round(eff_fov, 3),
        "ortho_scale": ortho_scale,
        "azimuth_deg": round(azimuth, 3),
        "elevation_deg": round(elevation, 3),
        "z_crop": list(z_frac),
        "padding": round(pad, 3),
        "distance": round(distance, 5),
        "span": round(full_span, 5),
        "target": [round(v, 5) for v in target],
        "camera_location": [round(v, 5) for v in cam_loc],
        "clip_start": round(clip_start, 5),
        "clip_end": round(clip_end, 3),
        "basis": {
            "right": [round(v, 5) for v in cam_right],
            "up": [round(v, 5) for v in cam_up],
            "forward": [round(v, 5) for v in cam_fwd],
        },
        "lights": {
            "key": [round(v, 5) for v in key_pos],
            "fill": [round(v, 5) for v in fill_pos],
            "rim": [round(v, 5) for v in rim_pos],
        },
    }


def _read_obj_bbox(obj_path: str) -> tuple[list[float], list[float]] | None:
    """Fast pure-Python vertex bbox parser for Wavefront .obj files (used in --dry-run)."""
    min_v = [float("inf"), float("inf"), float("inf")]
    max_v = [float("-inf"), float("-inf"), float("-inf")]
    count = 0
    try:
        with open(obj_path, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                if line.startswith("v "):
                    parts = line.split()
                    if len(parts) >= 4:
                        x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
                        # Blender's OBJ importer converts Y-up OBJ -> Z-up (x, -z, y) by default
                        bx, by, bz = x, -z, y
                        min_v[0] = min(min_v[0], bx)
                        min_v[1] = min(min_v[1], by)
                        min_v[2] = min(min_v[2], bz)
                        max_v[0] = max(max_v[0], bx)
                        max_v[1] = max(max_v[1], by)
                        max_v[2] = max(max_v[2], bz)
                        count += 1
    except OSError:
        return None
    if count == 0:
        return None
    for i in range(3):
        if max_v[i] - min_v[i] < 1e-5:
            min_v[i] -= 0.05
            max_v[i] += 0.05
    return min_v, max_v


# --------------------------------------------------------------------------- Model Resolver
def resolve_model_path(model_spec: str, root: str = ROOT) -> tuple[str, str]:
    """Resolve ``--model`` from an explicit file path OR a Parallax asset name in assets/models/ or build/models/.

    Returns ``(abs_path, ext)`` where ``ext`` is one of ``.blend``, ``.glb``, ``.gltf``, ``.obj``, ``.fbx``.
    """
    raw = (model_spec or "").strip()
    if not raw:
        raise FileNotFoundError("portrait: --model is required")

    # 1. Explicit file path (absolute, CWD-relative, or repo-root-relative)
    explicit_candidates = [raw]
    if not os.path.isabs(raw):
        explicit_candidates.append(os.path.join(root, raw))
    for cand in explicit_candidates:
        if os.path.isfile(cand):
            ext = os.path.splitext(cand)[1].lower()
            if ext not in MODEL_EXTS:
                raise ValueError(f"Unsupported 3D model format '{ext}' (expected {', '.join(MODEL_EXTS)})")
            return os.path.abspath(cand), ext

    # 2. Asset name search in assets/models/, build/models/, assets/rigs/
    search_bases = [
        os.path.join(root, "assets", "models"),
        os.path.join(root, "build", "models"),
        os.path.join(root, "assets", "rigs"),
    ]
    checked: list[str] = list(explicit_candidates)
    for base in search_bases:
        if not os.path.isdir(base):
            continue
        for ext in MODEL_EXTS:
            p1 = os.path.join(base, f"{raw}{ext}")
            checked.append(p1)
            if os.path.isfile(p1):
                return os.path.abspath(p1), ext
            p2 = os.path.join(base, raw, f"{raw}{ext}")
            checked.append(p2)
            if os.path.isfile(p2):
                return os.path.abspath(p2), ext
        # Also inspect assets/models/<name>/ for any supported model file
        subdir = os.path.join(base, raw)
        if os.path.isdir(subdir):
            for ext in MODEL_EXTS:
                hits = sorted(f for f in os.listdir(subdir) if f.lower().endswith(ext))
                if hits:
                    return os.path.abspath(os.path.join(subdir, hits[0])), ext

    raise FileNotFoundError(
        f"Model '{model_spec}' not found as file or Parallax asset in assets/models/, build/models/, or assets/rigs/"
    )


# --------------------------------------------------------------------------- Post-Processing Styles (lazy deps)
def _style_raw(raw_img: Any, rim_hex: str) -> Any:
    """Clean studio RGBA + subtle luminous rim bloom on bright silhouette edges."""
    import numpy as np
    from PIL import Image
    from scipy import ndimage

    arr = np.asarray(raw_img.convert("RGBA"), dtype=np.float32) / 255.0
    rgb = arr[..., :3]
    alpha = arr[..., 3]
    rim_rgb = np.array(hex_to_rgb255(rim_hex), dtype=np.float32) / 255.0

    # Subtle bright specular + outer rim bloom
    luma = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
    inside = alpha > 0.15
    dist_in = ndimage.distance_transform_edt(inside).astype(np.float32)
    edge_band = np.exp(-dist_in / max(2.0, raw_img.width * 0.014)) * alpha
    hi_mask = np.clip((luma - 0.55) / 0.45, 0.0, 1.0) * alpha
    bloom = ndimage.gaussian_filter(hi_mask, sigma=max(1.5, raw_img.width / 160.0))
    rim_bloom = ndimage.gaussian_filter(edge_band * (0.35 + 0.65 * luma), sigma=max(1.2, raw_img.width / 180.0))

    out_rgb = rgb + (bloom * 0.18)[..., None] * (0.65 + 0.35 * rim_rgb[None, None, :])
    out_rgb = out_rgb + (rim_bloom * 0.22)[..., None] * rim_rgb[None, None, :]
    out_rgb = np.where((alpha > 1e-4)[..., None], np.clip(out_rgb, 0.0, 1.0), 0.0)
    merged = np.concatenate([out_rgb, alpha[..., None]], axis=-1)
    return Image.fromarray((merged * 255.0 + 0.5).astype(np.uint8), "RGBA")


def _style_painterly(raw_img: Any, rim_hex: str) -> Any:
    """Multi-pass bilateral painterly brush smoothing + warm key lift + tinted silhouette rim."""
    import numpy as np
    from PIL import Image
    from scipy import ndimage

    arr = np.asarray(raw_img.convert("RGBA"), dtype=np.float32)
    rgb_u8 = np.clip(arr[..., :3], 0, 255).astype(np.uint8)
    alpha = arr[..., 3] / 255.0

    try:
        import cv2

        sm = rgb_u8
        for d, sc, ss in ((7, 45, 45), (9, 65, 55), (7, 40, 35)):
            sm = cv2.bilateralFilter(sm, d=d, sigmaColor=sc, sigmaSpace=ss)
        paint = sm.astype(np.float32) / 255.0
    except ImportError:
        paint = np.stack([ndimage.gaussian_filter(arr[..., c] / 255.0, sigma=1.4) for c in range(3)], axis=-1)

    # Subtle directional brushstroke canvas texture
    h, w = alpha.shape
    rng = np.random.default_rng(19)
    stroke = ndimage.gaussian_filter(rng.standard_normal((h, w)).astype(np.float32), sigma=(0.6, 3.8))
    stroke /= max(1e-6, float(np.std(stroke)))
    paint = np.clip(paint * (1.0 + stroke[..., None] * 0.032), 0.0, 1.0)

    # Warm painterly color lift + gentle saturation punch
    luma = 0.299 * paint[..., 0] + 0.587 * paint[..., 1] + 0.114 * paint[..., 2]
    paint = np.clip(luma[..., None] + (paint - luma[..., None]) * 1.18, 0.0, 1.0)
    warm_hi = np.clip((luma - 0.5) * 2.0, 0.0, 1.0)[..., None] * np.array([0.07, 0.04, -0.02], dtype=np.float32)
    paint = np.clip(paint + warm_hi, 0.0, 1.0)

    # Soft painterly rim light along silhouette boundary
    inside = alpha > 0.15
    dist_in = ndimage.distance_transform_edt(inside).astype(np.float32)
    rim_band = np.exp(-dist_in / max(2.5, w * 0.018)) * alpha
    rim_rgb = np.array(hex_to_rgb255(rim_hex), dtype=np.float32) / 255.0
    paint = np.clip(paint + (rim_band * 0.34)[..., None] * rim_rgb[None, None, :], 0.0, 1.0)

    paint = np.where((alpha > 1e-4)[..., None], paint, 0.0)
    merged = np.concatenate([paint, alpha[..., None]], axis=-1)
    return Image.fromarray((merged * 255.0 + 0.5).astype(np.uint8), "RGBA")


def _style_silhouette(raw_img: Any, rim_hex: str) -> Any:
    """High-contrast graphic rim silhouette: obsidian chiaroscuro core + crisp luminous rim."""
    import numpy as np
    from PIL import Image
    from scipy import ndimage

    arr = np.asarray(raw_img.convert("RGBA"), dtype=np.float32) / 255.0
    rgb = arr[..., :3]
    alpha = arr[..., 3]
    h, w = alpha.shape
    rim_rgb = np.array(hex_to_rgb255(rim_hex), dtype=np.float32) / 255.0

    inside = alpha > 0.25
    luma = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
    dist_in = ndimage.distance_transform_edt(inside).astype(np.float32)
    dist_out = ndimage.distance_transform_edt(~inside).astype(np.float32)

    # Deep dramatic dark silhouette core with subtle internal directional chiaroscuro hint
    core = np.array([0.04, 0.045, 0.065], dtype=np.float32)[None, None, :]
    chiaroscuro = np.clip((luma - 0.55) / 0.45, 0.0, 1.0) ** 1.6
    inner_rim_w = max(2.2, w * 0.012)
    inner_rim = np.exp(-dist_in / inner_rim_w) * inside
    outer_glow_w = max(4.0, w * 0.025)
    outer_glow = np.exp(-dist_out / outer_glow_w) * (~inside) * 0.72

    out_rgb = np.zeros((h, w, 3), dtype=np.float32)
    body_rgb = core + (chiaroscuro * 0.28 + inner_rim * 0.95)[..., None] * rim_rgb[None, None, :]
    out_rgb = np.where(inside[..., None], body_rgb, rim_rgb[None, None, :])
    out_a = np.where(inside, alpha, outer_glow)

    merged = np.concatenate([np.clip(out_rgb, 0.0, 1.0), np.clip(out_a, 0.0, 1.0)[..., None]], axis=-1)
    return Image.fromarray((merged * 255.0 + 0.5).astype(np.uint8), "RGBA")


def _style_via_ink(
    raw_path: str,
    style: str,
    rim_hex: str,
    size: int,
    out_dir: str,
    piece: str,
) -> tuple[str, str | None]:
    """Route ``cel`` or ``etched_icon`` cleanly through ``kit/ui/ink.py``."""
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import ink as INK

    tmp_root = tempfile.mkdtemp(prefix="parallax_portrait_ink_")
    try:
        if style == "cel":
            args = [
                f"p/{piece}",
                "--from", raw_path,
                "--mode", "cel",
                "--taper",
                "--no-cutout",
                "--lines", "none",
                "--colors", "6",
                "--punch", "1.22",
                "--rim", str(max(2, size // 128)),
                "--paper", rim_hex,
                "--size", str(size),
                "--art", tmp_root,
            ]
        else:  # etched_icon
            args = [
                f"p/{piece}",
                "--from", raw_path,
                "--mode", "icon",
                "--vector",
                "--no-cutout",
                "--outline-px", str(max(2, size // 170)),
                "--fill-alpha", "0.18",
                "--halo", "0.55",
                "--halo-px", str(max(3, size // 128)),
                "--paper", "#f4f4f6",
                "--size", str(size),
                "--art", tmp_root,
            ]

        # Silence ink's stdout JSON emit so portrait.py emits one clean verdict JSON
        buf = tempfile.SpooledTemporaryFile(mode="w+", encoding="utf-8")
        old_stdout = sys.stdout
        try:
            sys.stdout = buf
            rc = INK.main(args)
        finally:
            sys.stdout = old_stdout
        if rc != 0:
            buf.seek(0)
            raise RuntimeError(f"ink.py ({style}) failed: {buf.read().strip()[:300]}")

        ink_png = os.path.join(tmp_root, "p", f"{piece}.png")
        if not os.path.isfile(ink_png):
            raise RuntimeError(f"ink.py ({style}) did not write {ink_png}")

        dest_png = os.path.join(out_dir, f"{piece}.png")
        shutil.copyfile(ink_png, dest_png)

        dest_svg = None
        ink_svg = os.path.join(tmp_root, "p", f"{piece}.svg")
        if os.path.isfile(ink_svg):
            dest_svg = os.path.join(out_dir, f"{piece}.svg")
            shutil.copyfile(ink_svg, dest_svg)

        return dest_png, dest_svg
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


def apply_portrait_style(
    raw_path: str,
    style: str,
    rim_hex: str,
    size: int,
    out_dir: str,
    piece: str,
) -> tuple[str, str | None]:
    """Post-process ``<piece>_raw.png`` into ``<piece>.png`` (+ optional ``.svg``) for ``style``."""
    from PIL import Image

    st = (style or "raw").strip().lower()
    if st not in STYLES:
        raise ValueError(f"Unknown style '{style}' (expected one of {', '.join(STYLES)})")

    if st in ("cel", "etched_icon"):
        return _style_via_ink(raw_path, st, rim_hex=rim_hex, size=size, out_dir=out_dir, piece=piece)

    with Image.open(raw_path) as im:
        raw_rgba = im.convert("RGBA")

    if st == "raw":
        styled = _style_raw(raw_rgba, rim_hex=rim_hex)
    elif st == "painterly":
        styled = _style_painterly(raw_rgba, rim_hex=rim_hex)
    else:  # silhouette
        styled = _style_silhouette(raw_rgba, rim_hex=rim_hex)

    dest_png = os.path.join(out_dir, f"{piece}.png")
    styled.save(dest_png)
    return dest_png, None


# --------------------------------------------------------------------------- Main Orchestrator
def render_portrait(
    ident: str,
    piece: str,
    model_spec: str,
    shot: str = "hero",
    style: str = "raw",
    rim: str = "#66ccff",
    key_angle: float = -45.0,
    fov: float = 35.0,
    size: int = 1024,
    samples: int = 48,
    depth: bool = False,
    default_material: str = "gunmetal",
    dry_run: bool = False,
    art_dir: str = "assets/ui/art",
    root: str = ROOT,
) -> dict[str, Any]:
    """Execute the full 3D-to-2D portrait studio pipeline (or validate via ``dry_run=True``)."""
    t0 = time.time()
    shot_key = (shot or "hero").strip().lower()
    style_key = (style or "raw").strip().lower()
    if shot_key not in SHOTS:
        raise ValueError(f"Unknown shot '{shot}' (expected one of {', '.join(SHOTS)})")
    if style_key not in STYLES:
        raise ValueError(f"Unknown style '{style}' (expected one of {', '.join(STYLES)})")

    model_path, model_ext = resolve_model_path(model_spec, root=root)

    if dry_run:
        parsed_bbox = _read_obj_bbox(model_path) if model_ext == ".obj" else None
        if parsed_bbox is not None:
            bmin, bmax = parsed_bbox
            bbox_source = "obj_vertices"
        else:
            bmin, bmax = [-0.5, -0.5, 0.0], [0.5, 0.5, 2.0]
            bbox_source = "estimated_default"
        framing = compute_shot_framing(bmin, bmax, shot=shot_key, fov=fov, key_angle=key_angle)
        return {
            "dry_run": True,
            "target": f"{ident}/{piece}",
            "model": model_path,
            "model_format": model_ext,
            "bbox": {"min": bmin, "max": bmax, "source": bbox_source},
            "shot": shot_key,
            "style": style_key,
            "rim": rim,
            "key_angle": key_angle,
            "fov": framing["fov"],
            "size": [size, size],
            "samples": samples,
            "depth": bool(depth),
            "camera": framing,
        }

    from blender_path import find_blender

    blender_exe = find_blender()
    if not blender_exe:
        raise RuntimeError("no Blender found — install Blender or set KIT_BLENDER to blender.exe")

    out_dir = os.path.join(art_dir, ident) if os.path.isabs(art_dir) else os.path.join(root, art_dir, ident)
    os.makedirs(out_dir, exist_ok=True)
    raw_out = os.path.join(out_dir, f"{piece}_raw.png")
    depth_out = os.path.join(out_dir, f"{piece}_depth.png") if depth else None
    script_path = os.path.join(HERE, "portrait_blender.py")

    tmp_dir = tempfile.mkdtemp(prefix="parallax_portrait_cfg_")
    try:
        cfg_path = os.path.join(tmp_dir, "cfg.json")
        meta_path = os.path.join(tmp_dir, "meta.json")
        cfg = {
            "model_path": model_path,
            "shot": shot_key,
            "fov": float(fov),
            "key_angle": float(key_angle),
            "size": int(size),
            "samples": int(samples),
            "rim": rim,
            "raw_out": raw_out,
            "depth_out": depth_out,
            "default_material": default_material,
        }
        with open(cfg_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(cfg, fh, indent=1)

        cmd = [
            blender_exe,
            "-b",
            "--factory-startup",
            "--python-exit-code", "2",
            "-P", script_path,
            "--",
            "--config", cfg_path,
            "--meta-out", meta_path,
        ]
        proc = subprocess.run(cmd, cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0 or not os.path.isfile(raw_out):
            tail = ((proc.stdout or "") + "\n" + (proc.stderr or ""))[-600:]
            raise RuntimeError(f"Blender portrait render failed (rc={proc.returncode}): {tail}")

        blender_meta: dict[str, Any] = {}
        if os.path.isfile(meta_path):
            with open(meta_path, encoding="utf-8") as fh:
                blender_meta = json.load(fh)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    final_png, svg_out = apply_portrait_style(
        raw_out,
        style=style_key,
        rim_hex=rim,
        size=int(size),
        out_dir=out_dir,
        piece=piece,
    )

    from PIL import Image

    with Image.open(final_png) as fim:
        final_size = [fim.width, fim.height]

    rel_model = os.path.relpath(model_path, root).replace("\\", "/") if os.path.commonpath([model_path, root]) == root else model_path
    sidecar = {
        "schema": 1,
        "route": "portrait",
        "kind": "portrait",
        "model": rel_model,
        "model_format": model_ext,
        "shot": shot_key,
        "style": style_key,
        "rim": rim,
        "key_angle": float(key_angle),
        "fov": float(fov),
        "samples": int(samples),
        "size": final_size,
        "raw": os.path.basename(raw_out),
        "output": os.path.basename(final_png),
        "depth": os.path.basename(depth_out) if (depth_out and os.path.isfile(depth_out)) else None,
        "svg": os.path.basename(svg_out) if svg_out else None,
        "mesh_count": blender_meta.get("mesh_count"),
        "triangle_count": blender_meta.get("triangle_count"),
        "bbox": blender_meta.get("bbox"),
        "camera": blender_meta.get("framing"),
        "render_seconds": blender_meta.get("render_seconds"),
        "total_seconds": round(time.time() - t0, 2),
        "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    sidecar_path = os.path.join(out_dir, f"{piece}.portrait.json")
    with open(sidecar_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(sidecar, fh, indent=1)

    return {
        "dry_run": False,
        "output": final_png,
        "raw": raw_out,
        "depth": depth_out if (depth_out and os.path.isfile(depth_out)) else None,
        "svg": svg_out,
        "sidecar": sidecar_path,
        "meta": sidecar,
    }


# --------------------------------------------------------------------------- CLI
def _emit(status: str, summary: str, next_action: str, **extra: Any) -> int:
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra}))
    return 0 if status == "pass" else 1


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Parallax UI v10 3D-to-2D Character, Weapon & Prop UI Portrait Studio")
    ap.add_argument("target", help="<identity>/<piece>")
    ap.add_argument("--model", required=True, help="3D file (.blend/.glb/.gltf/.obj/.fbx) or Parallax asset name")
    ap.add_argument("--shot", default="hero", choices=SHOTS, help="studio camera framing preset (default hero)")
    ap.add_argument("--style", default="raw", choices=STYLES, help="2D UI post-processing style (default raw)")
    ap.add_argument("--rim", default="#66ccff", help="hero rim light & outline tint hex (default #66ccff)")
    ap.add_argument("--key-angle", type=float, default=-45.0, help="key light angle in degrees (default -45)")
    ap.add_argument("--fov", type=float, default=35.0, help="perspective camera FOV in degrees (default 35)")
    ap.add_argument("--size", type=int, default=1024, help="square render resolution in pixels (default 1024)")
    ap.add_argument("--samples", type=int, default=48, help="Cycles samples (default 48)")
    ap.add_argument("--depth", action="store_true", help="also export normalized <piece>_depth.png pass")
    ap.add_argument("--default-material", default="gunmetal", help="fallback lookdev preset for untextured meshes")
    ap.add_argument("--dry-run", action="store_true", help="validate model & compute camera framing without invoking Blender")
    ap.add_argument("--art", default="assets/ui/art", help="root art output directory")
    return ap


def main(argv: list[str] | None = None) -> int:
    a = _build_parser().parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    if "/" not in a.target:
        return _emit(
            "fail",
            "portrait: name the piece as <identity>/<piece>",
            "python kit/ui/portrait.py reliquary/sword_icon --model sword.obj --shot side_icon --style etched_icon",
        )
    ident, piece = a.target.split("/", 1)

    try:
        res = render_portrait(
            ident=ident,
            piece=piece,
            model_spec=a.model,
            shot=a.shot,
            style=a.style,
            rim=a.rim,
            key_angle=a.key_angle,
            fov=a.fov,
            size=a.size,
            samples=a.samples,
            depth=a.depth,
            default_material=a.default_material,
            dry_run=a.dry_run,
            art_dir=a.art,
        )
    except Exception as exc:  # noqa: BLE001
        return _emit("fail", f"portrait: {exc}", "verify --model path/name, --shot, --style, and Blender installation")

    if res["dry_run"]:
        cam = res["camera"]
        return _emit(
            "pass",
            f"portrait dry-run: {ident}/{piece} ({a.shot}/{a.style}, {cam['projection']}, dist={cam['distance']:.2f}, fov={cam['fov']})",
            "re-run without --dry-run to render in Blender Cycles",
            dry_run=True,
            model=res["model"],
            model_format=res["model_format"],
            bbox=res["bbox"],
            camera=cam,
        )

    meta = res["meta"]
    return _emit(
        "pass",
        f"portrait: {ident}/{piece}.png {meta['size'][0]}x{meta['size'][1]} ({a.shot}/{a.style}, "
        f"{meta.get('triangle_count', 0)} tris, {meta['total_seconds']}s)",
        f"inspect {res['output']}; use as art:{ident}/{piece}",
        output=res["output"],
        raw=res["raw"],
        depth=res["depth"],
        svg=res["svg"],
        sidecar=res["sidecar"],
        shot=a.shot,
        style=a.style,
        size=meta["size"],
    )


if __name__ == "__main__":
    raise SystemExit(main())
