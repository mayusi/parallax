"""Tests for the World-Integrated Full 3D Model Pipeline (kit/world/prop3d/).

Verifies:
  1. Complete isolation from the standalone Parallax 3D pipeline (zero runtime
     imports or sys.path hops into kit/blender, kit/gen, kit/tools, or kit/refs
     across all 120+ copied modules in builder/, engines/, mesh/, cad/, qa/).
  2. CLI argument parsing across all 13 subcommands (new, build, optimize, look,
     publish, manifest, make, clean, retopo, sharpen, lookdev, check, cad).
  3. End-to-end headless Blender `rbx.Asset` workflow: `world prop new` -> `--geo` ->
     full `world prop build` -> 6-panel `world prop look sheet` -> `world prop publish`
     into `worldmeshes/meshes.json` -> `world prop manifest --init`.
  4. End-to-end headless Blender retopo workflow: `make_clean` -> Instant Meshes /
     QuadriFlow pure-quad retopo + 4-map PBR bake -> `prop_check` QA -> 6-view
     Cycles `prop_lookdev` sheet -> `worldmeshes/meshes.json` + cache hit.
"""

from __future__ import annotations

import ast
import glob
import json
import os
import re
import subprocess
import sys

import numpy as np
from PIL import Image
import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
PROP3D_DIR = os.path.join(REPO_ROOT, "kit", "world", "prop3d")
if PROP3D_DIR not in sys.path:
    sys.path.insert(0, PROP3D_DIR)

import paths as prop3d_paths  # noqa: E402
import pipeline as prop3d_pipeline  # noqa: E402
import world_bridge as prop3d_bridge  # noqa: E402


def test_prop3d_zero_cross_imports_and_isolation():
    """No Python module inside kit/world/prop3d/ may import or invoke kit/blender, kit/gen, kit/tools, or kit/refs."""
    py_files = sorted(glob.glob(os.path.join(PROP3D_DIR, "**", "*.py"), recursive=True))
    assert len(py_files) >= 120, f"Expected >= 120 copied prop3d modules (builder+engines+mesh+cad+qa), got {len(py_files)}"
    assert prop3d_paths.COPIED_FROM_3D_COMMIT
    assert os.path.isfile(os.path.join(prop3d_paths.BUILDER_DIR, "rbx.py"))

    forbidden_path_re = re.compile(
        r'os\.path\.join\([^)]*(?:["\'](blender|gen|tools)["\']|(?:KIT|["\']kit["\'])[^)]*["\']refs["\'])'
    )
    violations: list[str] = []
    for fpath in py_files:
        src = open(fpath, encoding="utf-8", errors="replace").read()
        # Syntax check every copied file
        tree = ast.parse(src, filename=fpath)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module.startswith(("kit.blender", "kit.gen", "kit.tools", "kit.refs")):
                    violations.append(f"{os.path.relpath(fpath, REPO_ROOT)}: imports {node.module}")
        for lineno, line in enumerate(src.splitlines(), 1):
            s = line.strip()
            if s.startswith("#"):
                continue
            if forbidden_path_re.search(line):
                violations.append(f"{os.path.relpath(fpath, REPO_ROOT)}:{lineno}: {s}")
    assert not violations, "prop3d must stay decoupled from standalone 3D lane:\n" + "\n".join(violations)


def test_prop3d_cli_parsing_all_subcommands():
    ap = prop3d_pipeline.build_parser()
    a_new = ap.parse_args(["new", "hero_console", "--world", "Citadel", "--tier", "hero", "--route", "cad"])
    assert a_new.cmd == "new" and a_new.tier == "hero" and a_new.route == "cad"

    a_bldg = ap.parse_args(["new", "medieval_tavern", "--tier", "hero", "--route", "building"])
    assert a_bldg.cmd == "new" and a_bldg.route == "building"

    a_build = ap.parse_args(["build", "hero_console", "--geo", "--only", "Chassis"])
    assert a_build.cmd == "build" and a_build.geo and a_build.only == "Chassis"

    a_opt = ap.parse_args(["optimize", "hero_console"])
    assert a_opt.cmd == "optimize" and a_opt.target == "hero_console"

    a_look_sheet = ap.parse_args(["look", "hero_console", "sheet", "--res", "320x240"])
    assert a_look_sheet.cmd == "look" and a_look_sheet.mode == "sheet" and a_look_sheet.res == "320x240"

    a_look_cu = ap.parse_args(["look", "hero_console", "closeup", "--part", "Plinth", "--view", "front"])
    assert a_look_cu.cmd == "look" and a_look_cu.mode == "closeup" and a_look_cu.part == "Plinth"

    a_pub = ap.parse_args(["publish", "hero_console", "--height", "6.5", "--raw"])
    assert a_pub.cmd == "publish" and a_pub.height == 6.5 and a_pub.raw

    a_mf = ap.parse_args(["manifest", "Citadel", "--init"])
    assert a_mf.cmd == "manifest" and a_mf.init

    a_make = ap.parse_args(["make", "hero_turret", "--prompt", "sci-fi turret", "--height", "8", "--route", "hard_surface", "--quads", "4500", "--rbx-wrap"])
    assert a_make.cmd == "make" and a_make.route == "hard_surface" and a_make.quads == 4500 and a_make.rbx_wrap

    a_clean = ap.parse_args(["clean", "in.glb", "out.glb", "--denoise", "--round"])
    assert a_clean.cmd == "clean" and a_clean.denoise and a_clean.round_body

    a_retopo = ap.parse_args(["retopo", "in.glb", "out.glb", "--quads", "3000", "--remesher", "quadriflow"])
    assert a_retopo.cmd == "retopo" and a_retopo.quads == 3000 and a_retopo.remesher == "quadriflow"

    a_sharp = ap.parse_args(["sharpen", "in.glb", "out.glb", "--about", "iron statue"])
    assert a_sharp.cmd == "sharpen" and a_sharp.about == "iron statue"

    a_look = ap.parse_args(["lookdev", "hero_turret", "--tile", "256"])
    assert a_look.cmd == "lookdev" and a_look.tile == 256

    a_chk = ap.parse_args(["check", "hero_turret", "--max-tris", "15000"])
    assert a_chk.cmd == "check" and a_chk.max_tris == 15000

    a_cad = ap.parse_args(["cad", "valve_wheel", "valve.py", "--height", "4.0", "--fillet-mm", "1.5"])
    assert a_cad.cmd == "cad" and a_cad.fillet_mm == 1.5


def test_prop3d_rbx_asset_new_build_look_publish_and_manifest(tmp_path):
    """Full copied rbx.Asset workflow: new -> geo -> build -> look sheet -> publish -> world manifest."""
    blender = prop3d_paths.find_blender()
    if not blender:
        pytest.skip("Blender not installed on this machine")

    props_dir = tmp_path / "props"
    work_dir = tmp_path / "worldprops"
    meshes_dir = tmp_path / "worldmeshes"

    # 1. Scaffold starter rbx.Asset build script
    scaf = prop3d_pipeline.scaffold_rbx_prop(
        "test_console",
        props_dir=str(props_dir),
        world="TestKeep",
        tier="prop",
        route="cad",
    )
    assert os.path.isfile(scaf["script"])
    assert os.path.isfile(scaf["brief"])

    # 2. Fast --geo check
    geo_res = prop3d_pipeline.run_rbx_build(
        "test_console",
        work_dir=str(work_dir),
        props_dir=str(props_dir),
        geo=True,
    )
    assert geo_res["mode"] == "geo"
    assert geo_res["verdict_status"] in ("pass", "warn")

    # 3. Full rbx.Asset PBR bake & export
    bld_res = prop3d_pipeline.run_rbx_build(
        "test_console",
        work_dir=str(work_dir),
        props_dir=str(props_dir),
    )
    assert bld_res["verdict_status"] in ("pass", "warn"), bld_res
    assert bld_res["manifest"] and os.path.isfile(bld_res["manifest"])
    assert bld_res["blend"] and os.path.isfile(bld_res["blend"])

    # 4. Render 6-panel studio/Roblox Day/Night/Clay/Wire/Texels presentation sheet
    look_res = prop3d_pipeline.run_rbx_look(
        "test_console",
        mode="sheet",
        work_dir=str(work_dir),
        meshes_dir=str(meshes_dir),
        res="280x210",
    )
    assert look_res["mode"] == "sheet"
    assert os.path.isfile(look_res["out"])
    sheet_im = Image.open(look_res["out"])
    assert sheet_im.width >= 800 and sheet_im.height >= 450
    assert np.asarray(sheet_im).std() > 5.0

    # 5. Publish directly into build/worldmeshes/meshes.json via world_bridge
    pub_res = prop3d_bridge.publish_rbx_asset(
        "test_console",
        prop_build_dir=str(work_dir),
        out_dir=str(meshes_dir),
    )
    assert pub_res["tris"] > 0
    assert len(pub_res["parts"]) >= 1
    reg = json.loads((meshes_dir / "meshes.json").read_text(encoding="utf-8"))
    assert "test_console" in reg
    assert reg["test_console"]["prop3d"]["source"] == "rbx_asset"
    p0 = reg["test_console"]["parts"][0]
    assert (meshes_dir / f"{p0}.fbx").is_file()
    assert (meshes_dir / f"{p0}.mesh.json").is_file()
    assert "color" in (reg[p0].get("maps") or {})

    # 6. Audit world blueprint with world prop manifest --init
    reg["ph_cliff_01"] = {"kind": "piece", "scan": True, "tris": 1200, "size": [10, 8, 6]}
    (meshes_dir / "meshes.json").write_text(json.dumps(reg, indent=2), encoding="utf-8")
    bp_path = tmp_path / "TestKeep.json"
    bp_path.write_text(
        json.dumps(
            {
                "name": "TestKeep",
                "build": [
                    {"mesh": {"mesh": "test_console", "pos": [0, 0, 0]}},
                    {"mesh": {"mesh": "ph_cliff_01", "pos": [20, 0, 0]}},
                    {"mesh": {"mesh": "iron_gate_01", "pos": [0, 0, 15]}},
                ],
            }
        ),
        encoding="utf-8",
    )
    audit = prop3d_pipeline.run_world_manifest(
        str(bp_path),
        meshes_dir=str(meshes_dir),
        init=True,
    )
    assert audit["counts"]["prop3d_rbx"] == 1
    assert audit["counts"]["photogrammetry_scan"] == 1
    assert audit["counts"]["missing"] == 1
    assert audit["props_manifest"] and os.path.isfile(audit["props_manifest"])

    # 7. Scaffold multi-group --route building starter and verify R6/R15 doorway + glass group structure
    b_scaf = prop3d_pipeline.scaffold_rbx_prop(
        "test_gatehouse",
        props_dir=str(props_dir),
        world="TestKeep",
        tier="prop",
        route="building",
    )
    b_src = open(b_scaf["script"], encoding="utf-8").read()
    assert 'group="walls"' in b_src and 'group="roof"' in b_src and 'group="glass"' in b_src
    assert "DOOR_W, DOOR_H = 6.0, 10.0" in b_src


def test_prop3d_end_to_end_clean_retopo_check_lookdev_and_cache(tmp_path):
    blender = prop3d_paths.find_blender()
    if not blender:
        pytest.skip("Blender not installed on this machine")

    glb_path = tmp_path / "dense_prop.glb"
    col_path = tmp_path / "col.png"
    mr_path = tmp_path / "mr.png"
    # Rich mid-tone copper/slate albedo (within 30..240 physical sRGB range)
    Image.new("RGB", (64, 64), (135, 112, 92)).save(col_path)
    mr = np.zeros((64, 64, 3), dtype=np.uint8)
    mr[:, :, 1] = 140  # roughness
    mr[:, :, 2] = 180  # metallic
    Image.fromarray(mr, mode="RGB").save(mr_path)

    make_glb_py = tmp_path / "make_dense_glb.py"
    make_glb_py.write_text(
        f"""
import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=4, radius=1.0, location=(0.0, 0.0, 1.0))
obj = bpy.context.active_object
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.uv.smart_project(angle_limit=1.15, island_margin=0.01)
bpy.ops.object.mode_set(mode="OBJECT")

mat = bpy.data.materials.new("DenseMat")
mat.use_nodes = True
nt = mat.node_tree
bsdf = nt.nodes["Principled BSDF"]

t_col = nt.nodes.new("ShaderNodeTexImage")
t_col.image = bpy.data.images.load({str(col_path)!r})
nt.links.new(t_col.outputs["Color"], bsdf.inputs["Base Color"])

t_mr = nt.nodes.new("ShaderNodeTexImage")
t_mr.image = bpy.data.images.load({str(mr_path)!r})
t_mr.image.colorspace_settings.name = "Non-Color"
sep = nt.nodes.new("ShaderNodeSeparateColor")
nt.links.new(t_mr.outputs["Color"], sep.inputs["Color"])
nt.links.new(sep.outputs["Green"], bsdf.inputs["Roughness"])
nt.links.new(sep.outputs["Blue"], bsdf.inputs["Metallic"])

obj.data.materials.append(mat)
bpy.ops.export_scene.gltf(filepath={str(glb_path)!r}, export_format="GLB")
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [blender, "-b", "--factory-startup", "--python-exit-code", "2", "-P", str(make_glb_py)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr + "\n" + proc.stdout
    assert glb_path.is_file()

    out_dir = tmp_path / "worldmeshes"
    work_dir = tmp_path / "worldprops"
    ap = prop3d_pipeline.build_parser()
    args = ap.parse_args(
        [
            "make",
            "prop_relic",
            "--glb",
            str(glb_path),
            "--height",
            "6.0",
            "--route",
            "organic",
            "--quads",
            "900",
            "--max-tris",
            "6000",
            "--tex-res",
            "256",
            "--bake-res",
            "256",
            "--lookdev-tile",
            "256",
            "--lookdev-samples",
            "8",
            "--out",
            str(out_dir),
            "--work",
            str(work_dir),
        ]
    )
    res1 = prop3d_pipeline.build_world_prop(args)
    assert res1["cached"] is False
    assert res1["qa"]["status"] == "pass"
    assert res1["qa"]["tris"] <= 6000
    assert res1["lookdev_sheet"] and os.path.isfile(res1["lookdev_sheet"])
    sheet_im = Image.open(res1["lookdev_sheet"])
    assert sheet_im.size == (768, 512)
    assert np.asarray(sheet_im).std() > 5.0

    reg = json.loads((out_dir / "meshes.json").read_text(encoding="utf-8"))
    assert "prop_relic" in reg
    entry = reg["prop_relic"]
    assert entry.get("prop3d", {}).get("qa_status") == "pass"
    parts = entry.get("parts") or ["prop_relic"]
    part_entry = reg[parts[0]]
    assert abs(part_entry["size"][1] - 6.0) < 0.25
    maps = part_entry.get("maps") or {}
    assert "color" in maps and "normal" in maps and "roughness" in maps and "metallic" in maps

    # Second run must hit deterministic cache
    res2 = prop3d_pipeline.build_world_prop(args)
    assert res2["cached"] is True
    assert res2["cache_key"] == res1["cache_key"]
