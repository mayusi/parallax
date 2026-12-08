"""Tests for Parallax World v4 Blender-native environment authoring pipeline."""

from __future__ import annotations

import json
import os
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
V4_DIR = os.path.join(ROOT, "kit", "world", "v4")
PROP3D_DIR = os.path.join(ROOT, "kit", "world", "prop3d")
for _p in (V4_DIR, PROP3D_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import env_materials  # noqa: E402
import paths as P  # noqa: E402
import polyhaven_catalog as PH  # noqa: E402
import visual_critic  # noqa: E402


def test_polyhaven_catalog_structure_and_offline_cache():
    assert "urban_bistro" in PH.CURATED_PACKS
    pack = PH.CURATED_PACKS["urban_bistro"]
    assert len(pack["hdris"]) >= 3
    assert len(pack["models"]) >= 25
    summary = PH.list_cached_summary()
    assert isinstance(summary["hdris"], list)
    assert isinstance(summary["models"], list)
    assert isinstance(summary["textures"], list)


def test_graphic_textures_and_v4_roles(tmp_path):
    assert set(env_materials.STYLE_MODES) == {"photoreal_roblox", "cinema_blender", "stylized_aaa"}
    gfx = env_materials.generate_graphic_textures(str(tmp_path / "gfx"))
    for key in ("sign_storefront", "chalkboard_menu", "wall_art_1", "wall_art_2", "leaf_sprig"):
        assert os.path.isfile(gfx[key])
        assert os.path.getsize(gfx[key]) > 500
    for role in ("brick_heritage", "asphalt_wet", "sidewalk_paver", "plaster_cafe_warm", "hardwood_oak"):
        cfg, maps = env_materials.resolve_v4_maps(role)
        assert cfg["tile_studs"] > 0
        assert isinstance(maps, dict)


def test_visual_critic_heuristic_metrics(tmp_path):
    gfx = env_materials.generate_graphic_textures(str(tmp_path / "gfx"))
    res = visual_critic.critique_render(gfx["sign_storefront"], use_vlm=False)
    assert res["status"] == "metrics_only"
    assert res["metrics"]["dynamic_range"] > 0.1
    assert res["metrics"]["detail_energy"] > 0.0


def test_headless_blender_v4_molded_building_foliage_and_shaders(tmp_path):
    blender = P.find_blender()
    assert blender, "Blender executable required for World v4 headless integration test"
    gfx_dir = str(tmp_path / "gfx")
    env_materials.generate_graphic_textures(gfx_dir)

    spec = {
        "name": "smoke_v4_block",
        "style_mode": "stylized_aaa",
        "out_dir": str(tmp_path / "out"),
        "resolution": [320, 180],
        "samples": 8,
        "atmosphere": {"hdri": "belfast_sunset_puresky", "volumetric_density": 0.0, "exposure": 0.1},
        "buildings": [
            {
                "name": "SmokeCafe",
                "location": [0.0, 0.0, 0.52],
                "width": 26.0,
                "depth": 20.0,
                "floors": 2,
                "floor_height": 13.0,
                "hero_detail": True,
                "openings": [
                    {"facade": "front", "floor": 0, "kind": "door", "offset": -5.5, "width": 6.0, "height": 9.8, "sill": 0.0},
                    {"facade": "front", "floor": 0, "kind": "storefront", "offset": 4.2, "width": 9.5, "height": 8.0, "sill": 1.6},
                    {"facade": "front", "floor": 1, "kind": "window", "offset": 0.0, "width": 4.2, "height": 6.0, "sill": 2.6},
                ],
            }
        ],
        "trees": [{"name": "SmokeTree", "location": [-16.0, -15.0, 0.52], "height": 22.0, "seed": 3}],
        "ivy": [{"name": "SmokeIvy", "origin": [13.2, 4.0, 0.52], "normal": [1.0, 0.0, 0.0], "width": 5.0, "height": 12.0, "count": 20}],
        "string_lights": [{"name": "SmokeLights", "start": [13.0, -6.0, 15.0], "end": [26.0, -6.0, 15.0], "sag": 1.5, "spacing": 3.0, "emit_lights": False}],
        "props": [],
        "lights": [{"name": "SmokeInterior", "type": "point", "location": [0.0, 0.0, 8.0], "energy": 350.0}],
        "views": [{"name": "smoke_view", "at": [18.0, -28.0, 6.5], "target": [0.0, 0.0, 9.0], "fov": 50}],
    }
    spec_path = tmp_path / "smoke_v4.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    # Pre-create graphics inside out_dir/graphics so headless Blender loads them cleanly without PIL
    env_materials.generate_graphic_textures(str(tmp_path / "out" / "graphics"))

    proc = subprocess.run(
        [blender, "-b", "--factory-startup", "--python-exit-code", "2", "-P", os.path.join(V4_DIR, "scene_composer.py"), "--", str(spec_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        check=False,
    )
    assert proc.returncode == 0, f"scene_composer failed:\n{proc.stderr}\n{proc.stdout[-800:]}"
    assert (tmp_path / "out" / "smoke_v4_block_stylized_aaa.blend").is_file()
    render_png = tmp_path / "out" / "renders_stylized_aaa" / "smoke_view.png"
    assert render_png.is_file() and render_png.stat().st_size > 5000
