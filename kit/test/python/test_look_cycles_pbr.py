"""Tests for Phase V2: look_blender.py Cycles GPU/CPU engine config, auto CC0 PBR scan resolution,
5-map mesh source resolution, SpotLight/SurfaceLight/Glass/Water Cycles rendering."""

import json
import os
import subprocess
import sys

import numpy as np
import pytest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO, "kit"))
sys.path.insert(0, os.path.join(REPO, "kit", "world"))

from blender_path import find_blender  # noqa: E402
import look_blender  # noqa: E402
import trims_pbr  # noqa: E402


def test_parse_engine_config_flags():
    assert look_blender.parse_engine_config([]) == {"engine": "auto", "samples": 64, "prefer_gpu": True}
    assert look_blender.parse_engine_config(["--engine", "cycles", "--samples", "32", "--cpu"]) == {
        "engine": "cycles",
        "samples": 32,
        "prefer_gpu": False,
    }
    assert look_blender.parse_engine_config(["--engine", "eevee"]) == {
        "engine": "eevee",
        "samples": 64,
        "prefer_gpu": True,
    }
    with pytest.raises(ValueError):
        look_blender.parse_engine_config(["--engine", "unknown"])


def test_resolve_part_scan_maps_mock_and_offline(tmp_path):
    sdir = tmp_path / "Concrete034"
    sdir.mkdir()
    trims_pbr.write_png(str(sdir / "Concrete034_Color.png"), np.full((32, 32, 3), 120, dtype=np.uint8))
    trims_pbr.write_png(str(sdir / "Concrete034_NormalGL.png"), np.full((32, 32, 3), [128, 128, 255], dtype=np.uint8))
    trims_pbr.write_png(str(sdir / "Concrete034_Roughness.png"), np.full((32, 32), 200, dtype=np.uint8))

    found = look_blender.resolve_part_scan_maps("Concrete", materials_dir=str(tmp_path))
    assert found is not None
    assert found["scan_id"] == "Concrete034"
    assert found["tile_studs"] > 0
    assert found["color"].endswith("Concrete034_Color.png")

    missing = look_blender.resolve_part_scan_maps("Concrete", materials_dir=str(tmp_path / "empty"))
    assert missing is None


def test_resolve_mesh_source_preserves_five_channel_maps(tmp_path):
    mesh_dir = tmp_path / "worldmeshes"
    mesh_dir.mkdir()
    (mesh_dir / "hero.fbx").write_bytes(b"Kaydara FBX Binary")
    (mesh_dir / "hero.mesh.json").write_text(json.dumps({"min": [-1, 0, -1], "max": [1, 2, 1]}), encoding="utf-8")
    for fn in ("hero.png", "hero__normal.png", "hero__roughness.png", "hero__metallic.png", "hero__emissive.png"):
        trims_pbr.write_png(str(mesh_dir / fn), np.full((16, 16, 3), 128, dtype=np.uint8))
    reg = {
        "hero": {
            "fbx": "hero.fbx",
            "texture": "hero.png",
            "emissive": True,
            "maps": {
                "color": "hero.png",
                "normal": "hero__normal.png",
                "roughness": "hero__roughness.png",
                "metallic": "hero__metallic.png",
                "emissive": "hero__emissive.png",
            },
        }
    }
    src = look_blender.resolve_mesh_source("hero", [str(mesh_dir)], reg=reg)
    assert src is not None
    assert src["emissive"] is True
    assert set(src["pbr_maps"].keys()) == {"color", "normal", "roughness", "metallic", "emissive"}


def test_cycles_headless_render_with_spot_area_glass_water(tmp_path):
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")

    world_json = tmp_path / "build" / "worlds" / "MiniCave.json"
    out_dir = tmp_path / "build" / "worlds" / "look" / "MiniCave"
    world_json.parent.mkdir(parents=True, exist_ok=True)
    world_data = {
        "name": "MiniCave",
        "lighting": {
            "clockTime": 23.0,
            "brightness": 0.6,
            "exposure": 0.6,
            "ambient": [36, 44, 58],
            "outdoorAmbient": [48, 62, 84],
            "atmosphere": {"density": 0.18, "color": [36, 62, 92], "haze": 1.0},
            "bloom": {"intensity": 0.5, "threshold": 1.1, "size": 20},
        },
        "parts": [
            {"name": "Floor", "pos": [0, -0.5, 0], "size": [30, 1, 30], "color": [64, 70, 78], "material": "Concrete"},
            {"name": "LagoonWater", "pos": [0, -1.5, -18], "size": [30, 1, 16], "color": [22, 68, 96], "material": "Glass", "transparency": 0.3},
            {"name": "GlassPanel", "pos": [0, 4, -4], "size": [8, 6, 0.2], "color": [120, 195, 235], "material": "Glass", "transparency": 0.75},
            {
                "name": "SpotFixture",
                "pos": [0, 11, 0],
                "size": [2, 0.5, 2],
                "color": [255, 210, 150],
                "material": "Neon",
                "children": [{"kind": "light", "spec": {"type": "spot", "face": "Bottom", "angle": 75, "color": [255, 210, 150], "range": 36, "brightness": 1.8, "shadows": True}}],
            },
            {
                "name": "ScreenPanel",
                "pos": [0, 4, -8],
                "size": [8, 4, 0.3],
                "color": [40, 215, 255],
                "material": "Neon",
                "children": [{"kind": "light", "spec": {"type": "surface", "face": "Back", "color": [40, 215, 255], "range": 24, "brightness": 1.4, "shadows": False}}],
            },
        ],
        "views": [{"name": "check", "at": [0, 5, 10], "target": [0, 3.5, -6], "fov": 60}],
    }
    world_json.write_text(json.dumps(world_data), encoding="utf-8")

    res = subprocess.run(
        [
            blender,
            "-b",
            "--factory-startup",
            "-P",
            os.path.join(REPO, "kit", "world", "look_blender.py"),
            "--",
            str(world_json),
            str(out_dir),
            "--res",
            "320x180",
            "--engine",
            "cycles",
            "--samples",
            "12",
        ],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr + "\n" + res.stdout
    verdict = json.loads([ln for ln in res.stdout.splitlines() if ln.strip().startswith("{")][-1])
    assert verdict["status"] == "pass"
    assert verdict["engine"]["engine"] == "CYCLES"
    assert (out_dir / "view_check.png").is_file()
    assert (out_dir / "view_check.png").stat().st_size > 2000
