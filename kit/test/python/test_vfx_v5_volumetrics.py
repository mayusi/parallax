"""Tests for Parallax VFX v5.0 RTX CUDA volumetric flipbooks, shader utility maps & Craft Gate v4 diagnostics."""

from __future__ import annotations

import json
import os
import sys

import numpy as np
from PIL import Image

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
VFX_DIR = os.path.join(REPO_ROOT, "kit", "vfx")
if VFX_DIR not in sys.path:
    sys.path.insert(0, VFX_DIR)

import craft_gate as CG  # noqa: E402
import textures as TX  # noqa: E402
import v5_volumetrics as V5V  # noqa: E402


EXPECTED_VOLUMETRIC_FLIPBOOKS = (
    "gpu_sumi_ink_plume",
    "gpu_forge_fire_burst",
    "gpu_shockwave_dust_ring",
    "gpu_plasma_vortex_wisp",
)
EXPECTED_UTILITY_MAPS = (
    "flow_curl_seamless",
    "sakuga_slash_erosion",
    "refract_ripple_normal",
    "anisotropic_spark_streak",
)
ALL_V5_TEXTURES = EXPECTED_VOLUMETRIC_FLIPBOOKS + EXPECTED_UTILITY_MAPS


def test_v5_textures_registered_in_registry_and_exist_on_disk():
    reg_path = os.path.join(REPO_ROOT, "assets", "effects", "_textures.json")
    assert os.path.isfile(reg_path)
    reg = json.load(open(reg_path, encoding="utf-8"))
    for key in ALL_V5_TEXTURES:
        assert key in reg, f"{key} missing from assets/effects/_textures.json"
        entry = reg[key]
        want_grid = 8 if key in EXPECTED_VOLUMETRIC_FLIPBOOKS else 1
        assert entry["grid"] == want_grid
        assert entry["size"] == [1024, 1024]
        png_path = os.path.join(REPO_ROOT, "build", "textures", f"{key}.png")
        assert os.path.isfile(png_path), f"baked PNG missing: {png_path}"

        # Must pass textures.py --check (grid=1) AND native grid check
        for grid in ({1, want_grid}):
            checks = TX.check(png_path, grid=grid)
            failed = [c["name"] for c in checks if not c["ok"]]
            assert not failed, f"{key} failed textures.check(grid={grid}): {failed}"


def test_v5_flow_curl_seamless_is_periodic_in_rgb():
    arr = V5V.make_flow_curl_seamless(size=256)
    assert arr.shape == (256, 256, 4)
    # Periodic RG channels should match closely across opposite borders (wrapped wrap-around)
    rg = arr[..., :2].astype(np.float64) / 255.0
    h_seam = float(np.abs(rg[0, :] - rg[-1, :]).mean())
    v_seam = float(np.abs(rg[:, 0] - rg[:, -1]).mean())
    assert h_seam < 0.06, f"horizontal curl seam too large: {h_seam}"
    assert v_seam < 0.06, f"vertical curl seam too large: {v_seam}"
    assert V5V._max_grid_border_alpha(arr, grid=1) == 0.0


def test_v5_utility_maps_non_degenerate_and_border_zero(tmp_path):
    for name in EXPECTED_UTILITY_MAPS:
        arr = V5V.UTILITY_BUILDERS[name](size=256)
        assert arr.shape == (256, 256, 4)
        assert arr.dtype == np.uint8
        out = tmp_path / f"{name}.png"
        Image.fromarray(arr, "RGBA").save(out)
        checks = TX.check(str(out), grid=1)
        assert all(c["ok"] for c in checks), f"{name} failed checks: {checks}"
        assert V5V._max_grid_border_alpha(arr, grid=1) == 0.0


def test_v5_fast_volumetric_bake_roundtrip(tmp_path):
    out_dir = tmp_path / "textures"
    reg_path = tmp_path / "_textures.json"
    # Fast low-res sanity check of one GPU/CPU volumetric flipbook + utility map + registration
    res = V5V.bake_all(
        names=["gpu_shockwave_dust_ring", "anisotropic_spark_streak"],
        out_dir=str(out_dir),
        registry_path=str(reg_path),
        res_scale=0.25,
    )
    assert res["status"] == "pass", res
    assert res["registry_total"] == 2
    for row in res["textures"]:
        assert row["ok"] is True
        assert row["border_alpha_max"] == 0.0
        assert os.path.isfile(row["file"])


def test_craft_gate_v4_visual_diagnostics_reported_non_breaking():
    # Build synthetic 10-frame animated multi-hue textured sequence on dark studio backdrop
    frames = []
    yy, xx = np.mgrid[0:90, 0:160]
    for i in range(10):
        arr = np.full((90, 160, 3), 12.0, dtype=np.float64)
        if i >= 1:
            r = 8 + i * 3.5
            cx = 72 + i * 2.0
            dist = np.hypot(xx - cx, yy - 45)
            ang = np.arctan2(yy - 45, xx - cx)
            stripes = 0.65 + 0.35 * np.sin(ang * 9.0 + dist * 0.45 + i * 0.6)
            core = dist < r * 0.55
            rim = (dist >= r * 0.55) & (dist < r)
            arr[core, 0] = 245.0 * stripes[core]
            arr[core, 1] = 175.0 * stripes[core]
            arr[core, 2] = 50.0 * stripes[core]
            arr[rim, 0] = 55.0 * stripes[rim]
            arr[rim, 1] = 155.0 * stripes[rim]
            arr[rim, 2] = 240.0 * stripes[rim]
        frames.append((i / 24.0, arr))

    preset = {
        "version": 3,
        "duration": 1.0,
        "layers": [
            {
                "kind": "mesh",
                "name": "hero_core",
                "shape": "links",
                "uvDistort": {"map": "flow_curl_seamless", "strength": 0.1},
                "colorRamp": [[0, [255, 220, 120]], [1, [40, 120, 240]]],
                "depthFade": 1.5,
                "spring": {"freq": 4.0, "damp": 0.4},
            },
        ],
    }
    res = CG.evaluate(preset, frame_arrays=frames)
    assert res["status"] == "pass"
    m = res["metrics"]
    assert m["color_temperature_richness"] is not None and m["color_temperature_richness"] > 0.35
    assert m["motion_flow_continuity"] is not None and 0.0 <= m["motion_flow_continuity"] <= 1.0
    assert m["silhouette_layering_depth"] is not None and m["silhouette_layering_depth"] > 0.30
    diag = next(c for c in res["checks"] if c["name"] == "v5_visual_diagnostics")
    assert diag["ok"] is True
    sig = CG._preset_animation_signals(preset)
    assert sig["has_uv_distort"] is True
    assert sig["has_color_ramp"] is True
    assert sig["has_depth_fade"] is True
    assert sig["has_spring_or_breathe"] is True
    assert sig["has_articulated_links"] is True
