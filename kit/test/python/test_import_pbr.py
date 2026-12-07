"""Tests for Phase V1: full 5-map PBR preservation in import_blender.py, scan-backed style packs,
and architectural surface maps in terrainmaps.py."""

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
import trims_pbr  # noqa: E402
import terrainmaps  # noqa: E402


def test_all_style_packs_reference_cc0_scans():
    pack_dir = os.path.join(REPO, "kit", "world", "style_packs")
    packs = [f for f in os.listdir(pack_dir) if f.endswith(".json")]
    assert len(packs) == 6
    for fname in packs:
        data = json.load(open(os.path.join(pack_dir, fname), encoding="utf-8"))
        scans = []
        for sheet in (data.get("trim_sheets") or {}).values():
            for strip in sheet.get("strips") or []:
                if strip.get("scan"):
                    scans.append(strip["scan"])
        assert len(scans) >= 5, f"{fname} should bind real CC0 scans on architectural strips"


def test_terrainmaps_includes_architectural_part_scans():
    for mat in ("Concrete", "Metal", "DiamondPlate", "Slate", "Basalt", "Brick", "Wood"):
        assert mat in terrainmaps.PART_SCANS


def test_import_blender_preserves_all_five_pbr_maps(tmp_path):
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")

    glb_path = tmp_path / "pbr_cube.glb"
    out_dir = tmp_path / "worldmeshes"
    make_script = tmp_path / "make_pbr_glb.py"
    # Build a real glTF/GLB inside Blender with Color, Normal, Roughness, Metallic, and Emissive textures!
    make_script.write_text(
        f"""
import os, sys, bpy, numpy as np
sys.path.insert(0, {os.path.join(REPO, 'kit', 'world')!r})
import trims_pbr

tmp = {str(tmp_path)!r}
sz = 64
col = np.zeros((sz, sz, 3), dtype=np.uint8); col[..., 0] = 200; col[..., 1] = 120; col[..., 2] = 60
nrm = np.zeros((sz, sz, 3), dtype=np.uint8); nrm[..., 0] = 128; nrm[..., 1] = 148; nrm[..., 2] = 255
rgh = np.full((sz, sz), 180, dtype=np.uint8)
mtl = np.full((sz, sz), 220, dtype=np.uint8)
emi = np.zeros((sz, sz, 3), dtype=np.uint8); emi[..., 1] = 230; emi[..., 2] = 255

trims_pbr.write_png(os.path.join(tmp, 'col.png'), col)
trims_pbr.write_png(os.path.join(tmp, 'nrm.png'), nrm)
trims_pbr.write_png(os.path.join(tmp, 'rgh.png'), rgh)
trims_pbr.write_png(os.path.join(tmp, 'mtl.png'), mtl)
trims_pbr.write_png(os.path.join(tmp, 'emi.png'), emi)

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=2.0)
obj = bpy.context.active_object
mat = bpy.data.materials.new('HeroArmor')
mat.use_nodes = True
nt = mat.node_tree
bsdf = nt.nodes.get('Principled BSDF')

def add_img(fname, noncolor=False):
    n = nt.nodes.new('ShaderNodeTexImage')
    n.image = bpy.data.images.load(os.path.join(tmp, fname))
    if noncolor:
        n.image.colorspace_settings.name = 'Non-Color'
    return n

nt.links.new(add_img('col.png').outputs['Color'], bsdf.inputs['Base Color'])
nt.links.new(add_img('rgh.png', True).outputs['Color'], bsdf.inputs['Roughness'])
nt.links.new(add_img('mtl.png', True).outputs['Color'], bsdf.inputs['Metallic'])
nm = nt.nodes.new('ShaderNodeNormalMap')
nt.links.new(add_img('nrm.png', True).outputs['Color'], nm.inputs['Color'])
nt.links.new(nm.outputs['Normal'], bsdf.inputs['Normal'])
for ek in ('Emission Color', 'Emission'):
    if ek in bsdf.inputs:
        nt.links.new(add_img('emi.png').outputs['Color'], bsdf.inputs[ek])
        break
if 'Emission Strength' in bsdf.inputs:
    bsdf.inputs['Emission Strength'].default_value = 2.0

obj.data.materials.append(mat)
bpy.ops.export_scene.gltf(filepath={str(glb_path)!r}, export_format='GLB')
""",
        encoding="utf-8",
    )
    r1 = subprocess.run([blender, "-b", "--factory-startup", "--python-exit-code", "2", "-P", str(make_script)], capture_output=True, text=True)
    assert r1.returncode == 0, r1.stderr + "\n" + r1.stdout
    assert glb_path.is_file()

    items_json = tmp_path / "items.json"
    items_json.write_text(json.dumps([{"name": "hero_box", "file": str(glb_path), "height": 6.0, "texRes": 64}]), encoding="utf-8")
    r2 = subprocess.run(
        [blender, "-b", "--factory-startup", "--python-exit-code", "2", "-P", os.path.join(REPO, "kit", "world", "import_blender.py"), "--", str(items_json), str(out_dir)],
        capture_output=True,
        text=True,
    )
    assert r2.returncode == 0, r2.stderr + "\n" + r2.stdout

    reg = json.loads((out_dir / "meshes.json").read_text(encoding="utf-8"))
    assert "hero_box" in reg
    assert abs(reg["hero_box"]["size"][1] - 6.0) < 0.05
    piece_name = reg["hero_box"]["parts"][0]
    piece = reg[piece_name]
    maps = piece.get("maps") or {}
    for ch in ("color", "normal", "roughness", "metallic", "emissive"):
        assert ch in maps, f"missing PBR map channel {ch} in {maps}"
        fpath = out_dir / maps[ch]
        assert fpath.is_file(), f"missing exported map file {fpath}"

    # Verify unpacked glTF metallicRoughness G/B channels preserve distinct values (~180 vs ~220)!
    rgh_out = trims_pbr.read_png(str(out_dir / maps["roughness"]))
    mtl_out = trims_pbr.read_png(str(out_dir / maps["metallic"]))
    assert abs(float(np.mean(rgh_out)) - 180.0) < 12.0
    assert abs(float(np.mean(mtl_out)) - 220.0) < 12.0
