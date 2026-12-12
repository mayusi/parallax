#!/usr/bin/env python3
"""pbr_maps.py — Procedural Sobel Tangent-Space Normal & Micro-Roughness PBR Baker for Parallax VFX v4.5.

Derives crisp tangent-space normal maps (`build/textures/<key>_n.png`) and material-aware
micro-roughness maps (`build/textures/<key>_r.png`) from the 6 hero PBR textures and
atomically records `"normal_file": "<key>_n.png"` & `"roughness_file": "<key>_r.png"` on
each entry in `assets/effects/_textures.json`:

  1. leviathan_scales_gold   (tiling H+V: glossy hammered 24k gold rims, satin indigo scales, matte under-lip shadows)
  2. forged_ember_chain      (tiling H+V: hammered iron peen reliefs, charred dimples, luminous forge crevices)
  3. basalt_volcanic_crust   (tiling H+V: matte porous charcoal basalt, crisp cooling fracture bevels)
  4. kintsugi_gold_veins     (tiling H+V: raised ultra-glossy 24k gold urushi lacquer seams over glazed celadon porcelain)
  5. orrery_brass_engravings (tiling H+V: burnished antique brass face with deeply incised matte degree-tick grooves)
  6. stained_shatter_glass   (non-tiling: ultra-glossy beveled jewel glass facets vs matte dark lead cames)

Usage:
    python kit/vfx/pbr_maps.py [--textures build/textures] [--registry assets/effects/_textures.json] [name ...]
"""

import argparse
import json
import os

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter, sobel

DEFAULT_TEXTURES = os.path.join("build", "textures")
DEFAULT_REGISTRY = os.path.join("assets", "effects", "_textures.json")


HERO_PBR_SPECS = {
    "leviathan_scales_gold": {
        "tiling": True,
        "normal_strength": 3.4,
        "blur_sigma": 0.9,
        "roughness_mode": "gold_scales",
    },
    "forged_ember_chain": {
        "tiling": True,
        "normal_strength": 3.8,
        "blur_sigma": 0.8,
        "roughness_mode": "forged_iron",
    },
    "basalt_volcanic_crust": {
        "tiling": True,
        "normal_strength": 4.2,
        "blur_sigma": 0.7,
        "roughness_mode": "volcanic_basalt",
    },
    "kintsugi_gold_veins": {
        "tiling": True,
        "normal_strength": 3.2,
        "blur_sigma": 0.85,
        "roughness_mode": "kintsugi_porcelain",
    },
    "orrery_brass_engravings": {
        "tiling": True,
        "normal_strength": 3.5,
        "blur_sigma": 0.65,
        "roughness_mode": "engraved_brass",
    },
    "stained_shatter_glass": {
        "tiling": False,
        "normal_strength": 3.0,
        "blur_sigma": 0.85,
        "roughness_mode": "stained_glass",
    },
}


def _compute_height_and_roughness(rgba: np.ndarray, spec: dict) -> tuple[np.ndarray, np.ndarray]:
    """Derive clean heightfield [0, 1] and physically motivated micro-roughness [0, 1] from RGBA albedo."""
    r = rgba[..., 0]
    g = rgba[..., 1]
    b = rgba[..., 2]
    a = rgba[..., 3]
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    mode = spec["roughness_mode"]

    if mode == "gold_scales":
        # Gold scale rims (warm yellow) sit proud & ultra-glossy; deep shadow lips sit recessed & rough
        is_gold = np.clip((r - b - 0.10) * 2.8, 0.0, 1.0) * np.clip((g - 0.35) * 2.4, 0.0, 1.0)
        height = np.clip(lum * 0.72 + is_gold * 0.35, 0.0, 1.0)
        rough = np.clip(0.46 - 0.28 * is_gold + 0.34 * np.clip(1.0 - lum * 3.2, 0.0, 1.0), 0.14, 0.88)
    elif mode == "forged_iron":
        # Hammered iron ridges proud & semi-glossy; glowing ember crevices deeply recessed!
        is_ember = np.clip((r - b - 0.28) * 2.6, 0.0, 1.0)
        height = np.clip(lum * (1.0 - 0.75 * is_ember) - 0.35 * is_ember + 0.35, 0.0, 1.0)
        rough = np.clip(0.76 - 0.42 * np.clip(lum * 1.4, 0.0, 1.0) * (1.0 - is_ember) - 0.45 * is_ember, 0.22, 0.90)
    elif mode == "volcanic_basalt":
        # Matte porous rock faces high roughness (~0.84); glowing volcanic fractures deeply recessed!
        is_ember = np.clip((r - b - 0.26) * 2.8, 0.0, 1.0)
        height = np.clip((0.35 + 0.65 * lum) * (1.0 - 0.80 * is_ember), 0.0, 1.0)
        rough = np.clip(0.88 - 0.14 * lum * (1.0 - is_ember) - 0.55 * is_ember, 0.26, 0.94)
    elif mode == "kintsugi_porcelain":
        # Raised 24k gold lacquer seams ultra-glossy (0.14); celadon porcelain smooth glaze (0.28); urushi lip rougher (0.52)
        is_gold = np.clip((r - b - 0.12) * 3.0, 0.0, 1.0) * np.clip((g - 0.42) * 2.4, 0.0, 1.0)
        is_dark = np.clip((0.55 - lum) * 2.5, 0.0, 1.0)
        height = np.clip(0.55 + 0.40 * is_gold - 0.35 * is_dark + 0.08 * lum, 0.0, 1.0)
        rough = np.clip(0.28 - 0.14 * is_gold + 0.28 * is_dark, 0.12, 0.72)
    elif mode == "engraved_brass":
        # Burnished brass face proud & glossy (0.22); dark incised astronomical engraving ticks deeply recessed & matte (0.78)
        height = np.clip(lum, 0.0, 1.0)
        is_groove = np.clip((0.46 - lum) * 3.2, 0.0, 1.0)
        rough = np.clip(0.20 + 0.14 * (1.0 - lum) + 0.56 * is_groove, 0.16, 0.86)
    else:  # stained_glass
        # Translucent jewel glass panes smooth & ultra-glossy (0.12); dark lead cames proud & satin-matte (0.68)
        is_lead = np.clip((0.24 - lum) * 5.0, 0.0, 1.0) * (a > 0.2)
        height = np.clip((0.42 + 0.25 * lum + 0.45 * is_lead) * a, 0.0, 1.0)
        rough = np.clip(0.14 + 0.56 * is_lead + 0.12 * (1.0 - a), 0.10, 0.82)

    return height, rough


def bake_pbr_pair(albedo_path: str, normal_path: str, rough_path: str, spec: dict) -> dict:
    """Bake tangent-space OpenGL normal map (RGB) and roughness map (RGB grayscale) from albedo PNG."""
    rgba = np.asarray(Image.open(albedo_path).convert("RGBA"), dtype=np.float64) / 255.0
    height, rough = _compute_height_and_roughness(rgba, spec)

    pad_mode = "wrap" if spec["tiling"] else "nearest"
    h_smooth = gaussian_filter(height, sigma=spec["blur_sigma"], mode=pad_mode)

    # Sobel X / Y gradients (OpenGL tangent-space convention: +X right, +Y up, +Z out!)
    gx = sobel(h_smooth, axis=1, mode=pad_mode)
    gy = sobel(h_smooth, axis=0, mode=pad_mode)
    strength = float(spec["normal_strength"])

    nx = -gx * strength
    ny = gy * strength  # flip Y so +Y points upward in OpenGL/Three.js tangent space
    nz = np.ones_like(nx)
    inv_len = 1.0 / np.sqrt(nx * nx + ny * ny + nz * nz)
    nx *= inv_len
    ny *= inv_len
    nz *= inv_len

    if not spec["tiling"]:
        # Neutral flat tangent normal (0, 0, 1) outside transparent mask so edges never show artifacts
        a = rgba[..., 3]
        nx *= a
        ny *= a
        nz = nz * a + (1.0 - a)

    n_rgb = np.stack([nx * 0.5 + 0.5, ny * 0.5 + 0.5, nz * 0.5 + 0.5], axis=-1)
    n_u8 = np.clip(np.round(n_rgb * 255.0), 0, 255).astype(np.uint8)
    Image.fromarray(n_u8, "RGB").save(normal_path, optimize=True)

    r_smooth = gaussian_filter(rough, sigma=0.5, mode=pad_mode)
    r_u8 = np.clip(np.round(r_smooth * 255.0), 0, 255).astype(np.uint8)
    r_rgb = np.stack([r_u8, r_u8, r_u8], axis=-1)
    Image.fromarray(r_rgb, "RGB").save(rough_path, optimize=True)

    return {
        "normal_shape": list(n_u8.shape),
        "rough_shape": list(r_rgb.shape),
        "normal_z_min": round(float(nz.min()), 4),
        "rough_min": round(float(r_smooth.min()), 4),
        "rough_max": round(float(r_smooth.max()), 4),
    }


def update_registry_pbr(reg_path: str, pbr_entries: dict[str, tuple[str, str]]) -> int:
    with open(reg_path, encoding="utf-8") as fh:
        reg = json.load(fh)
    for key, (n_file, r_file) in pbr_entries.items():
        if key not in reg or not isinstance(reg[key], dict):
            raise KeyError(f"Registry {reg_path} missing base texture entry '{key}'")
        reg[key]["normal_file"] = n_file
        reg[key]["roughness_file"] = r_file
    reg_sorted = {k: reg[k] for k in sorted(reg.keys())}
    tmp_path = reg_path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(reg_sorted, fh, indent=2)
        fh.write("\n")
    os.replace(tmp_path, reg_path)
    return len(reg_sorted)


def bake(names=None, tex_dir=DEFAULT_TEXTURES, reg_path=DEFAULT_REGISTRY):
    targets = list(names) if names else list(HERO_PBR_SPECS.keys())
    unknown = [n for n in targets if n not in HERO_PBR_SPECS]
    if unknown:
        raise ValueError(f"Unknown PBR target texture(s): {unknown}")

    results = []
    reg_updates = {}
    for key in targets:
        spec = HERO_PBR_SPECS[key]
        albedo_p = os.path.join(tex_dir, f"{key}.png")
        if not os.path.isfile(albedo_p):
            raise FileNotFoundError(f"Missing base albedo PNG: {albedo_p}")
        n_name = f"{key}_n.png"
        r_name = f"{key}_r.png"
        n_path = os.path.join(tex_dir, n_name)
        r_path = os.path.join(tex_dir, r_name)
        stats = bake_pbr_pair(albedo_p, n_path, r_path, spec)
        reg_updates[key] = (n_name, r_name)
        results.append(
            {
                "name": key,
                "normal_file": n_name,
                "roughness_file": r_name,
                "tiling": spec["tiling"],
                **stats,
            }
        )

    total = update_registry_pbr(reg_path, reg_updates)
    return {
        "schema": 1,
        "status": "pass",
        "summary": f"pbr_maps: baked {len(results)} tangent-space normal & roughness map pair(s) (registry={total})",
        "next_action": "Visually inspect *_n.png and *_r.png PBR companion maps via read_file",
        "maps": results,
        "registry_count": total,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Bake Sobel tangent-space normal & micro-roughness PBR maps")
    ap.add_argument("names", nargs="*", help="Optional subset of hero PBR texture keys")
    ap.add_argument("--textures", default=DEFAULT_TEXTURES, help="Texture directory (default: build/textures)")
    ap.add_argument("--registry", default=DEFAULT_REGISTRY, help="Registry JSON path (default: assets/effects/_textures.json)")
    args = ap.parse_args(argv)
    report = bake(names=args.names or None, tex_dir=args.textures, reg_path=args.registry)
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
