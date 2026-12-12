"""Tests for Parallax World v4 Blender-native environment authoring pipeline."""

from __future__ import annotations

import json
import os
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
V4_DIR = os.path.join(ROOT, "kit", "world", "v4")
if V4_DIR not in sys.path:
    sys.path.insert(0, V4_DIR)

import asset_forge  # noqa: E402
import cli as v4_cli  # noqa: E402
import env_materials  # noqa: E402
import micro_detail_engine as MDE  # noqa: E402
import placement_audit as PA  # noqa: E402
import polyhaven_catalog as PH  # noqa: E402
import roblox_export_v4  # noqa: E402
import terrain_sculpt as TS  # noqa: E402
import vignette_dresser as VD  # noqa: E402
import visual_critic  # noqa: E402
import world_director as WD  # noqa: E402


def _find_blender() -> str | None:
    return v4_cli._find_blender()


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
    blender = _find_blender()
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
    blender = _find_blender()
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


def test_placement_audit_classify_scene_objects_multi_biome():
    class _FakeMesh:
        def __init__(self, name: str, obj_type: str = "MESH", props: dict | None = None):
            self.name = name
            self.type = obj_type
            self._props = props or {}

        def get(self, key: str, default=None):
            return self._props.get(key, default)

    objs = [
        # Supports across all 3 biomes
        _FakeMesh("HeroCafe_Floor"),
        _FakeMesh("AzureSail_BarCounter"),
        _FakeMesh("AzureSail_Shelf_1", props={"v4_support_role": "shelf"}),
        _FakeMesh("Coastal_Promenade"),
        _FakeMesh("Coastal_Boardwalk_Deck"),
        _FakeMesh("Coastal_Waterfront_Terrace"),
        _FakeMesh("Pavilion_Steps"),
        _FakeMesh("Shophouse_Counter_Main"),
        _FakeMesh("AlleyCobble_Ground"),
        _FakeMesh("Yokocho_Plinth"),
        _FakeMesh("CustomPropGround", props={"v4_support_role": "ground"}),
        # Walls across all 3 biomes
        _FakeMesh("HeroCafe_Exterior"),
        _FakeMesh("HeroCafe_Interior"),
        _FakeMesh("AzureSail_GlassWall_Front"),
        _FakeMesh("AzureSail_Pavilion_BackWall"),
        _FakeMesh("Coastal_Seawall"),
        _FakeMesh("Kurogane_Shophouse_SideWall"),
        _FakeMesh("CustomTaggedWall", props={"v4_wall_role": "wall"}),
        # Water planes (must NOT be classified as solid supports by default!)
        _FakeMesh("Coastal_Ocean"),
        _FakeMesh("Coastal_OceanWater"),
        _FakeMesh("Harbor_WaterPlane"),
        # Excluded non-support / non-mesh items
        _FakeMesh("V4_AtmosphereVolume"),
        _FakeMesh("HeroCafe_Glass"),
        _FakeMesh("Skyline_DistantTower"),
        _FakeMesh("Cam_Hero", obj_type="CAMERA"),
    ]

    supports, walls = PA.classify_scene_objects(objs)
    sup_names = {o.name for o in supports}
    wall_names = {o.name for o in walls}

    assert {
        "HeroCafe_Floor",
        "AzureSail_BarCounter",
        "AzureSail_Shelf_1",
        "Coastal_Promenade",
        "Coastal_Boardwalk_Deck",
        "Coastal_Waterfront_Terrace",
        "Pavilion_Steps",
        "Shophouse_Counter_Main",
        "AlleyCobble_Ground",
        "Yokocho_Plinth",
        "CustomPropGround",
    } == sup_names
    assert {
        "HeroCafe_Exterior",
        "HeroCafe_Interior",
        "AzureSail_GlassWall_Front",
        "AzureSail_Pavilion_BackWall",
        "Coastal_Seawall",
        "Kurogane_Shophouse_SideWall",
        "CustomTaggedWall",
    } == wall_names

    # Ocean/water excluded by default, opt-in via include_water_as_support=True
    for wname in ("Coastal_Ocean", "Coastal_OceanWater", "Harbor_WaterPlane"):
        assert wname not in sup_names and wname not in wall_names
    supports_with_water, _ = PA.classify_scene_objects(objs, include_water_as_support=True)
    assert {"Coastal_Ocean", "Coastal_OceanWater", "Harbor_WaterPlane"}.issubset({o.name for o in supports_with_water})


def test_polyhaven_curated_multi_biome_packs():
    for pack_name in ("urban_bistro", "coastal_pavilion", "twilight_alley", "venetian_piazza", "dark_exoplanet", "gothic_conservatory"):
        assert pack_name in PH.CURATED_PACKS, f"Missing curated pack '{pack_name}'"
        pack = PH.CURATED_PACKS[pack_name]
        assert isinstance(pack.get("hdris"), list) and len(pack["hdris"]) >= 3
        assert isinstance(pack.get("textures"), list) and len(pack["textures"]) >= 6
        assert isinstance(pack.get("models"), list) and len(pack["models"]) >= 25
        for kind in ("hdris", "textures", "models"):
            ids = pack[kind]
            assert all(isinstance(x, str) and x.strip() for x in ids)
            assert len(ids) == len(set(ids)), f"Duplicate IDs in {pack_name}.{kind}"


def test_venetian_material_roles_and_graphics(tmp_path):
    venetian_roles = (
        "venetian_istrian_stone",
        "venetian_terracotta_plaster",
        "venetian_ochre_plaster",
        "venetian_cream_plaster",
        "carrara_marble_check",
        "venetian_piazza_pavers",
        "verdigris_bronze",
        "gondola_mahogany",
        "crimson_velvet",
        "terracotta_roof_tile",
        "venetian_lantern_glass",
    )
    for role in venetian_roles:
        cfg, maps = env_materials.resolve_v4_maps(role)
        assert cfg["tile_studs"] > 0
        assert isinstance(maps, dict)

    gfx = env_materials.generate_graphic_textures(str(tmp_path / "gfx_venice"), force=True, biome="venetian_piazza")
    for key in ("sign_san_lorenzo", "chalkboard_san_lorenzo", "sign_biome", "chalkboard_biome"):
        assert key in gfx and os.path.isfile(gfx[key]) and os.path.getsize(gfx[key]) > 500


def test_visual_critic_contact_gate_rubric_concept_and_siglip2(tmp_path, monkeypatch):
    assert visual_critic.classify_view_kind("renders/01_hero_street_corner.png") == "hero"
    assert visual_critic.classify_view_kind("renders/audit_01_shelves.png") == "forensic_closeup"
    assert visual_critic.classify_view_kind("renders/closeup_ramen_counter.png") == "forensic_closeup"

    gfx = env_materials.generate_graphic_textures(str(tmp_path / "gfx"))
    sample_png = gfx["sign_storefront"]

    # Passing contact_audit.json does not block
    pass_audit = tmp_path / "contact_audit_pass.json"
    pass_audit.write_text(json.dumps(PA.build_audit_report([], checked_props=12)), encoding="utf-8")
    res_ok = visual_critic.critique_render(
        sample_png,
        use_vlm=False,
        contact_audit_path=pass_audit,
        auto_discover_contact_audit=False,
    )
    assert res_ok["contact_audit"]["passed"] is True
    assert res_ok["blocked_by_contact_audit"] is False

    # Failing contact_audit.json MUST block passed=True and emit CRITICAL Fix Tickets naming prop/defect/delta
    fail_audit = tmp_path / "contact_audit_fail.json"
    fail_payload = PA.build_audit_report(
        [
            {
                "prop": "Cafe_ShelfVase_1",
                "other": "HeroCafe_Shelf_1",
                "defect": "sunk_into_support",
                "severity": "error",
                "delta_studs": -0.22,
                "message": "Sunk into shelf",
            },
            {
                "prop": "Cafe_TableMug",
                "other": "Cafe_Table_1",
                "defect": "floating",
                "severity": "error",
                "delta_studs": 0.14,
                "message": "Floating above table",
            },
        ],
        checked_props=12,
    )
    fail_audit.write_text(json.dumps(fail_payload), encoding="utf-8")
    res_fail = visual_critic.critique_render(
        sample_png,
        use_vlm=False,
        contact_audit_path=fail_audit,
        auto_discover_contact_audit=False,
    )
    assert res_fail["passed"] is False
    assert res_fail["status"] == "fail"
    assert res_fail["blocked_by_contact_audit"] is True
    tickets_joined = "\n".join(res_fail["fix_tickets"])
    assert "CRITICAL [contact_audit]" in tickets_joined
    assert "Cafe_ShelfVase_1" in tickets_joined and "sunk_into_support" in tickets_joined
    assert "Cafe_TableMug" in tickets_joined and "floating" in tickets_joined

    # FLUX.2 concept generator dry-run is offline-safe and deterministic
    concept_res = visual_critic.generate_concept(
        "azure_sail_pavilion",
        "sunlit coastal travertine cafe pavilion",
        style_mode="cinema_blender",
        out_dir=tmp_path / "concepts",
        dry_run=True,
    )
    assert concept_res["status"] == "dry_run"
    assert concept_res["image"].endswith("azure_sail_pavilion_cinema_blender.png")
    assert "sunlit coastal travertine cafe pavilion" in concept_res["prompt"]

    # SigLIP2 helper returns None cleanly when local cache is absent (never blocks offline runs)
    monkeypatch.setattr(visual_critic, "cache_root", lambda: str(tmp_path / "empty_cache"))
    assert visual_critic.score_siglip2_alignment(sample_png, "coastal pavilion") is None


def test_roblox_export_tri_budget_lighting_collision_and_cli_parsing():
    import pytest

    # Hard <= 20,000-tri Roblox MeshPart budget enforcement
    assert roblox_export_v4.resolve_tri_budget() == (20000, 18500)
    eff_max, eff_target = roblox_export_v4.resolve_tri_budget(max_tris=57397)
    assert eff_max == 20000 and eff_target <= 20000
    eff_max2, eff_target2 = roblox_export_v4.resolve_tri_budget(max_tris=12000, target_tris=19000)
    assert eff_max2 == 12000 and eff_target2 == 12000

    # Multi-biome Roblox Lighting moods
    assert roblox_export_v4.resolve_lighting_mood({"ground_mode": "coastal_waterfront"}) == "coastal_sun"
    assert roblox_export_v4.resolve_lighting_mood({"ground_mode": "twilight_alley"}) == "twilight_neon"
    assert roblox_export_v4.resolve_lighting_mood({"ground_mode": "dark_exoplanet"}) == "exoplanet_dark"
    assert roblox_export_v4.resolve_lighting_mood({"atmosphere": {"hdri": "belfast_sunset_puresky"}}) == "golden_hour"
    bp_l, man_l = roblox_export_v4.build_roblox_lighting({"ground_mode": "twilight_alley"}, sky_name="kurogane_v4_sky")
    assert bp_l["sky"] == "kurogane_v4_sky" and man_l["LightingMood"] == "twilight_neon"

    # Walkable structural vs decorative collision separation
    assert roblox_export_v4.classify_collision_class("AzureSail_Floor", "Architecture") == (True, "structural")
    assert roblox_export_v4.classify_collision_class("Coastal_Promenade", "Street_And_Alley") == (True, "structural")
    assert roblox_export_v4.classify_collision_class("Coastal_Ocean", "Street_And_Alley") == (False, "decorative")
    assert roblox_export_v4.classify_collision_class("Palm_Canopy", "Botanical_Foliage") == (False, "decorative")
    assert roblox_export_v4.classify_collision_class("Cafe_Table_1", "Hero_Props_And_Clutter") == (False, "decorative")

    # CLI parser coverage: allowed forge sources (polyhaven/cad/local) vs banned AI-3D sources (trellis2/hunyuan3d21)
    parser = v4_cli.build_parser()
    a_concept = parser.parse_args(
        ["concept", "azure_sail", "--prompt", "waterfront pavilion", "--style", "stylized_aaa", "--dry-run"]
    )
    assert a_concept.cmd == "concept" and a_concept.name == "azure_sail" and a_concept.dry_run is True

    a_forge_ph = parser.parse_args(["forge", "Lantern_01", "--source", "polyhaven", "--res", "1k"])
    assert a_forge_ph.cmd == "forge" and a_forge_ph.spec_or_id == "Lantern_01" and a_forge_ph.source == "polyhaven"

    a_forge_cad = parser.parse_args(["forge", "exo_rover_6x6", "--source", "cad"])
    assert a_forge_cad.cmd == "forge" and a_forge_cad.source == "cad"

    a_forge_loc = parser.parse_args(["forge", "custom_mesh", "--source", "local", "--path", "models/chair.glb"])
    assert a_forge_loc.cmd == "forge" and a_forge_loc.source == "local"

    for banned_src in ("trellis2", "hunyuan3d21"):
        with pytest.raises(SystemExit):
            parser.parse_args(["forge", "bad_asset", "--source", banned_src])

    a_build = parser.parse_args(
        ["build", "scene_v4.json", "--style", "photoreal_roblox", "--no-audit-cams", "--force-graphics", "--cams", "01_hero"]
    )
    assert a_build.no_audit_cams is True and a_build.force_graphics is True and a_build.cams == "01_hero"

    a_crit = parser.parse_args(
        ["critique", "01.png", "--no-vlm", "--contact-audit", "contact_audit.json", "--concept", "concept.png"]
    )
    assert a_crit.cmd == "critique" and a_crit.contact_audit == "contact_audit.json" and a_crit.concept == "concept.png"

    a_comp = parser.parse_args(["compile", "blueprint.json", "--out", "scene_v4.json"])
    assert a_comp.cmd == "compile" and a_comp.blueprint == "blueprint.json" and a_comp.out == "scene_v4.json"

    a_exp = parser.parse_args(["export-roblox", "scene_v4.json", "--bake-pbr"])
    assert a_exp.cmd == "export-roblox" and a_exp.bake_pbr is True


def test_generative_3d_ai_hard_banned():
    import pytest

    for banned in ("trellis2", "hunyuan3d21", "partcrafter", "gpu", "ai3d"):
        with pytest.raises(ValueError):
            asset_forge.resolve_asset({"id": "banned_prop", "source": banned, "prompt": "sci-fi rover"})

    for bad_path in (
        "build/worldprops/make/exo_rover_6x6/exo_rover_6x6.glb",
        r"C:\repo\build\worldprops\make\venetian_winged_lion\venetian_winged_lion.glb",
        "assets/foo.trellis.glb",
        "assets/bar.hunyuan.glb",
    ):
        assert asset_forge.is_disallowed_ai3d_path(bad_path) is True
        with pytest.raises(ValueError):
            asset_forge.resolve_asset({"id": "stale_ai", "source": "local", "path": bad_path})

    assert not hasattr(asset_forge, "forge_tier2_gpu")


def test_placement_audit_venetian_classification_and_water_mount(tmp_path):
    class _FakeMesh:
        def __init__(self, name: str, obj_type: str = "MESH", props: dict | None = None):
            self.name = name
            self.type = obj_type
            self._props = props or {}

        def get(self, key: str, default=None):
            return self._props.get(key, default)

    objs = [
        _FakeMesh("Piazza_SanLorenzo_Pavers"),
        _FakeMesh("Venetian_Quay_West"),
        _FakeMesh("Canal_Riva_Steps"),
        _FakeMesh("SanLorenzo_Bridge_Deck"),
        _FakeMesh("Palazzo_Loggia_Floor"),
        _FakeMesh("HeroPalazzo_Gallery"),
        _FakeMesh("SanLorenzo_Fountain_Basin"),
        _FakeMesh("Fountain_Lion_Pedestal"),
        _FakeMesh("CustomPedestal", props={"v4_support_role": "pedestal"}),
        # Walls
        _FakeMesh("HeroPalazzo_Exterior"),
        _FakeMesh("HeroPalazzo_Interior"),
        _FakeMesh("HeroPalazzo_GlassWall"),
        _FakeMesh("Palazzo_EastWall"),
        # Water planes (MUST be excluded from solid supports by default!)
        _FakeMesh("Grand_CanalWater"),
        _FakeMesh("SanLorenzo_FountainWater"),
        _FakeMesh("Venetian_Ocean"),
        _FakeMesh("Lagoon_Water"),
    ]
    supports, walls = PA.classify_scene_objects(objs)
    sup_names = {o.name for o in supports}
    wall_names = {o.name for o in walls}

    assert {
        "Piazza_SanLorenzo_Pavers",
        "Venetian_Quay_West",
        "Canal_Riva_Steps",
        "SanLorenzo_Bridge_Deck",
        "Palazzo_Loggia_Floor",
        "HeroPalazzo_Gallery",
        "SanLorenzo_Fountain_Basin",
        "Fountain_Lion_Pedestal",
        "CustomPedestal",
    } == sup_names
    assert {
        "HeroPalazzo_Exterior",
        "HeroPalazzo_Interior",
        "HeroPalazzo_GlassWall",
        "Palazzo_EastWall",
    } == wall_names
    for wname in ("Grand_CanalWater", "SanLorenzo_FountainWater", "Venetian_Ocean", "Lagoon_Water"):
        assert wname not in sup_names and wname not in wall_names

    # mount="water" inference
    assert PA.infer_prop_mount({"name": "Canal_Gondola_1", "mount": "water"}) == "water"
    assert PA.infer_prop_mount({"name": "Mooring_Pole_1", "snap_to": "water"}) == "water"
    assert PA.infer_prop_mount({"name": "Venetian_Gondola", "asset": "gondola_01"}) == "water"

    # Real headless Blender check: mount="water" gondola passes with 0 errors even over empty canal,
    # while a floating piazza prop is still strictly caught!
    blender = _find_blender()
    assert blender
    script = tmp_path / "run_venetian_water_mount.py"
    script.write_text(
        f"""
import sys, bpy, bmesh
from mathutils import Matrix

sys.path.insert(0, {V4_DIR!r})
import placement_audit as PA

bpy.ops.wm.read_factory_settings(use_empty=True)
col = bpy.context.scene.collection

def make_box(name, x0, x1, y0, y1, z0, z1):
    bm = bmesh.new()
    sx, sy, sz = x1 - x0, y1 - y0, z1 - z0
    cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0.0, 0.0, sz * 0.5)) @ Matrix.Diagonal((sx, sy, sz, 1.0)))
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    obj.location = (cx, cy, z0)
    col.objects.link(obj)
    return obj

quay = make_box("Venetian_Quay_West", -30.0, -13.0, -20.0, 20.0, 0.0, 2.60)
canal_water = make_box("Grand_CanalWater", -13.0, 13.0, -20.0, 20.0, -0.1, 0.0)
gondola = make_box("Canal_Gondola_1", -4.0, -2.0, -4.0, 4.0, -0.2, 0.9)
mooring_pole = make_box("Mooring_Pole_1", -4.4, -4.1, -0.2, 0.2, -1.0, 5.0)
fountain_ped = make_box("Fountain_Pedestal", -22.0, -18.0, -2.0, 2.0, 2.60, 5.40)
lion_statue = make_box("WingedLion", -20.8, -19.2, -0.8, 0.8, 5.40, 8.20)
floating_chair = make_box("FloatingPiazzaChair", -16.0, -14.5, 4.0, 5.5, 3.20, 6.00)

supports, walls = PA.classify_scene_objects([quay, canal_water, fountain_ped])
assert canal_water not in supports and quay in supports and fountain_ped in supports

# With floating_chair included -> caught; gondola + mooring_pole + lion_statue produce 0 issues
rep_bad = PA.audit_scene_contacts(
    [
        {{"name": "Canal_Gondola_1", "obj": gondola, "mount": "water"}},
        {{"name": "Mooring_Pole_1", "obj": mooring_pole, "mount": "water"}},
        {{"name": "WingedLion", "obj": lion_statue, "mount": "surface"}},
        {{"name": "FloatingPiazzaChair", "obj": floating_chair, "mount": "floor"}},
    ],
    supports,
    walls,
)
assert rep_bad["passed"] is False
assert [i["prop"] for i in rep_bad["issues"]] == ["FloatingPiazzaChair"]
assert rep_bad["issues"][0]["defect"] == "floating"

# Snap FloatingPiazzaChair onto quay -> full Venetian scene passes with 0 errors!
PA.snap_prop_to_support(floating_chair, supports)
rep_ok = PA.audit_scene_contacts(
    [
        {{"name": "Canal_Gondola_1", "obj": gondola, "mount": "water"}},
        {{"name": "Mooring_Pole_1", "obj": mooring_pole, "mount": "water"}},
        {{"name": "WingedLion", "obj": lion_statue, "mount": "surface"}},
        {{"name": "FloatingPiazzaChair", "obj": floating_chair, "mount": "floor"}},
    ],
    supports,
    walls,
)
assert rep_ok["passed"] is True and rep_ok["error_count"] == 0
print("VENETIAN_WATER_MOUNT_OK")
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [blender, "-b", "--factory-startup", "--python-exit-code", "2", "-P", str(script)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, f"Venetian water mount test failed:\n{proc.stderr}\n{proc.stdout[-800:]}"
    assert "VENETIAN_WATER_MOUNT_OK" in proc.stdout


def test_hull_containment_and_hero_craft_helpers(tmp_path):
    # Pure-Python PCA frame & mesh craft telemetry checks
    (_, ax_l, ax_t) = PA.compute_horizontal_pca_frame([(-5.0, 0.0), (5.0, 0.0), (0.0, -1.0), (0.0, 1.0)])
    assert abs(abs(ax_l[0]) - 1.0) < 1e-6 and abs(abs(ax_t[1]) - 1.0) < 1e-6

    boxy = PA.evaluate_mesh_craft_telemetry("CubeBench", verts=8, polys=6, tris=12, smooth_polys=0, axis_aligned_ratio=1.0)
    assert boxy["boxy_primitive_warning"] is True and boxy["has_smooth_shading"] is False
    sculpted = PA.evaluate_mesh_craft_telemetry("TuftedChair", verts=240, polys=220, tris=440, smooth_polys=220, axis_aligned_ratio=0.1)
    assert sculpted["boxy_primitive_warning"] is False and sculpted["has_smooth_shading"] is True

    # Headless Blender synthetic test: curved tapered hull catches poking flat foredeck & passes conforming deck
    blender = _find_blender()
    assert blender
    script = tmp_path / "run_hull_containment_synthetic.py"
    script.write_text(
        f"""
import math, sys, bpy, bmesh
from mathutils import Matrix

sys.path.insert(0, {V4_DIR!r})
import placement_audit as PA

bpy.ops.wm.read_factory_settings(use_empty=True)
col = bpy.context.scene.collection

# Build a yaw-rotated tapered curved boat hull (L=16, max half-beam=1.5)
bm = bmesh.new()
rings = []
for i in range(17):
    u = -1.0 + 2.0 * (i / 16.0)
    y = u * 8.0
    b = max(0.08, 1.5 * math.sin(math.pi * (i / 16.0)) ** 0.8)
    pts = [(-b, y, 1.2), (-b * 0.6, y, 0.2), (0.0, y, 0.0), (b * 0.6, y, 0.2), (b, y, 1.2)]
    rings.append([bm.verts.new(p) for p in pts])
for r0, r1 in zip(rings[:-1], rings[1:]):
    for k in range(4):
        bm.faces.new((r0[k], r1[k], r1[k + 1], r0[k + 1]))
me = bpy.data.meshes.new("CurvedHull")
bm.to_mesh(me)
bm.free()
hull = bpy.data.objects.new("CurvedHull", me)
hull.rotation_euler = (0.0, 0.0, math.radians(33.0))
col.objects.link(hull)

def make_local_box(name, x0, x1, y0, y1, z0, z1):
    b2 = bmesh.new()
    m = Matrix.Translation((0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (z0 + z1))) @ Matrix.Diagonal((x1 - x0, y1 - y0, z1 - z0, 1.0))
    bmesh.ops.create_cube(b2, size=1.0, matrix=m)
    m2 = bpy.data.meshes.new(name)
    b2.to_mesh(m2)
    b2.free()
    o = bpy.data.objects.new(name, m2)
    o.rotation_euler = hull.rotation_euler
    col.objects.link(o)
    return o

# Flat wide foredeck poking outside the tapered bow (at y=6.0 hull half-beam is ~0.69, deck is ±1.10!)
poking_deck = make_local_box("PokingForedeck", -1.10, 1.10, 3.0, 6.0, 0.85, 0.95)
# Conforming narrow deck well inside the hull
clean_deck = make_local_box("CleanMidDeck", -0.75, 0.75, -2.0, 2.0, 0.45, 0.55)

res_bad = PA.audit_hull_containment(hull, [poking_deck], tolerance=0.02)
assert res_bad["passed"] is False and res_bad["violation_count"] == 1
assert res_bad["max_overshoot"] > 0.30, f"Expected overshoot > 0.30, got {{res_bad}}"

res_ok = PA.audit_hull_containment(hull, [clean_deck], tolerance=0.02)
assert res_ok["passed"] is True and res_ok["violation_count"] == 0, f"Expected clean pass, got {{res_ok}}"

# Hero mesh craft: 8-vert cube triggers boxy_primitive_warning; smooth sphere passes
craft_box = PA.audit_hero_mesh_craft(clean_deck, min_smooth_verts=40)
assert craft_box["boxy_primitive_warning"] is True and craft_box["verts"] == 8

bm_s = bmesh.new()
bmesh.ops.create_uvsphere(bm_s, u_segments=16, v_segments=12, radius=1.0)
me_s = bpy.data.meshes.new("SmoothCushion")
bm_s.to_mesh(me_s)
bm_s.free()
for p in me_s.polygons:
    p.use_smooth = True
smooth_obj = bpy.data.objects.new("SmoothCushion", me_s)
col.objects.link(smooth_obj)
craft_ok = PA.audit_hero_mesh_craft(smooth_obj, min_smooth_verts=40)
assert craft_ok["boxy_primitive_warning"] is False and craft_ok["has_smooth_shading"] is True
print("HULL_AND_CRAFT_SYNTHETIC_OK")
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [blender, "-b", "--factory-startup", "--python-exit-code", "2", "-P", str(script)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, f"Synthetic hull/craft test failed:\n{proc.stderr}\n{proc.stdout[-800:]}"
    assert "HULL_AND_CRAFT_SYNTHETIC_OK" in proc.stdout


def test_venetian_gondola_hull_containment_and_craft(tmp_path):
    blender = _find_blender()
    assert blender, "Blender executable required for Venetian gondola craft regression test"

    script = tmp_path / "run_venetian_gondola_craft.py"
    script.write_text(
        f"""
import math, sys, bpy
from mathutils import Vector

sys.path.insert(0, {V4_DIR!r})
import arch_molded
import placement_audit as PA

bpy.ops.wm.read_factory_settings(use_empty=True)
col = bpy.context.scene.collection

mats = {{
    k: bpy.data.materials.new(f"mat_{{k}}")
    for k in ("gondola_mahogany", "cedar_slats", "crimson_velvet", "brass", "iron", "venetian_lantern_glass")
}}

objs = arch_molded.build_venetian_gondola("AuditGondola", (2.5, -4.0, 0.0), 17.0, 0.0, mats, col)
bpy.context.view_layer.update()

by_suffix = {{o.name.split("AuditGondola_", 1)[1]: o for o in objs if o.type == "MESH" and "AuditGondola_" in o.name}}
hull = by_suffix["Hull"]
foredeck = by_suffix["Foredeck"]
deck = by_suffix["Deck"]
chair_frame = by_suffix["ChairFrame"]
velvet_seat = by_suffix["VelvetSeat"]
brass_armrests = by_suffix["BrassArmrests"]
brass_ferro = by_suffix["BrassFerro"]
bow_lantern = by_suffix["BowLantern"]

# 1) Zero vertices of foredeck/stern-deck/floorboards/chair/velvet/armrests may poke outside curved hull
cache = PA.BVHCache()
containment = PA.audit_hull_containment(
    hull,
    [foredeck, deck, chair_frame, velvet_seat, brass_armrests],
    tolerance=0.02,
    bvh_cache=cache,
)
assert containment["passed"] is True and containment["violation_count"] == 0, f"Hull poke-through: {{containment}}"

# 2) Bow lantern brass base flange must sit dead-flush on the curved foredeck plinth
lan_aabb = PA.get_world_aabb(bow_lantern, update_scene=False)
lx, ly = 0.5 * (lan_aabb[0][0] + lan_aabb[1][0]), 0.5 * (lan_aabb[0][1] + lan_aabb[1][1])
ferro_entry = cache.get(brass_ferro)
lan_base_zs = [float(v.z) for v in ferro_entry["verts"] if math.hypot(float(v.x) - lx, float(v.y) - ly) <= 0.40]
assert lan_base_zs, "Missing bow lantern base flange vertices under BowLantern"
lan_min_z = min(lan_base_zs)

fd_entry = cache.get(foredeck)
loc_fd, _n_fd, _i_fd, _d_fd = fd_entry["bvh"].ray_cast(Vector((lx, ly, lan_min_z + 1.0)), Vector((0.0, 0.0, -1.0)), 3.0)
assert loc_fd is not None, "Foredeck BVH raycast missed beneath bow lantern"
lan_gap = abs(lan_min_z - float(loc_fd.z))
assert lan_gap <= 0.01, f"Bow lantern base not flush on foredeck (gap={{lan_gap:.5f}}, lan_min_z={{lan_min_z:.4f}}, fd_z={{loc_fd.z:.4f}})"

# 3) Sculpted smooth-shaded hero craft (zero 8-vert cubes) & total gondola tris <= 20,000
total_tris = 0
for suf, o in by_suffix.items():
    tel = PA.audit_hero_mesh_craft(o, min_smooth_verts=40)
    total_tris += tel["tris"]
    if suf in ("Hull", "Foredeck", "ChairFrame", "VelvetSeat", "BrassArmrests", "BowLantern"):
        assert tel["has_smooth_shading"] is True, f"{{suf}} missing smooth shading: {{tel}}"
        assert tel["boxy_primitive_warning"] is False, f"{{suf}} triggered boxy primitive warning: {{tel}}"

assert total_tris <= 20000, f"Gondola exceeds 20k tri budget: {{total_tris}}"
print(f"GONDOLA_CRAFT_OK tris={{total_tris}} lan_gap={{lan_gap:.5f}} checked_verts={{containment['checked_vertices']}}")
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
    assert proc.returncode == 0, f"Venetian gondola hull/craft test failed:\n{proc.stderr}\n{proc.stdout[-800:]}"
    assert "GONDOLA_CRAFT_OK" in proc.stdout


def test_dark_exoplanet_classify_interior_density_and_terrain_grounding(tmp_path):
    class _FakeMesh:
        def __init__(self, name: str, obj_type: str = "MESH", props: dict | None = None):
            self.name = name
            self.type = obj_type
            self._props = props or {}

        def get(self, key: str, default=None):
            return self._props.get(key, default)

    # 1) Dark exoplanet object classification
    objs = [
        _FakeMesh("Erebus_BasaltTerrain_0"),
        _FakeMesh("Erebus_BioDome_Floor", props={"v4_support_role": "floor"}),
        _FakeMesh("Erebus_BioDome_HoloTable"),
        _FakeMesh("Erebus_BioDome_RelicPedestal"),
        _FakeMesh("Erebus_RoverBay_Mezzanine"),
        _FakeMesh("Erebus_RoverBay_Workbench"),
        _FakeMesh("Erebus_Cantina_BarCounter"),
        _FakeMesh("Erebus_MagmaBridge_Deck"),
        _FakeMesh("Erebus_SkyTunnel_Floor"),
        _FakeMesh("Erebus_CrystalGrotto_Floor"),
        # Walls
        _FakeMesh("Erebus_BioDome_Exterior"),
        _FakeMesh("Erebus_RoverBay_Interior"),
        _FakeMesh("Erebus_Cantina_GlassWall"),
        # Exclusions (magma/lava + planetary sky backdrop)
        _FakeMesh("Erebus_MagmaRiftFloor"),
        _FakeMesh("Rift_LavaPool"),
        _FakeMesh("Erebus_SkyBackdrop"),
        _FakeMesh("Erebus_GasGiant"),
        _FakeMesh("Erebus_PlanetRing"),
        _FakeMesh("Erebus_Moon"),
        _FakeMesh("CustomPlanetOrb", props={"v4_sky_backdrop": True}),
    ]
    supports, walls = PA.classify_scene_objects(objs)
    sup_names = {o.name for o in supports}
    wall_names = {o.name for o in walls}

    assert {
        "Erebus_BasaltTerrain_0",
        "Erebus_BioDome_Floor",
        "Erebus_BioDome_HoloTable",
        "Erebus_BioDome_RelicPedestal",
        "Erebus_RoverBay_Mezzanine",
        "Erebus_RoverBay_Workbench",
        "Erebus_Cantina_BarCounter",
        "Erebus_MagmaBridge_Deck",
        "Erebus_SkyTunnel_Floor",
        "Erebus_CrystalGrotto_Floor",
    } == sup_names
    assert {"Erebus_BioDome_Exterior", "Erebus_RoverBay_Interior", "Erebus_Cantina_GlassWall"} == wall_names
    for excl in (
        "Erebus_MagmaRiftFloor",
        "Rift_LavaPool",
        "Erebus_SkyBackdrop",
        "Erebus_GasGiant",
        "Erebus_PlanetRing",
        "Erebus_Moon",
        "CustomPlanetOrb",
    ):
        assert excl not in sup_names and excl not in wall_names

    # 2) Pure-Python interior density check: catches empty bare room & passes richly furnished room
    rooms = [
        {"name": "BareRoom", "min": [0.0, 0.0, 0.0], "max": [12.0, 12.0, 10.0]},
        {"name": "FurnishedCantina", "min": [20.0, 0.0, 0.0], "max": [36.0, 14.0, 10.0]},
    ]
    props = [
        {"name": "LoneChair", "location": [4.0, 4.0, 1.0]},
        *[{"name": f"CantinaProp_{i}", "location": [22.0 + i * 1.5, 5.0, 1.0]} for i in range(7)],
    ]
    res_bad = PA.audit_interior_density(rooms, props, min_props_per_room=6)
    assert res_bad["passed"] is False and res_bad["error_count"] == 1
    assert res_bad["issues"][0]["defect"] == "empty_interior" and res_bad["issues"][0]["prop"] == "BareRoom"

    res_ok = PA.audit_interior_density([rooms[1]], props, min_props_per_room=6)
    assert res_ok["passed"] is True and res_ok["error_count"] == 0

    # 3) Headless Blender terrain grounding + full audit_scene_contacts integration
    blender = _find_blender()
    assert blender
    audit_out = tmp_path / "contact_audit_exo.json"
    script = tmp_path / "run_terrain_grounding_test.py"
    script.write_text(
        f"""
import json, sys, bpy, bmesh
from mathutils import Matrix

sys.path.insert(0, {V4_DIR!r})
import placement_audit as PA

bpy.ops.wm.read_factory_settings(use_empty=True)
col = bpy.context.scene.collection

# Build a sloped volcanic terrain mesh: z(x, y) = 0.25 * x (sloping downward toward -X)
bm_t = bmesh.new()
nx, ny = 20, 16
grid = []
for iy in range(ny + 1):
    y = -10.0 + 20.0 * (iy / ny)
    row = []
    for ix in range(nx + 1):
        x = -10.0 + 20.0 * (ix / nx)
        row.append(bm_t.verts.new((x, y, 0.25 * x)))
    grid.append(row)
for r0, r1 in zip(grid[:-1], grid[1:]):
    for c in range(nx):
        bm_t.faces.new((r0[c], r0[c + 1], r1[c + 1], r1[c]))
bmesh.ops.recalc_face_normals(bm_t, faces=bm_t.faces)
me_t = bpy.data.meshes.new("Erebus_BasaltTerrain")
bm_t.to_mesh(me_t)
bm_t.free()
terrain = bpy.data.objects.new("Erebus_BasaltTerrain", me_t)
col.objects.link(terrain)

def make_pier(name, x0, x1, y0, y1, z0, z1):
    bm = bmesh.new()
    m = Matrix.Translation((0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (z0 + z1))) @ Matrix.Diagonal((x1 - x0, y1 - y0, z1 - z0, 1.0))
    bmesh.ops.create_cube(bm, size=1.0, matrix=m)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new(name, me)
    col.objects.link(o)
    return o

# Floating pier: at x=0..4 terrain is z=0.0..1.0; base at z=0.80 leaves west corners floating 0.80 above terrain!
floating_pier = make_pier("FloatingBridgePier", 0.0, 4.0, -2.0, 2.0, 0.80, 5.0)
# Anchored pier: base embedded at z=-1.50 well below sloped terrain z=0.0..1.0 -> 0 floating corners!
anchored_pier = make_pier("AnchoredBridgePier", 0.0, 4.0, 3.0, 7.0, -1.50, 5.0)

tg_bad = PA.audit_terrain_grounding([floating_pier], [terrain], max_corner_gap=0.08)
assert tg_bad["passed"] is False and tg_bad["error_count"] == 1
assert tg_bad["issues"][0]["defect"] == "floating_foundation"
assert tg_bad["issues"][0]["delta_studs"] > 0.70

tg_ok = PA.audit_terrain_grounding([anchored_pier], [terrain], max_corner_gap=0.08)
assert tg_ok["passed"] is True and tg_ok["error_count"] == 0

# Verify audit_scene_contacts wires both rooms_meta and foundation_objs into contact_audit.json
rep = PA.audit_scene_contacts(
    [],
    [terrain],
    [],
    output_json={str(audit_out)!r},
    rooms_meta=[{{"name": "EmptyBioDome", "min": [-5, -5, 0], "max": [5, 5, 10], "min_props": 6}}],
    foundation_objs=[floating_pier],
    terrain_objs=[terrain],
)
assert rep["passed"] is False and rep["error_count"] == 2
defects = {{i["defect"] for i in rep["issues"]}}
assert defects == {{"empty_interior", "floating_foundation"}}
assert "interior_density" in rep and "terrain_grounding" in rep
print("EXO_TERRAIN_GROUNDING_OK")
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [blender, "-b", "--factory-startup", "--python-exit-code", "2", "-P", str(script)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, f"Terrain grounding test failed:\n{proc.stderr}\n{proc.stdout[-800:]}"
    assert "EXO_TERRAIN_GROUNDING_OK" in proc.stdout
    assert audit_out.is_file()


def test_terrain_sculpt_pads_paths_and_rift():
    cfg = TS.default_erebus9_config()
    # Every leveled building pad must be dead-flat at its center and interior corners
    for pad in cfg["pads"]:
        cx, cy, rx, ry, pz = pad["cx"], pad["cy"], pad["rx"], pad["ry"], pad["z"]
        for sx, sy in ((cx, cy), (cx - rx * 0.85, cy - ry * 0.85), (cx + rx * 0.85, cy + ry * 0.85)):
            h = TS.sample_height(sx, sy, cfg)
            assert abs(h - pz) < 1e-3, f"Pad {pad['name']} not flat at ({sx:.1f},{sy:.1f}): got {h:.4f}, expected {pz}"

    # Geothermal magma rift drops deeply below caldera floor while outer cliffs rise steeply
    rift_pt = cfg["rift"]["bridge_crossing"]["center"]
    rift_h = TS.sample_height(rift_pt[0], rift_pt[1], cfg)
    assert rift_h < -5.0, f"Expected deep magma rift trench (< -5.0), got {rift_h:.3f}"
    rinfo = TS.sample_rift_info(rift_pt[0], rift_pt[1], cfg)
    assert rinfo["in_magma"] is True and rinfo["magma_z"] > rift_h

    # Outer caldera cliffs rise well above the playable basin
    assert TS.sample_height(0.0, -95.0, cfg) > 8.0


def test_dark_exoplanet_materials_graphics_and_critic_blocking(tmp_path):
    exo_roles = (
        "obsidian_basalt_terrain",
        "magma_fissure_glow",
        "titanium_hull_dark",
        "titanium_trim_light",
        "grated_steel_catwalk",
        "cantina_warm_oak",
        "biolum_crystal_cyan",
        "biolum_crystal_amethyst",
        "holo_cyan_display",
        "beacon_amber_strip",
        "reactor_core_cyan",
        "tungsten_interior_strip",
    )
    for role in exo_roles:
        cfg, maps = env_materials.resolve_v4_maps(role)
        assert cfg["tile_studs"] > 0
        assert isinstance(maps, dict)

    gfx = env_materials.generate_graphic_textures(str(tmp_path / "gfx_exo"), force=True, biome="dark_exoplanet")
    for key in ("sign_erebus_outpost", "holo_planet_map", "panel_telemetry", "decal_airlock_warning"):
        assert key in gfx and os.path.isfile(gfx[key]) and os.path.getsize(gfx[key]) > 500

    # Verify visual_critic blocks empty_interior & floating_foundation as CRITICAL Fix Tickets
    audit_path = tmp_path / "exo_contact_audit.json"
    audit_payload = PA.build_audit_report(
        [
            {
                "prop": "BareRoom",
                "other": None,
                "defect": "empty_interior",
                "severity": "error",
                "delta_studs": -6.0,
                "message": "Empty room",
            },
            {
                "prop": "FloatingPier",
                "other": "BasaltTerrain",
                "defect": "floating_foundation",
                "severity": "error",
                "delta_studs": 0.45,
                "message": "Floating pier",
            },
        ],
        checked_props=4,
    )
    audit_path.write_text(json.dumps(audit_payload), encoding="utf-8")
    ev = visual_critic.evaluate_contact_audit(audit_path)
    assert ev["passed"] is False and ev["error_count"] == 2
    joined = "\n".join(ev["fix_tickets"])
    assert "empty_interior" in joined and "floating_foundation" in joined


def test_exoplanet_biodome_and_catwalk_bridge_craft(tmp_path):
    blender = _find_blender()
    assert blender, "Blender executable required for exoplanet craft test"

    script = tmp_path / "run_exo_arch_craft.py"
    script.write_text(
        f"""
import sys, bpy, bmesh
from mathutils import Matrix

sys.path.insert(0, {V4_DIR!r})
import arch_molded
import placement_audit as PA

bpy.ops.wm.read_factory_settings(use_empty=True)
col = bpy.context.scene.collection

mat_names = (
    "titanium_hull_dark", "titanium_trim_light", "grated_steel_catwalk",
    "obsidian_basalt_terrain", "cantina_warm_oak", "glass", "bulb",
    "holo_cyan_display", "beacon_amber_strip", "reactor_core_cyan",
    "tungsten_interior_strip", "biolum_crystal_cyan", "tree_pit_soil",
    "iron", "brass", "floor", "interior", "exterior", "wood_dark",
)
mats = {{k: bpy.data.materials.new(f"mat_{{k}}") for k in mat_names}}

dome = arch_molded.build_exoplanet_biodome("TestBioDome", (1.0, 19.0, 1.6), 15.0, 1.6, mats, col)
bridge = arch_molded.build_exoplanet_catwalk_bridge("TestCatwalk", (18.0, -16.0), (37.0, -16.0), 7.5, 0.8, -6.5, mats, col)
bpy.context.view_layer.update()

assert dome["rooms"] and dome["shelves"] and dome["foundation_objs"]
assert bridge["foundation_objs"]

# Every mesh stays under 20k Roblox cap, and curved hero structural elements pass smooth craft check
all_meshes = [o for o in (dome["objects"] + bridge["objects"]) if o.type == "MESH"]
checked_smooth = 0
for o in all_meshes:
    tel = PA.audit_hero_mesh_craft(o, min_smooth_verts=40)
    assert tel["tris"] <= 20000, f"{{o.name}} exceeds 20k tris: {{tel['tris']}}"
    nm = o.name.lower()
    if any(tok in nm for tok in ("ribs", "rails")):
        assert tel["has_smooth_shading"] is True, f"{{o.name}} missing smooth shading: {{tel}}"
        assert tel["boxy_primitive_warning"] is False, f"{{o.name}} flagged as boxy primitive: {{tel}}"
        checked_smooth += 1
    elif "holotable" in nm:
        assert tel["boxy_primitive_warning"] is False, f"{{o.name}} flagged as boxy primitive: {{tel}}"
assert checked_smooth >= 2, f"Expected >= 2 smooth hero meshes checked, got {{checked_smooth}}"

# BVH snap a test relic onto BioDome's RelicPedestal -> 0.000 gap
bm = bmesh.new()
bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0.0, 0.0, 1.0)) @ Matrix.Diagonal((1.4, 1.4, 2.0, 1.0)))
me = bpy.data.meshes.new("TestRelic")
bm.to_mesh(me)
bm.free()
relic = bpy.data.objects.new("TestRelic", me)
px, py, pz = dome["pedestal_pos_world"]
relic.location = (px, py, pz + 0.5)
col.objects.link(relic)

supports, _walls = PA.classify_scene_objects(all_meshes)
snap_res = PA.snap_prop_to_support(relic, supports)
assert snap_res["snapped"] is True
assert abs(PA.get_world_aabb(relic)[0][2] - dome["pedestal_top_z"]) < 1e-3, f"Relic snap mismatch: {{snap_res}}"
print(f"EXO_ARCH_CRAFT_OK meshes={{len(all_meshes)}} smooth_checked={{checked_smooth}}")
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
    assert proc.returncode == 0, f"Exoplanet arch craft test failed:\n{proc.stderr}\n{proc.stdout[-800:]}"
    assert "EXO_ARCH_CRAFT_OK" in proc.stdout


def test_cad_hero_props_craft_and_budget(tmp_path):
    # Verify Tier-2 CAD resolution in asset_forge
    for kind in ("exo_rover_6x6", "crystalline_containment_core", "sci_fi_console", "cryo_rack"):
        res = asset_forge.resolve_asset({"id": kind, "source": "cad"})
        assert res["tier"] == "tier2_blender_cad" and res["builder"] == kind

    # Verify placement_audit classifies CAD hero props cleanly
    class _FakeMesh:
        def __init__(self, name: str):
            self.name = name
            self.type = "MESH"

        def get(self, _k: str, default=None):
            return default

    cad_supports, _ = PA.classify_scene_objects(
        [_FakeMesh("Rover_Chassis"), _FakeMesh("Containment_Base"), _FakeMesh("Console_Body"), _FakeMesh("CryoRack_Frame")]
    )
    assert {o.name for o in cad_supports} == {"Rover_Chassis", "Containment_Base", "Console_Body", "CryoRack_Frame"}

    # Headless Blender 5.2.2 check on build_cad_exo_rover & build_cad_crystalline_containment
    blender = _find_blender()
    assert blender, "Blender executable required for CAD hero props craft test"

    script = tmp_path / "run_cad_hero_props.py"
    script.write_text(
        f"""
import sys, bpy

sys.path.insert(0, {V4_DIR!r})
import hero_props
import placement_audit as PA

bpy.ops.wm.read_factory_settings(use_empty=True)
col = bpy.context.scene.collection

rover_loc = (4.0, -2.5, 0.80)
rover_objs = hero_props.build_cad_exo_rover("Rover_Hero", rover_loc, 18.0, {{}}, col, scale=1.0)
core_loc = (-3.0, 5.0, 2.40)
core_objs = hero_props.build_cad_crystalline_containment("Containment_Hero", core_loc, -25.0, {{}}, col, scale=1.0)
bpy.context.view_layer.update()

for label, objs, expected_z in (("exo_rover_6x6", rover_objs, rover_loc[2]), ("crystalline_containment_core", core_objs, core_loc[2])):
    meshes = [o for o in objs if o.type == "MESH"]
    assert meshes, f"{{label}} produced no meshes"
    total_tris = 0
    min_z = min(PA.get_world_aabb(o, update_scene=False)[0][2] for o in meshes)
    assert abs(min_z - expected_z) <= 0.01, f"{{label}} bottom not flush: min_z={{min_z:.5f}} vs expected={{expected_z:.5f}}"
    for o in meshes:
        tel = PA.audit_hero_mesh_craft(o, min_smooth_verts=40)
        total_tris += tel["tris"]
        assert tel["has_smooth_shading"] is True, f"{{label}}/{{o.name}} missing smooth shading: {{tel}}"
        assert tel["boxy_primitive_warning"] is False, f"{{label}}/{{o.name}} boxy warning: {{tel}}"
    assert total_tris <= 18500, f"{{label}} exceeded 18,500 tris: {{total_tris}}"
    print(f"CAD_HERO_OK {{label}} meshes={{len(meshes)}} tris={{total_tris}} min_z={{min_z:.5f}}")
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
    assert proc.returncode == 0, f"CAD hero props test failed:\n{proc.stderr}\n{proc.stdout[-800:]}"
    assert "CAD_HERO_OK exo_rover_6x6" in proc.stdout
    assert "CAD_HERO_OK crystalline_containment_core" in proc.stdout


def test_camera_framing_validator(tmp_path):
    # Pure-Python NDC projection sanity check
    ndc = PA.project_point_to_camera_ndc((0.0, 10.0, 2.0), (0.0, 0.0, 2.0), (0.0, 10.0, 2.0), fov_deg=50.0)
    assert ndc is not None and abs(ndc[0] - 0.5) < 1e-5 and abs(ndc[1] - 0.5) < 1e-5 and abs(ndc[2] - 10.0) < 1e-5

    # Gothic/Conservatory + v4.5 micro-detail classification check
    class _FakeMesh:
        def __init__(self, name: str, props: dict | None = None):
            self.name = name
            self.type = "MESH"
            self._props = props or {}

        def get(self, key: str, default=None):
            return self._props.get(key, default)

    v45_objs = [
        _FakeMesh("Solstice_Conservatory_Floor"),
        _FakeMesh("Cloister_Arcade_Floor"),
        _FakeMesh("Stone_Aqueduct_Walkway"),
        _FakeMesh("Solstice_OrreryPodium"),
        _FakeMesh("Grand_Library_Mezzanine"),
        _FakeMesh("PoolRim_Stone"),
        _FakeMesh("Solstice_Conservatory_Exterior"),
        _FakeMesh("GodRay_LightShaft_1", {"v4_light_shaft": True}),
        _FakeMesh("Moss_Decal_01", {"v4_decal": True}),
        _FakeMesh("Aqueduct_Waterfall", {"v4_water": True}),
        _FakeMesh("ReflectingPool_Water"),
    ]
    sups, walls = PA.classify_scene_objects(v45_objs)
    sup_names = {o.name for o in sups}
    assert {
        "Solstice_Conservatory_Floor",
        "Cloister_Arcade_Floor",
        "Stone_Aqueduct_Walkway",
        "Solstice_OrreryPodium",
        "Grand_Library_Mezzanine",
        "PoolRim_Stone",
    } == sup_names
    assert {o.name for o in walls} == {"Solstice_Conservatory_Exterior"}
    for excl in ("GodRay_LightShaft_1", "Moss_Decal_01", "Aqueduct_Waterfall", "ReflectingPool_Water"):
        assert excl not in sup_names

    # Headless Blender test proving audit_camera_framing catches obstruction/clipping/cropping & passes when clear
    blender = _find_blender()
    assert blender
    audit_json = tmp_path / "cam_contact_audit.json"
    script = tmp_path / "run_camera_framing_test.py"
    script.write_text(
        f"""
import sys, bpy, bmesh
from mathutils import Matrix

sys.path.insert(0, {V4_DIR!r})
import placement_audit as PA

bpy.ops.wm.read_factory_settings(use_empty=True)
col = bpy.context.scene.collection

def make_box(name, x0, x1, y0, y1, z0, z1, props=None):
    bm = bmesh.new()
    m = Matrix.Translation((0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (z0 + z1))) @ Matrix.Diagonal((x1 - x0, y1 - y0, z1 - z0, 1.0))
    bmesh.ops.create_cube(bm, size=1.0, matrix=m)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new(name, me)
    for k, v in (props or {{}}).items():
        o[k] = v
    col.objects.link(o)
    return o

hero = make_box("Solstice_Orrery_Hero", -1.5, 1.5, 10.0, 13.0, 1.0, 6.0)
blocker = make_box("BlockingWall", -4.0, 4.0, 5.0, 5.8, 0.0, 9.0)
glass_pane = make_box("Conservatory_Glass", -4.0, 4.0, 6.5, 6.6, 0.0, 9.0)
light_shaft = make_box("Rose_LightShaft", -4.0, 4.0, 7.0, 8.5, 0.0, 9.0, {{"v4_light_shaft": True}})
pillar = make_box("StonePillar", -10.5, -9.5, -0.5, 0.5, 0.0, 8.0)

cams_bad = [
    {{"name": "Cam_Blocked", "at": [0.0, 0.0, 3.5], "target": [0.0, 11.5, 3.5], "fov": 50.0, "must_see": ["Solstice_Orrery"]}},
    {{"name": "Cam_InsidePillar", "at": [-10.0, 0.0, 3.5], "target": [0.0, 11.5, 3.5], "fov": 50.0, "must_see": []}},
    {{"name": "Cam_CroppedAway", "at": [0.0, 0.0, 3.5], "target": [0.0, -10.0, 3.5], "fov": 50.0, "must_see": ["Solstice_Orrery"]}},
]
scene_objs = [hero, blocker, glass_pane, light_shaft, pillar]

res_bad = PA.audit_camera_framing(cams_bad, scene_objs, near_clearance=0.45)
assert res_bad["passed"] is False and res_bad["error_count"] >= 3, f"Expected >=3 framing errors: {{res_bad}}"
by_cam_def = {{(i["prop"], i["defect"]) for i in res_bad["issues"]}}
assert ("Cam_Blocked", "camera_obstructed") in by_cam_def, f"Missed camera_obstructed: {{res_bad}}"
assert ("Cam_InsidePillar", "camera_inside_geometry") in by_cam_def, f"Missed camera_inside_geometry: {{res_bad}}"
assert ("Cam_CroppedAway", "hero_cropped") in by_cam_def, f"Missed hero_cropped: {{res_bad}}"

# Move blocking wall completely out of sightline (glass_pane & light_shaft remain in front and must NOT block!)
blocker.location.x += 20.0
bpy.context.view_layer.update()

cams_ok = [
    {{"name": "Cam_Clear", "at": [0.0, 0.0, 3.5], "target": [0.0, 11.5, 3.5], "fov": 50.0, "must_see": ["Solstice_Orrery"]}},
]
res_ok = PA.audit_camera_framing(cams_ok, scene_objs, near_clearance=0.45)
assert res_ok["passed"] is True and res_ok["error_count"] == 0, f"Expected clear pass: {{res_ok}}"

# Verify audit_scene_contacts wires cameras_spec into contact_audit.json
rep = PA.audit_scene_contacts([], [], [], output_json={str(audit_json)!r}, cameras_spec=cams_ok, scene_objs=scene_objs)
assert rep["passed"] is True and "camera_framing" in rep and rep["camera_framing"]["checked_cameras"] == 1
print("CAMERA_FRAMING_OK")
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [blender, "-b", "--factory-startup", "--python-exit-code", "2", "-P", str(script)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, f"Camera framing test failed:\n{proc.stderr}\n{proc.stdout[-800:]}"
    assert "CAMERA_FRAMING_OK" in proc.stdout
    assert audit_json.is_file()


def test_micro_detail_catenary_and_decals(tmp_path):
    # Pure-Python catenary math: endpoints exact, midpoint sags cleanly below chord
    pts = MDE.compute_catenary_points((0.0, 0.0, 10.0), (10.0, 0.0, 10.0), sag=2.0, steps=12)
    assert len(pts) == 13
    assert pts[0] == (0.0, 0.0, 10.0) and pts[-1] == (10.0, 0.0, 10.0)
    assert abs(pts[6][2] - 8.0) < 1e-4

    # Headless Blender test: decal projection offset (0.005..0.015), v4_decal=True, visible_shadow=False, conduit routing
    blender = _find_blender()
    assert blender
    script = tmp_path / "run_micro_detail_test.py"
    script.write_text(
        f"""
import sys, bpy, bmesh
from mathutils import Matrix

sys.path.insert(0, {V4_DIR!r})
import micro_detail_engine as MDE
import placement_audit as PA

bpy.ops.wm.read_factory_settings(use_empty=True)
col = bpy.context.scene.collection

bm = bmesh.new()
bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0.0, 5.5, 4.0)) @ Matrix.Diagonal((12.0, 1.0, 8.0, 1.0)))
me = bpy.data.meshes.new("Gothic_Wall_Exterior")
bm.to_mesh(me)
bm.free()
wall = bpy.data.objects.new("Gothic_Wall_Exterior", me)
col.objects.link(wall)
bpy.context.view_layer.update()

# Wall front face is at Y = 5.0 facing -Y (normal = [0, -1, 0])
decals = MDE.project_surface_decals(
    [
        {{
            "name": "Moss_Decal_1",
            "kind": "moss_patch",
            "origin": [0.0, 4.6, 3.0],
            "normal": [0.0, -1.0, 0.0],
            "width": 2.0,
            "height": 1.6,
            "yaw": 0.0,
            "opacity": 0.8,
        }}
    ],
    [wall],
    {{}},
    col,
)
assert len(decals) == 1, f"Expected 1 projected decal, got {{len(decals)}}"
d = decals[0]
assert d.get("v4_decal") is True
assert getattr(d, "visible_shadow", False) is False
daabb = PA.get_world_aabb(d)
# Wall front face is at Y=5.0 facing -Y, so flush offset 0.005..0.015 puts decal at Y ~ 4.992
offset = 5.0 - 0.5 * (daabb[0][1] + daabb[1][1])
assert 0.004 <= offset <= 0.016, f"Decal offset out of [0.005..0.015] range: {{offset:.5f}}"

routes = MDE.route_cables_and_conduits(
    [
        {{
            "name": "Cloister_Conduit_1",
            "kind": "wall_conduit",
            "waypoints": [[-4.0, 4.95, 2.0], [0.0, 4.95, 2.0], [0.0, 4.95, 5.0]],
            "normal": [0.0, -1.0, 0.0],
        }},
        {{
            "name": "Cloister_Wire_1",
            "kind": "catenary_cable",
            "p0": [-4.0, 4.95, 6.0],
            "p1": [4.0, 4.95, 6.0],
            "sag": 0.8,
            "wires": 2,
        }},
    ],
    [wall],
    {{}},
    col,
)
assert len(routes) >= 2, f"Expected routed conduit + cable objects, got {{len(routes)}}"
print(f"MICRO_DETAIL_OK offset={{offset:.5f}} routes={{len(routes)}}")
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [blender, "-b", "--factory-startup", "--python-exit-code", "2", "-P", str(script)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, f"Micro-detail test failed:\n{proc.stderr}\n{proc.stdout[-800:]}"
    assert "MICRO_DETAIL_OK" in proc.stdout


def test_vignette_dresser_expansion_and_no_ai3d():
    expected_recipes = {
        "scholar_desk",
        "botanical_potting_station",
        "cozy_reading_nook",
        "cafe_table_lived_in",
        "workshop_bench",
        "courtyard_edge",
    }
    assert expected_recipes.issubset(set(VD.VIGNETTE_RECIPES.keys()))

    for rname in sorted(expected_recipes):
        expanded = VD.expand_vignettes(
            [{"name": f"Vig_{rname}", "recipe": rname, "anchor": [10.0, 20.0, 1.5], "yaw": 15.0, "radius": 2.4, "seed": 42}]
        )
        assert len(expanded) >= 3, f"Recipe '{rname}' expanded to too few props: {len(expanded)}"
        coords = []
        for p in expanded:
            src = str(p.get("source") or "polyhaven").lower()
            assert src not in asset_forge.DISALLOWED_GENERATIVE_3D_SOURCES
            assert p.get("snap_to") == "support"
            loc = p["location"]
            coords.append((float(loc[0]), float(loc[1])))
        # Distinct non-overlapping XY positions
        for i in range(len(coords)):
            for j in range(i + 1, len(coords)):
                dist = ((coords[i][0] - coords[j][0]) ** 2 + (coords[i][1] - coords[j][1]) ** 2) ** 0.5
                assert dist > 0.15, f"Overlapping vignette items in '{rname}': {coords[i]} vs {coords[j]}"


def test_world_director_blueprint_compiler():
    import pytest

    bp = {
        "name": "test_solstice_bp",
        "biome": "gothic_conservatory",
        "ground_mode": "gothic_cliff_cloister",
        "lighting_mood": "solstice_golden",
        "hdri": "qwantani_late_afternoon_puresky",
        "terrain_config": TS.default_erebus9_config(),
        "vignettes": [
            {"name": "Desk_1", "recipe": "scholar_desk", "anchor": [1.0, 19.0, 0.0], "ground_auto": True, "radius": 2.2, "seed": 7}
        ],
        "props": [
            {"name": "Lamp_1", "asset": "desk_lamp_arm_01", "location": [1.0, 19.0, 0.0], "ground_auto": True}
        ],
        "cameras": [
            {"name": "01_hero", "at": [0.0, -10.0, 5.0], "target": [1.0, 19.0, 3.0], "fov": 48.0, "must_see": ["Lamp_1"]}
        ],
    }
    compiled = WD.compile_world_blueprint(bp)
    assert compiled["name"] == "test_solstice_bp"
    assert compiled["atmosphere"]["hdri"] == "qwantani_late_afternoon_puresky"
    assert compiled["vignettes_expanded"] is True and compiled["vignettes"] == []
    assert len(compiled["props"]) >= 4
    # ground_auto resolved Lamp_1 Z to biodome pad height (1.6)
    lamp = next(p for p in compiled["props"] if p["name"] == "Lamp_1")
    assert abs(float(lamp["location"][2]) - 1.6) < 1e-2
    assert compiled["views"][0]["must_see"] == ["Lamp_1"]

    # Rejects banned generative AI-3D sources
    bad_bp = dict(bp)
    bad_bp["props"] = [{"name": "BadAI", "source": "trellis2", "asset": "fake_ai", "location": [0, 0, 0]}]
    with pytest.raises(ValueError):
        WD.compile_world_blueprint(bad_bp)


def test_v45_edge_wear_multilayer_and_orrery_cad(tmp_path):
    # Pure-Python: Solstice terraced terrain & decal/gothic graphics generation
    scfg = TS.default_solstice_config()
    for ter in scfg["terraces"]:
        assert abs(TS.sample_height(ter["cx"], ter["cy"], scfg) - ter["z"]) < 1e-3
    decal_paths = env_materials.generate_decal_textures(str(tmp_path / "decals"), force=True)
    for k in ("grime_streak", "moss_patch", "hazard_stripe", "rust_stain", "poster_sheet"):
        assert k in decal_paths and os.path.isfile(decal_paths[k]) and os.path.getsize(decal_paths[k]) > 500
    gfx = env_materials.generate_graphic_textures(str(tmp_path / "gfx_goth"), force=True, biome="gothic_conservatory")
    for k in ("stained_glass_rose", "sign_solstice_conservatory"):
        assert k in gfx and os.path.isfile(gfx[k]) and os.path.getsize(gfx[k]) > 500

    # Pure-Python: visual_critic blocks camera_framing errors as CRITICAL [camera_framing] Fix Tickets
    cam_audit_p = tmp_path / "cam_blocking_audit.json"
    cam_audit_p.write_text(
        json.dumps(
            PA.build_audit_report(
                [
                    {
                        "prop": "01_hero",
                        "other": "BlockingWall",
                        "defect": "camera_obstructed",
                        "severity": "error",
                        "delta_studs": 4.2,
                        "message": "Sightline blocked",
                    }
                ],
                checked_props=1,
            )
        ),
        encoding="utf-8",
    )
    ev = visual_critic.evaluate_contact_audit(cam_audit_p)
    assert ev["passed"] is False and any("camera_framing" in t and "camera_obstructed" in t for t in ev["fix_tickets"])

    # Headless Blender 5.2.2: edge-wear/crevice-dirt + 4-layer terrain shaders + CAD Armillary Orrery
    blender = _find_blender()
    assert blender
    script = tmp_path / "run_v45_shaders_and_orrery.py"
    script.write_text(
        f"""
import sys, bpy

sys.path.insert(0, {V4_DIR!r})
import env_materials
import hero_props
import placement_audit as PA
import terrain_sculpt as TS

bpy.ops.wm.read_factory_settings(use_empty=True)
col = bpy.context.scene.collection

# 1) Edge-wear / crevice-dirt shader + 4-layer height-blended terrain shader compile cleanly
m_stone = env_materials.build_v4_material("v4_test_gothic_stone", "gothic_limestone_mossy", style_mode="cinema_blender", edge_wear=0.22, crevice_dirt=0.30)
assert m_stone is not None and m_stone.use_nodes
node_types = {{n.type for n in m_stone.node_tree.nodes}}
assert "AMBIENT_OCCLUSION" in node_types and "NEW_GEOMETRY" in node_types, f"Missing edge-wear/crevice nodes: {{node_types}}"

m_terr = env_materials.build_multilayer_terrain_material("v4_test_valley_terrain", style_mode="cinema_blender")
assert m_terr is not None and m_terr.use_nodes
assert any(n.type == "ATTRIBUTE" for n in m_terr.node_tree.nodes), "4-layer terrain missing splat ATTRIBUTE nodes"

# 2) Build CAD Celestial Armillary Orrery and verify <= 16,500 tris, min_z == 0.0, smooth craft
orrery_objs = hero_props.build_cad_celestial_armillary_orrery("Solstice_Orrery", (0.0, 0.0, 0.0), 15.0, {{}}, col, scale=1.0)
bpy.context.view_layer.update()
meshes = [o for o in orrery_objs if o.type == "MESH"]
assert meshes, "Orrery produced no meshes"
min_z = min(PA.get_world_aabb(o, update_scene=False)[0][2] for o in meshes)
assert abs(min_z - 0.0) <= 0.005, f"Orrery min_z not flush: {{min_z:.5f}}"
total_tris = 0
for o in meshes:
    tel = PA.audit_hero_mesh_craft(o, min_smooth_verts=40)
    total_tris += tel["tris"]
    assert tel["has_smooth_shading"] is True, f"{{o.name}} missing smooth shading: {{tel}}"
    assert tel["boxy_primitive_warning"] is False, f"{{o.name}} triggered boxy warning: {{tel}}"
assert total_tris <= 16500, f"Orrery exceeded 16,500 tris: {{total_tris}}"
print(f"V45_SHADERS_ORRERY_OK tris={{total_tris}} min_z={{min_z:.5f}}")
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
    assert proc.returncode == 0, f"v4.5 shader/orrery test failed:\n{proc.stderr}\n{proc.stdout[-800:]}"
    assert "V45_SHADERS_ORRERY_OK" in proc.stdout












