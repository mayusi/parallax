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
import placement_audit as PA  # noqa: E402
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


def test_placement_audit_pure_python_helpers():
    import pytest

    assert PA.parse_axis("+X") == (0, 1.0)
    assert PA.parse_axis("-Y") == (1, -1.0)
    assert PA.parse_axis("X-") == (0, -1.0)
    with pytest.raises(ValueError):
        PA.parse_axis("+Z")

    # 9-point footprint grid stays strictly inside XY AABB
    aabb = ((1.0, 2.0, 0.0), (3.0, 6.0, 2.0))
    pts = PA.sample_footprint_xy(aabb)
    assert len(pts) == 9
    assert pts[0] == (2.0, 4.0)
    for x, y in pts:
        assert 1.0 <= x <= 3.0 and 2.0 <= y <= 6.0

    # Multi-tier shelf elevation selection: sunk into shelf 1 (6.31) picks 6.31, not shelf 2 (8.51) or floor (1.31)
    hits_sunk = [
        {"z": 1.31, "support": "Floor", "penetrated": False, "is_center": True},
        {"z": 6.31, "support": "Shelf1", "penetrated": True, "is_center": True},
        {"z": 8.51, "support": "Shelf2", "penetrated": False, "is_center": True},
    ]
    chosen = PA.select_support_elevation(5.90, 7.10, hits_sunk)
    assert chosen is not None and chosen["support"] == "Shelf1" and chosen["max_z"] == pytest.approx(6.31)

    # Floating below an overhanging shelf (not penetrated) must snap DOWN to floor, never UP to shelf
    hits_float = [
        {"z": 1.31, "support": "Floor", "penetrated": False, "is_center": True},
        {"z": 3.50, "support": "OverhangShelf", "penetrated": False, "is_center": True},
    ]
    chosen_fl = PA.select_support_elevation(2.10, 2.90, hits_float)
    assert chosen_fl is not None and chosen_fl["support"] == "Floor" and chosen_fl["max_z"] == pytest.approx(1.31)

    # Sibling overlap checks: colliding vs stacked vs flat rug
    bin_a = ((0.0, 0.0, 0.5), (1.4, 1.4, 3.5))
    bin_b = ((0.8, 0.0, 0.5), (2.2, 1.4, 3.5))
    assert PA.check_aabb_sibling_overlap(bin_a, bin_b)["overlaps"] is True

    table = ((0.0, 0.0, 1.31), (3.0, 3.0, 4.11))
    laptop = ((1.0, 1.0, 4.11), (2.0, 1.8, 5.01))
    assert PA.check_aabb_sibling_overlap(table, laptop)["overlaps"] is False

    rug = ((-1.0, -1.0, 1.31), (4.0, 4.0, 1.39))
    assert PA.check_aabb_sibling_overlap(rug, table)["overlaps"] is False

    # Mount inference & report schema
    assert PA.infer_prop_mount({"asset": "hanging_industrial_lamp"}) == "ceiling"
    assert PA.infer_prop_mount({"asset": "ceramic_vase_01", "wall_snap_axis": "+Y"}) == "wall"
    assert PA.infer_prop_mount({"asset": "ceramic_vase_01", "mount": "shelf"}) == "shelf"

    rep = PA.build_audit_report(
        [{"prop": "A", "other": "Shelf", "defect": "sunk_into_support", "severity": "error", "delta_studs": -0.2}],
        checked_props=3,
    )
    assert rep["passed"] is False and rep["error_count"] == 1 and rep["warning_count"] == 0 and rep["checked_props"] == 3


def test_headless_blender_placement_audit_snap_and_verify(tmp_path):
    blender = P.find_blender()
    assert blender, "Blender executable required for placement_audit headless test"

    before_json = tmp_path / "contact_audit_before.json"
    after_json = tmp_path / "contact_audit_after.json"
    script = tmp_path / "run_placement_audit_test.py"
    script.write_text(
        f"""
import json, sys
import bpy, bmesh
from mathutils import Matrix

sys.path.insert(0, {V4_DIR!r})
import placement_audit as PA

bpy.ops.wm.read_factory_settings(use_empty=True)
col = bpy.context.scene.collection

def make_box(name, x0, x1, y0, y1, z0, z1):
    bm = bmesh.new()
    sx, sy, sz = x1 - x0, y1 - y0, z1 - z0
    cx, cy, cz = 0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (z0 + z1)
    # Build mesh centered at bottom-center local origin, then place via obj.location
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0.0, 0.0, sz * 0.5)) @ Matrix.Diagonal((sx, sy, sz, 1.0)))
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    obj.location = (cx, cy, z0)
    col.objects.link(obj)
    return obj

# Structural scene geometry
floor = make_box("Cafe_Floor", -10.0, 10.0, -10.0, 10.0, 0.0, 0.50)
shelf1 = make_box("Cafe_Shelf_Lower", -4.0, 4.0, 8.5, 10.0, 5.72, 6.00)
shelf2 = make_box("Cafe_Shelf_Upper", -4.0, 4.0, 8.5, 10.0, 8.00, 8.28)
table = make_box("Cafe_Table", -3.0, -1.0, -3.0, -1.0, 0.50, 3.30)
back_wall = make_box("Cafe_BackWall_Interior", -10.0, 10.0, 10.0, 11.4, 0.0, 12.0)

# Intentional defects:
# 1) ShelfVase sunk halfway through lower wooden shelf plank (min_z=5.55 vs shelf top 6.00)
shelf_vase = make_box("ShelfVase", -1.4, -0.6, 8.9, 9.6, 5.55, 6.75)
# 2) TableBox floating 0.60 studs above tabletop (min_z=3.90 vs table top 3.30)
table_box = make_box("TableBox", -2.4, -1.6, -2.4, -1.6, 3.90, 4.70)
# 3) ShelfWallClipper resting on shelf top (6.00) but penetrating 0.25 studs into back_wall (y=10.0)
shelf_clipper = make_box("ShelfWallClipper", 1.2, 2.0, 9.45, 10.25, 6.00, 7.10)
# 4) WallFrame floating 0.40 studs in front of back_wall (max_y=9.60 vs wall y=10.0)
wall_frame = make_box("WallFrame", -6.5, -5.0, 9.40, 9.60, 5.50, 7.50)
# 5) Two colliding floor bins overlapping by 0.50 studs in X
bin_a = make_box("AlleyBinA", 3.0, 4.2, -4.0, -2.8, 0.50, 3.50)
bin_b = make_box("AlleyBinB", 3.7, 4.9, -4.0, -2.8, 0.50, 3.50)
# Exempt / legitimate items:
pendant = make_box("CeilingPendant", 0.0, 0.8, 0.0, 0.8, 9.0, 11.0)
rug = make_box("CafeRug", -4.0, 0.0, -4.0, 0.0, 0.50, 0.58)

supports = [floor, shelf1, shelf2, table]
walls = [back_wall]

records = [
    {{"name": "ShelfVase", "obj": shelf_vase, "mount": "shelf"}},
    {{"name": "TableBox", "obj": table_box, "mount": "table"}},
    {{"name": "ShelfWallClipper", "obj": shelf_clipper, "mount": "shelf"}},
    {{"name": "WallFrame", "obj": wall_frame, "mount": "wall", "wall_snap_axis": "+Y"}},
    {{"name": "AlleyBinA", "obj": bin_a, "mount": "floor"}},
    {{"name": "AlleyBinB", "obj": bin_b, "mount": "floor"}},
    {{"name": "CeilingPendant", "obj": pendant, "mount": "ceiling"}},
    {{"name": "CafeRug", "obj": rug, "mount": "floor"}},
]

# Phase 1: Audit MUST catch all 5 defects and exempt CeilingPendant + CafeRug
before = PA.audit_scene_contacts(records, supports, walls, output_json={str(before_json)!r})
assert before["passed"] is False, f"Expected audit failure before snap: {{before}}"
by_key = {{(i["prop"], i["defect"]): i for i in before["issues"]}}
assert ("ShelfVase", "sunk_into_support") in by_key, f"Missed ShelfVase sunk_into_support: {{before['issues']}}"
assert by_key[("ShelfVase", "sunk_into_support")]["delta_studs"] < -0.40
assert ("TableBox", "floating") in by_key, f"Missed TableBox floating: {{before['issues']}}"
assert by_key[("TableBox", "floating")]["delta_studs"] > 0.55
assert ("ShelfWallClipper", "wall_penetration") in by_key, f"Missed ShelfWallClipper wall_penetration: {{before['issues']}}"
assert by_key[("ShelfWallClipper", "wall_penetration")]["delta_studs"] > 0.20
assert ("WallFrame", "floating") in by_key, f"Missed WallFrame floating: {{before['issues']}}"
assert ("AlleyBinA", "sibling_overlap") in by_key, f"Missed AlleyBinA/B sibling_overlap: {{before['issues']}}"
assert not any(i["prop"] in ("CeilingPendant", "CafeRug") for i in before["issues"]), f"False positive on exempt item: {{before['issues']}}"

# Phase 2: Snap every defective prop cleanly & separate colliding bin
cache = PA.BVHCache()
s_vase = PA.snap_prop_to_support(shelf_vase, supports, wall_objs=walls, bvh_cache=cache)
s_box = PA.snap_prop_to_support(table_box, supports, wall_objs=walls, bvh_cache=cache)
s_clip = PA.snap_prop_to_support(shelf_clipper, supports, wall_objs=walls, wall_clearance=0.02, bvh_cache=cache)
s_frame = PA.snap_prop_to_support(wall_frame, supports, wall_objs=walls, wall_snap_axis="+Y", bvh_cache=cache)
bin_b.location.x += 1.0
bpy.context.view_layer.update()
cache.invalidate(bin_b)

assert abs(PA.get_world_aabb(shelf_vase)[0][2] - 6.00) < 1e-3, f"ShelfVase did not snap to shelf1 top 6.00: {{s_vase}}"
assert abs(PA.get_world_aabb(table_box)[0][2] - 3.30) < 1e-3, f"TableBox did not snap to table top 3.30: {{s_box}}"
assert abs(PA.get_world_aabb(shelf_clipper)[0][2] - 6.00) < 1e-3, f"ShelfWallClipper lost shelf support: {{s_clip}}"
assert PA.get_world_aabb(shelf_clipper)[1][1] <= 9.985, f"ShelfWallClipper did not clear back wall: {{s_clip}}"
assert s_clip["wall_adjustment"] is not None and s_clip["wall_adjustment"]["axis"] == "-Y"
assert abs(PA.get_world_aabb(wall_frame)[1][1] - 9.998) < 1e-2, f"WallFrame not flush with wall: {{s_frame}}"

records[0]["snapped"] = s_vase
records[1]["snapped"] = s_box
records[2]["snapped"] = s_clip
records[3]["snapped"] = s_frame

# Phase 3: Re-audit MUST pass with 0 errors!
after = PA.audit_scene_contacts(records, supports, walls, output_json={str(after_json)!r}, bvh_cache=cache)
assert after["passed"] is True and after["error_count"] == 0, f"Expected 0 errors after snap, got: {{after}}"
assert len(after["snapped"]) == 4
print("PLACEMENT_AUDIT_BLENDER_OK")
""",
        encoding="utf-8",
    )

    proc = subprocess.run(
        [blender, "-b", "--factory-startup", "--python-exit-code", "2", "-P", str(script)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
        check=False,
    )
    assert proc.returncode == 0, f"Blender placement_audit test failed:\n{proc.stderr}\n{proc.stdout[-1200:]}"
    assert "PLACEMENT_AUDIT_BLENDER_OK" in proc.stdout
    assert before_json.is_file() and after_json.is_file()
    before_data = json.loads(before_json.read_text(encoding="utf-8"))
    after_data = json.loads(after_json.read_text(encoding="utf-8"))
    assert before_data["passed"] is False and before_data["error_count"] >= 5
    assert after_data["passed"] is True and after_data["error_count"] == 0

