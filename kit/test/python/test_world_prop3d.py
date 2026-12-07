"""Tests for the World-Integrated 3D Prop Pipeline (kit/world/prop3d/).

Verifies:
  1. Complete isolation from the standalone Parallax 3D pipeline (zero runtime
     imports or sys.path hops into kit/blender, kit/gen, or kit/tools).
  2. CLI argument parsing across all 7 subcommands (make, clean, retopo, sharpen, lookdev, check, cad).
  3. End-to-end headless Blender pipeline: make_clean --denoise -> Instant Meshes / QuadriFlow
     pure-quad retopo + 4-map PBR bake -> prop_check QA -> 6-view Cycles prop_lookdev sheet ->
     worldmeshes/meshes.json registration + deterministic cache hit.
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


def test_prop3d_zero_cross_imports_and_isolation():
    """No Python module inside kit/world/prop3d/ may import or invoke kit/blender, kit/gen, or kit/tools."""
    py_files = sorted(glob.glob(os.path.join(PROP3D_DIR, "**", "*.py"), recursive=True))
    assert len(py_files) >= 30, f"Expected >= 30 copied prop3d modules, got {len(py_files)}"
    assert prop3d_paths.COPIED_FROM_3D_COMMIT

    forbidden_path_re = re.compile(r'os\.path\.join\([^)]*["\'](blender|gen|tools)["\']')
    violations: list[str] = []
    for fpath in py_files:
        src = open(fpath, encoding="utf-8", errors="replace").read()
        # Syntax check every copied file
        tree = ast.parse(src, filename=fpath)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module.startswith(("kit.blender", "kit.gen", "kit.tools")):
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
    a_make = ap.parse_args(["make", "hero_turret", "--prompt", "sci-fi turret", "--height", "8", "--route", "hard_surface", "--quads", "4500"])
    assert a_make.cmd == "make" and a_make.route == "hard_surface" and a_make.quads == 4500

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
