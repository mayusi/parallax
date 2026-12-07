"""Tests for Photoreal Architectural PBR, Punched-Aperture Building Shell Compiler,
Prop3D Interior Dresser binding, and Enterable POI Builder."""

from __future__ import annotations

import base64
import json
import os
import struct
import sys

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
WORLD_DIR = os.path.join(ROOT, "kit", "world")
if WORLD_DIR not in sys.path:
    sys.path.insert(0, WORLD_DIR)

import arch_pbr  # noqa: E402
import building_shell  # noqa: E402
import interior_dresser  # noqa: E402
import poi_builder  # noqa: E402


def test_arch_pbr_roles_and_local_scans():
    roles = arch_pbr.list_roles()
    assert len(roles) >= 15
    for req in ("brick_red", "concrete_weathered", "plaster_warm", "wood_floor", "stone_granite", "metal_dark"):
        assert req in roles
        spec = arch_pbr.resolve_role_spec(req)
        assert spec["tile_studs"] > 0
        # On a machine with cached AmbientCG scans, maps should resolve cleanly
        assert "maps" in spec and isinstance(spec["maps"], dict)
    if os.path.isdir(arch_pbr.CACHE_MATS_DIR):
        brick = arch_pbr.resolve_role_spec("brick_red")
        assert brick["maps"].get("color"), "brick_red should bind a real cached AmbientCG albedo map"
        assert os.path.isfile(brick["maps"]["color"])


def test_building_shell_compile_and_punched_aperture_raycast(tmp_path):
    spec = {
        "name": "test_corner_cafe",
        "width": 26.0,
        "depth": 20.0,
        "floors": 2,
        "floor_height": 13.0,
        "wall_thickness": 1.4,
        "plinth_height": 0.6,
        "roof_kind": "parapet",
        "materials": {
            "exterior": "brick_red",
            "plinth": "stone_granite",
            "trim": "concrete_weathered",
            "metal": "metal_dark",
            "interior": "plaster_warm",
            "floor": "wood_floor",
            "roof": "slate_roof",
            "awning": "fabric_awning",
        },
        "openings": [
            {"facade": "front", "floor": 0, "kind": "door", "offset": -5.5, "width": 6.0, "height": 9.6, "sill": 0.0},
            {"facade": "front", "floor": 0, "kind": "storefront", "offset": 4.5, "width": 9.5, "height": 8.0, "sill": 1.6},
            {"facade": "front", "floor": 1, "kind": "window", "offset": -6.0, "width": 4.2, "height": 5.8, "sill": 2.8},
            {"facade": "front", "floor": 1, "kind": "window", "offset": 6.0, "width": 4.2, "height": 5.8, "sill": 2.8},
        ],
    }

    res = building_shell.build_shell(spec, out_dir=str(tmp_path))
    assert res["status"] == "pass", f"building_shell failed: {res}"
    assert res["tris"] > 400

    # Verify meshes.json registration with tiling_pbr + glass metadata
    reg_path = tmp_path / "meshes.json"
    assert reg_path.is_file()
    reg = json.loads(reg_path.read_text(encoding="utf-8"))
    assert "test_corner_cafe__exterior" in reg
    assert "test_corner_cafe__interior" in reg
    assert "test_corner_cafe__floor" in reg
    assert "test_corner_cafe__glass" in reg
    tp = reg["test_corner_cafe__exterior"]["tiling_pbr"]
    assert tp == "brick_red" or (isinstance(tp, dict) and tp.get("role") == "brick_red")
    assert reg["test_corner_cafe__glass"]["glass"] is True

    # Verify layout.json captures doors, floors, and stairwell
    layout_path = tmp_path / "test_corner_cafe.layout.json"
    assert layout_path.is_file()
    layout = json.loads(layout_path.read_text(encoding="utf-8"))
    assert len(layout["doors"]) == 1
    assert layout["doors"][0]["width"] == pytest.approx(6.0)
    assert layout["stairwell"] is not None

    # Verify REAL punched doorway aperture: NO exterior wall triangle blocks the door center!
    ext_mesh = json.loads((tmp_path / "test_corner_cafe__exterior.mesh.json").read_text(encoding="utf-8"))
    raw_pos = base64.b64decode(ext_mesh["position"])
    floats = struct.unpack(f"<{len(raw_pos) // 4}f", raw_pos)
    tri_count = len(floats) // 9
    assert tri_count > 100
    # Door center in local mesh coords: X = -5.5, Y = plinth(0.6) + 4.8 = 5.4, front wall around Z = -10.0
    hits = 0
    for ti in range(tri_count):
        base = ti * 9
        xs = (floats[base], floats[base + 3], floats[base + 6])
        ys = (floats[base + 1], floats[base + 4], floats[base + 7])
        zs = (floats[base + 2], floats[base + 5], floats[base + 8])
        if min(zs) > -5.0:
            continue
        if min(xs) < -5.5 < max(xs) and min(ys) < 5.4 < max(ys):
            hits += 1
    assert hits == 0, f"Exterior wall blocked the punched doorway aperture ({hits} intersecting triangles)!"


def test_poi_builder_compiles_building_and_area_interactables(tmp_path):
    layout = {
        "name": "urban_cafe",
        "width": 28.0,
        "depth": 22.0,
        "floors": 2,
        "floor_height": 13.0,
        "plinth_height": 0.6,
        "doors": [{"facade": "front", "floor": 0, "offset": -6.0, "width": 6.0, "height": 9.8}],
    }
    layout_path = tmp_path / "urban_cafe.layout.json"
    layout_path.write_text(json.dumps(layout), encoding="utf-8")

    poi_spec = {
        "id": "corner_cafe_poi",
        "layout": str(layout_path),
        "origin": [10.0, 0.0, -20.0],
        "yaw": 0.0,
        "interactions": [
            {"id": "main_entry", "type": "door", "door_index": 0, "style": "hinged", "prompt": "Enter Cafe"},
            {"id": "cafe_lights", "type": "switch", "target": "CafeLights", "pos": [7.5, 4.8, -9.8]},
            {"id": "espresso_order", "type": "terminal", "pos": [14.0, 3.6, -24.0], "prompt": "Order Espresso"},
            {"id": "cafe_interior_zone", "type": "area_trigger", "mood": "warm_cafe", "acoustics": "indoor_wood"},
        ],
    }

    res = poi_builder.compile_poi(poi_spec)
    assert res["status"] == "pass"
    assert res["count"] == 4
    by_type = {s["part"]["attributes"]["KitPoiType"]: s["part"] for s in res["steps"]}
    assert by_type["door"]["tags"] == ["KitPoiDoor"]
    assert by_type["door"]["attributes"]["KitPoiDoorStyle"] == "hinged"
    assert by_type["switch"]["tags"] == ["KitPoiSwitch"]
    assert by_type["switch"]["attributes"]["KitPoiTarget"] == "CafeLights"
    assert by_type["terminal"]["tags"] == ["KitPoiTerminal"]
    assert by_type["area_trigger"]["tags"] == ["KitPoiArea"]
    assert by_type["area_trigger"]["collide"] is False
    assert by_type["area_trigger"]["transparency"] == 1.0


def test_interior_dresser_binds_prop3d_meshes(tmp_path):
    reg = {
        "oak_cabinet_multigroup__wood": {"file": "oak_cabinet_multigroup__wood.mesh.json"},
        "oak_cabinet_multigroup__glass": {"file": "oak_cabinet_multigroup__glass.mesh.json"},
        "tactical_command_console": {"file": "tactical_command_console.mesh.json"},
    }
    (tmp_path / "meshes.json").write_text(json.dumps(reg), encoding="utf-8")

    out = interior_dresser.dress_room(
        {"role": "study", "center": [0, 0, 0], "size": [24, 12, 20], "doors": [{"side": "S", "offset": 0, "width": 6}]},
        style="modern_urban",
        seed=3,
        meshes_dir=str(tmp_path),
    )
    assert out["clearance"]["passed"] is True
    assert out["prop3d_bound"] >= 1
    bound_names = {p["name"]: p.get("mesh") for p in out["parts"] if p.get("mesh")}
    assert bound_names.get("Cabinet") == "oak_cabinet_multigroup" or bound_names.get("Desk") == "tactical_command_console"
