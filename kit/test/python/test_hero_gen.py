"""Tests for Phase V4 local GPU 3D hero prop bridge (kit/world/hero_gen.py)."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import numpy as np
from PIL import Image
import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
WORLD_DIR = os.path.join(REPO_ROOT, "kit", "world")
KIT_DIR = os.path.join(REPO_ROOT, "kit")
for p in (WORLD_DIR, KIT_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

import blender_path  # noqa: E402
import hero_gen  # noqa: E402


def test_parse_args_and_alpha_detection(tmp_path):
    args = hero_gen.parse_args(
        ["hero_statue", "--prompt", "a weathered bronze statue", "--height", "12.5", "--seed", "42"]
    )
    assert args.name == "hero_statue"
    assert args.prompt == "a weathered bronze statue"
    assert args.height == 12.5
    assert args.seed == 42
    assert args.max_tris == 16000

    # Opaque RGB PNG should report False
    opaque = tmp_path / "opaque.png"
    Image.new("RGB", (32, 32), (120, 120, 120)).save(opaque)
    assert hero_gen.image_has_alpha(str(opaque)) is False

    # Cutout RGBA PNG (center opaque, border transparent) should report True
    rgba = np.zeros((32, 32, 4), dtype=np.uint8)
    rgba[8:24, 8:24, :] = [200, 180, 160, 255]
    cutout = tmp_path / "cutout.png"
    Image.fromarray(rgba, mode="RGBA").save(cutout)
    assert hero_gen.image_has_alpha(str(cutout)) is True


def test_hero_gen_glb_import_and_cache(tmp_path):
    blender = blender_path.find_blender()
    if not blender:
        pytest.skip("Blender not installed on this machine")

    glb_path = tmp_path / "sample_prop.glb"
    col_path = tmp_path / "col.png"
    mr_path = tmp_path / "mr.png"
    Image.new("RGB", (64, 64), (90, 110, 130)).save(col_path)
    # Packed glTF metallicRoughness: G=roughness(180), B=metallic(210)
    mr = np.zeros((64, 64, 3), dtype=np.uint8)
    mr[:, :, 1] = 180
    mr[:, :, 2] = 210
    Image.fromarray(mr, mode="RGB").save(mr_path)

    make_glb_py = tmp_path / "make_glb.py"
    make_glb_py.write_text(
        f"""
import bpy

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_monkey_add(size=2.0, location=(0.0, 0.0, 1.0))
obj = bpy.context.active_object
mat = bpy.data.materials.new("HeroMat")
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
    work_dir = tmp_path / "worldheroes"
    args = hero_gen.parse_args(
        [
            "hero_monkey",
            "--glb",
            str(glb_path),
            "--height",
            "8.0",
            "--max-tris",
            "4000",
            "--tex-res",
            "256",
            "--out",
            str(out_dir),
            "--work",
            str(work_dir),
        ]
    )
    res1 = hero_gen.build_hero_prop(args)
    assert res1["cached"] is False
    reg = json.loads((out_dir / "meshes.json").read_text(encoding="utf-8"))
    assert "hero_monkey" in reg
    entry = reg["hero_monkey"]
    parts = entry.get("parts") or ["hero_monkey"]
    assert len(parts) >= 1
    first_part = reg[parts[0]]
    assert abs(first_part["size"][1] - 8.0) < 0.25
    maps = first_part.get("maps") or {}
    assert "color" in maps and "roughness" in maps and "metallic" in maps

    # Second run with identical args must hit deterministic cache
    res2 = hero_gen.build_hero_prop(args)
    assert res2["cached"] is True
    assert res2["cache_key"] == res1["cache_key"]
