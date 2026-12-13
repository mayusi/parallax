"""test_v6_engine_roundtrip.py — End-to-end v6.0 4-Engine Round-Trip, Roblox Dual-UV Flattener & Rig Tests.

Verifies all 7 Track 2 root-cause fixes live in Blender 5.2 LTS (re-importing exported
`.glb` and `.fbx` files back into fresh empty Blender 5.2 scenes):
  1. Pure-Python checks:
     - Godot 4 `res://` double-slash URI fix (never `res:/`)
     - Roblox `<= 1024px` SurfaceAppearance map clamping, studs scale (`3.5714x`), manifest & World v4 bridge
     - Unreal 5 `import_as_skeletal=True` manifest & `SK_` import script
     - Unity multi-part `LODGroup` tier grouping (4 tiers, never 1-per-part)
  2. Live Blender 5.2 Dual-UV Airlock Gate (`flow6_airlock_bulkhead_trim.py`) 4-engine round-trip:
     - Roblox: single-UV0 flattened, `<= 1024px` SurfaceAppearance PNGs, studs scale (~3.571x), separated `_LOD0.fbx` + `_LOD1.fbx` + `_collision.fbx`, all parts <= 10k tris
     - Godot 4: LOD0 preserved, `res://` double slash, real ORM + `+Y` normal PNGs
     - Unreal 5: LOD0 preserved, cm scale (~100x), `UCX_` hulls, bit-exact `-Y` DirectX `_normal_dx.png`
     - Unity: LOD0 preserved, m scale (~1x), `_Col` hulls, 4-tier `LODGroup`, real `MetallicSmoothness` PNG
     - Real `--pbr-parity` round-trip re-import verification
  3. Live Blender 5.2 Rigged Bust + Cape (`flow7b_armored_bust_cape_rig.py`) round-trip:
     - 9/9 bones + 8/8 skinned meshes + exact normalized weights (`sum==1.0`, `<=4` influences) surviving FBX & GLB round-trip across all 4 engines!
     - Unreal 5 manifest sets `import_as_skeletal=True`
  4. Live Blender 5.2 >10k-tri MeshPart splitter (`split_mesh_to_tri_budget`) + Flow 2 `Lookdev_Studio_Floor` leak check.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
KIT_DIR = os.path.join(ROOT, "kit")
CORE_DIR = os.path.join(KIT_DIR, "core")
ENGINES_DIR = os.path.join(KIT_DIR, "engines")
TOOLS_DIR = os.path.join(KIT_DIR, "tools")
WORLD_V4_DIR = os.path.join(KIT_DIR, "world", "v4")

for _p in (KIT_DIR, CORE_DIR, ENGINES_DIR, TOOLS_DIR, WORLD_V4_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import engines  # noqa: E402
import export_profiles  # noqa: E402
import godot_emit  # noqa: E402
import roblox_emit  # noqa: E402
import roblox_export_v4  # noqa: E402
import unity_emit  # noqa: E402
import unreal_emit  # noqa: E402
from blender_path import find_blender  # noqa: E402


BLENDER = find_blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


def _make_2k_pbr_maps(size: int = 2048) -> dict[str, np.ndarray]:
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32) / float(max(size - 1, 1))
    albedo = np.zeros((size, size, 3), dtype=np.uint8)
    albedo[..., 0] = np.clip(np.rint(50 + 180 * xx), 0, 255).astype(np.uint8)
    albedo[..., 1] = np.clip(np.rint(80 + 130 * yy), 0, 255).astype(np.uint8)
    albedo[..., 2] = 140
    nx = (xx - 0.5) * 0.6
    ny = (yy - 0.5) * 0.6
    nz = np.sqrt(np.maximum(1.0 - nx * nx - ny * ny, 0.05))
    nrm = np.clip(np.rint(np.stack([nx * 0.5 + 0.5, ny * 0.5 + 0.5, nz * 0.5 + 0.5], axis=-1) * 255.0), 0, 255).astype(np.uint8)
    rough = np.clip(np.rint((0.2 + 0.6 * xx) * 255.0), 0, 255).astype(np.uint8)
    metal = np.where(yy > 0.5, 220, 20).astype(np.uint8)
    ao = np.clip(np.rint((0.5 + 0.5 * yy) * 255.0), 0, 255).astype(np.uint8)
    return {"albedo": albedo, "normal": nrm, "roughness": rough, "metalness": metal, "ao": ao}


class TestV6EngineFixesPurePython(unittest.TestCase):
    def test_godot_res_double_slash_uri(self):
        self.assertEqual(godot_emit._to_res_path("textures/Airlock_albedo.png", "res://"), "res://textures/Airlock_albedo.png")
        self.assertEqual(godot_emit._to_res_path("/Airlock.glb", "res://"), "res://Airlock.glb")
        self.assertEqual(godot_emit._to_res_path("textures/a.png", "res://assets/"), "res://assets/textures/a.png")

        tres = godot_emit.generate_godot_tres(
            "Airlock",
            albedo_path="textures/Airlock_albedo.png",
            orm_path="textures/Airlock_orm.png",
            normal_path="textures/Airlock_normal.png",
        )
        self.assertIn('path="res://textures/Airlock_albedo.png"', tres)
        self.assertIn('path="res://textures/Airlock_orm.png"', tres)
        self.assertIn('path="res://textures/Airlock_normal.png"', tres)
        self.assertNotIn('path="res:/textures/', tres)

        tscn = godot_emit.generate_godot_tscn(
            "Airlock",
            glb_rel_path="Airlock.glb",
            material_rel_path="Airlock.tres",
            lod_names=["Frame_LOD0", "Door_LOD0", "Frame_LOD1", "Door_LOD1"],
        )
        self.assertIn('path="res://Airlock.glb"', tscn)
        self.assertIn('path="res://Airlock.tres"', tscn)
        self.assertNotIn('path="res:/Airlock', tscn)

    def test_roblox_emit_pure_python_1024_cap_studs_and_world_v4_bridge(self):
        maps_2k = _make_2k_pbr_maps(2048)
        with tempfile.TemporaryDirectory() as tmp:
            res = engines.emit_asset(
                "roblox",
                "AirlockGate",
                mesh_objs=["Frame", "Door"],
                out_dir=os.path.join(tmp, "direct"),
                textures=maps_2k,
                source_unit_scale="meters",
                export_fbx=False,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["engine"], "roblox")
            self.assertAlmostEqual(res["scale_factor"], 1000.0 / 280.0, places=4)
            self.assertTrue(os.path.isfile(res["surface_appearance_path"]))
            for key in ("ColorMap", "NormalMap", "RoughnessMap", "MetalnessMap"):
                self.assertIn(key, res["textures"])
                arr = godot_emit._read_png_u8(res["textures"][key])
                self.assertLessEqual(arr.shape[0], 1024)
                self.assertLessEqual(arr.shape[1], 1024)

            # Verify World v4 helper bridge delegates cleanly to roblox_emit
            wres = roblox_export_v4.emit_world_prop_roblox(
                "CafeAwning",
                mesh_objs=["AwningMesh"],
                out_dir=os.path.join(tmp, "world_v4_prop"),
                textures=maps_2k,
                source_unit_scale="meters",
                export_fbx=False,
            )
            self.assertTrue(wres["ok"])
            self.assertEqual(wres["engine"], "roblox")
            self.assertTrue(os.path.isfile(wres["surface_appearance_path"]))

    def test_ue5_skeletal_manifest_and_unity_multipart_lodgroup(self):
        man = unreal_emit.generate_ue5_manifest(
            "ArmoredBust",
            mesh_file="ArmoredBust.fbx",
            lod_names=["Torso_LOD0", "Cape_LOD0", "Torso_LOD1", "Cape_LOD1"],
            is_skeletal=True,
            armature_names=["ArmoredBustRig"],
            bone_count=9,
        )
        self.assertTrue(man["mesh"]["import_settings"]["import_as_skeletal"])
        self.assertTrue(man["mesh"]["import_settings"]["import_mesh_lods"])
        self.assertEqual(man["mesh"]["skeleton"]["bone_count"], 9)

        script = unreal_emit.generate_ue5_import_script("ArmoredBust", "ArmoredBust_ue5_manifest.json")
        ast.parse(script)
        self.assertIn("import_as_skeletal", script)
        self.assertIn("SK_", script)

        # Unity prefab with 4 parts x 3 LODs -> exactly 3 LODGroup tiers (NOT 12 tiers!)
        lods = [f"Part{i}_LOD{lvl}" for lvl in range(3) for i in range(4)]
        prefab = unity_emit.generate_unity_prefab(
            "MultiAsset",
            model_guid=unity_emit.deterministic_unity_guid("MultiAsset.fbx"),
            material_guid=unity_emit.deterministic_unity_guid("MultiAsset.mat"),
            lod_names=lods,
        )
        self.assertEqual(prefab.count("screenRelativeHeight:"), 3)


_BLENDER_ROUNDTRIP_DRIVER = r'''
import json
import os
import re
import sys
import numpy as np
import bpy
import bmesh
from mathutils import Vector

ROOT = sys.argv[sys.argv.index("--") + 1]
OUT_DIR = sys.argv[sys.argv.index("--") + 2]

for sub in ("kit", "kit/core", "kit/blender", "kit/engines", "kit/tools", "kit/examples/gauntlet"):
    p = os.path.join(ROOT, sub)
    if p not in sys.path:
        sys.path.insert(0, p)

import export3d_cli
import roblox_emit
from godot_emit import _read_png_u8
import flow6_airlock_bulkhead_trim as F6
import flow7b_armored_bust_cape_rig as F7B
import flow2_cine_rangefinder as F2


def _world_bbox_diag(objs):
    pts = []
    for o in objs:
        if o.type == "MESH" and o.data and len(o.data.vertices) > 0:
            mw = o.matrix_world
            for c in o.bound_box:
                pts.append(mw @ Vector(c))
    if not pts:
        return 0.0
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return float((hi - lo).length)


def _inspect_reimported_scene(filepath, ext):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if ext == ".glb":
        bpy.ops.import_scene.gltf(filepath=filepath)
    else:
        bpy.ops.import_scene.fbx(filepath=filepath)
    bpy.context.view_layer.update()

    meshes = [o for o in bpy.data.objects if o.type == "MESH" and o.data and len(o.data.polygons) > 0]
    # Filter out Blender glTF importer bone-shape helper Icosphere if present
    meshes = [o for o in meshes if not (o.name.startswith("Icosphere") and len(o.data.vertices) <= 42 and not o.data.materials)]
    arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]

    col_re = re.compile(r"(?:-col|_Col(?:_\d+)?)(?:\.\d+)?$")
    lod_nz_re = re.compile(r"_LOD[1-9]\d*(?:\.\d+)?$", re.IGNORECASE)
    lod0_meshes = [
        o for o in meshes
        if not o.name.startswith("UCX_")
        and not col_re.search(o.name)
        and not lod_nz_re.search(o.name)
    ]
    col_meshes = [
        o for o in meshes
        if o.name.startswith("UCX_") or bool(col_re.search(o.name))
    ]
    max_tris = max((sum(max(0, len(p.vertices) - 2) for p in o.data.polygons) for o in meshes), default=0)
    total_tris = sum(sum(max(0, len(p.vertices) - 2) for p in o.data.polygons) for o in meshes)
    lod0_tris = sum(sum(max(0, len(p.vertices) - 2) for p in o.data.polygons) for o in lod0_meshes)
    max_uv_layers = max((len(o.data.uv_layers) for o in lod0_meshes), default=0)
    min_uv_layers = min((len(o.data.uv_layers) for o in lod0_meshes), default=0)

    # Skin weight inspection
    skinned_meshes = 0
    max_inf = 0
    max_norm_drift = 0.0
    for o in lod0_meshes:
        if not o.vertex_groups:
            continue
        has_w = False
        for v in o.data.vertices:
            ws = [g.weight for g in v.groups if g.weight > 1e-6]
            if not ws:
                continue
            has_w = True
            max_inf = max(max_inf, len(ws))
            max_norm_drift = max(max_norm_drift, abs(sum(ws) - 1.0))
        if has_w:
            skinned_meshes += 1

    bones = sum(len(a.data.bones) for a in arms if a.data)
    return {
        "mesh_count": len(meshes),
        "lod0_count": len(lod0_meshes),
        "col_count": len(col_meshes),
        "total_tris": int(total_tris),
        "lod0_tris": int(lod0_tris),
        "max_part_tris": int(max_tris),
        "max_uv_layers": int(max_uv_layers),
        "min_uv_layers": int(min_uv_layers),
        "bbox_diag": round(_world_bbox_diag(lod0_meshes or meshes), 4),
        "armature_count": len(arms),
        "bone_count": int(bones),
        "skinned_meshes": int(skinned_meshes),
        "max_influences": int(max_inf),
        "max_norm_drift": round(float(max_norm_drift), 6),
    }


results = {}

# -----------------------------------------------------------------------
# (A) Flow 6 Dual-UV Airlock Gate -> export3d_cli --engine all --lods --collision --pbr-parity
# -----------------------------------------------------------------------
f6_dir = os.path.join(OUT_DIR, "flow6")
os.makedirs(f6_dir, exist_ok=True)
f6_res = F6.build_flow6_airlock_bulkhead(trim_res=512, atlas_dir=f6_dir, render_sheet_path=None, render_diag_path=None, grounding_res=256, grounding_samples=8)
f6_objs = [o for o in bpy.data.objects if o.type == "MESH" and o.data and len(o.data.polygons) > 0 and "Lookdev" not in o.name and "Studio_Floor" not in o.name]
f6_src_diag = _world_bbox_diag(f6_objs)
f6_src_parts = len(f6_objs)
f6_src_tris = sum(sum(max(0, len(p.vertices) - 2) for p in o.data.polygons) for o in f6_objs)
f6_blend = os.path.join(f6_dir, "flow6_airlock.blend")
bpy.ops.wm.save_as_mainfile(filepath=f6_blend)

f6_exp_dir = os.path.join(OUT_DIR, "flow6_exports")
bpy.ops.wm.open_mainfile(filepath=f6_blend)
rc_f6 = export3d_cli.main([
    f6_blend,
    "--name", "AirlockGate",
    "--engine", "all",
    "--lods",
    "--collision",
    "--pbr-parity",
    "--unit-scale", "meters",
    "--out", f6_exp_dir,
])
with open(os.path.join(f6_exp_dir, "AirlockGate_export3d_report.json"), encoding="utf-8") as fh:
    f6_report = json.load(fh)

# Re-import all 4 engines into fresh scenes!
rbx_dir = os.path.join(f6_exp_dir, "roblox")
gd_dir = os.path.join(f6_exp_dir, "godot4")
ue_dir = os.path.join(f6_exp_dir, "unreal5")
uni_dir = os.path.join(f6_exp_dir, "unity")

rbx_reimp = _inspect_reimported_scene(os.path.join(rbx_dir, "AirlockGate_LOD0.fbx"), ".fbx")
gd_reimp = _inspect_reimported_scene(os.path.join(gd_dir, "AirlockGate.glb"), ".glb")
ue_reimp = _inspect_reimported_scene(os.path.join(ue_dir, "AirlockGate.fbx"), ".fbx")
uni_reimp = _inspect_reimported_scene(os.path.join(uni_dir, "AirlockGate.fbx"), ".fbx")

# Inspect texture files & conventions
rbx_tex_sizes = {}
for k in ("ColorMap", "NormalMap", "RoughnessMap", "MetalnessMap"):
    p = os.path.join(rbx_dir, "textures", f"AirlockGate_{k}.png")
    if os.path.isfile(p):
        arr = _read_png_u8(p)
        rbx_tex_sizes[k] = [int(arr.shape[1]), int(arr.shape[0])]

# Verify UE5 DirectX -Y normal is exact green-channel flip of Godot +Y normal!
gd_nrm = _read_png_u8(os.path.join(gd_dir, "textures", "AirlockGate_normal.png"))
ue_nrm = _read_png_u8(os.path.join(ue_dir, "textures", "AirlockGate_normal_dx.png"))
dx_flip_exact = bool(np.array_equal(ue_nrm[..., 1], 255 - gd_nrm[..., 1]) and np.array_equal(ue_nrm[..., 0], gd_nrm[..., 0]))

with open(os.path.join(gd_dir, "AirlockGate.tres"), encoding="utf-8") as fh:
    gd_tres_text = fh.read()
with open(os.path.join(gd_dir, "AirlockGate.tscn"), encoding="utf-8") as fh:
    gd_tscn_text = fh.read()
with open(os.path.join(uni_dir, "AirlockGate.prefab"), encoding="utf-8") as fh:
    uni_prefab_text = fh.read()
with open(os.path.join(rbx_dir, "AirlockGate_SurfaceAppearance.json"), encoding="utf-8") as fh:
    rbx_sa = json.load(fh)

results["flow6"] = {
    "rc": int(rc_f6),
    "src_parts": int(f6_src_parts),
    "src_tris": int(f6_src_tris),
    "src_diag": round(f6_src_diag, 4),
    "pbr_parity": f6_report.get("pbr_parity"),
    "roblox": {
        "reimp": rbx_reimp,
        "scale_ratio": round(rbx_reimp["bbox_diag"] / max(f6_src_diag, 1e-6), 4),
        "tex_sizes": rbx_tex_sizes,
        "dual_uv_flattened": rbx_sa["surface_appearance"]["dual_uv_flattened"],
        "has_lod1_fbx": os.path.isfile(os.path.join(rbx_dir, "AirlockGate_LOD1.fbx")),
        "has_col_fbx": os.path.isfile(os.path.join(rbx_dir, "AirlockGate_collision.fbx")),
    },
    "godot4": {
        "reimp": gd_reimp,
        "has_res_double_slash": ("res://textures/" in gd_tres_text) and ("res://AirlockGate.glb" in gd_tscn_text),
        "has_bad_single_slash": ("res:/textures/" in gd_tres_text) or ("res:/AirlockGate" in gd_tscn_text),
        "has_orm": os.path.isfile(os.path.join(gd_dir, "textures", "AirlockGate_orm.png")),
    },
    "unreal5": {
        "reimp": ue_reimp,
        "scale_ratio": round(ue_reimp["bbox_diag"] / max(f6_src_diag, 1e-6), 2),
        "dx_flip_exact": dx_flip_exact,
        "has_orm": os.path.isfile(os.path.join(ue_dir, "textures", "AirlockGate_orm.png")),
    },
    "unity": {
        "reimp": uni_reimp,
        "scale_ratio": round(uni_reimp["bbox_diag"] / max(f6_src_diag, 1e-6), 4),
        "lodgroup_tiers": uni_prefab_text.count("screenRelativeHeight:"),
        "has_metallic_smoothness": os.path.isfile(os.path.join(uni_dir, "textures", "AirlockGate_metallic_smoothness.png")),
    },
}

# -----------------------------------------------------------------------
# (B) Flow 7b Rigged Bust & Cape -> export3d_cli --engine all -> re-import FBX & GLB
# -----------------------------------------------------------------------
f7b_dir = os.path.join(OUT_DIR, "flow7b")
os.makedirs(f7b_dir, exist_ok=True)
F7B.build_armored_bust_cape_rig(f7b_dir, render_panels=False, export_engines=False, run_parity=False)
# Remove hidden Aux/Master collections so saved .blend represents clean rigged hero bust
for cname in ("ArmoredBust_Master", "ArmoredBust_Aux"):
    c = bpy.data.collections.get(cname)
    if c is not None:
        for o in list(c.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        bpy.data.collections.remove(c)
f7b_blend = os.path.join(f7b_dir, "flow7b_bust.blend")
bpy.ops.wm.save_as_mainfile(filepath=f7b_blend)

f7b_exp_dir = os.path.join(OUT_DIR, "flow7b_exports")
bpy.ops.wm.open_mainfile(filepath=f7b_blend)
rc_f7b = export3d_cli.main([
    f7b_blend,
    "--name", "ArmoredBustCape",
    "--engine", "all",
    "--unit-scale", "meters",
    "--out", f7b_exp_dir,
])
with open(os.path.join(f7b_exp_dir, "unreal5", "ArmoredBustCape_ue5_manifest.json"), encoding="utf-8") as fh:
    f7b_ue_man = json.load(fh)

results["flow7b"] = {
    "rc": int(rc_f7b),
    "ue5_import_as_skeletal": bool(f7b_ue_man["mesh"]["import_settings"]["import_as_skeletal"]),
    "roblox": _inspect_reimported_scene(os.path.join(f7b_exp_dir, "roblox", "ArmoredBustCape_LOD0.fbx"), ".fbx"),
    "godot4": _inspect_reimported_scene(os.path.join(f7b_exp_dir, "godot4", "ArmoredBustCape.glb"), ".glb"),
    "unreal5": _inspect_reimported_scene(os.path.join(f7b_exp_dir, "unreal5", "ArmoredBustCape.fbx"), ".fbx"),
    "unity": _inspect_reimported_scene(os.path.join(f7b_exp_dir, "unity", "ArmoredBustCape.fbx"), ".fbx"),
}

# -----------------------------------------------------------------------
# (C) Roblox >10,000-Tri Single-Mesh Splitter Verification (12,800 tris -> <=10k parts)
# -----------------------------------------------------------------------
bpy.ops.wm.read_factory_settings(use_empty=True)
bm = bmesh.new()
bmesh.ops.create_grid(bm, x_segments=80, y_segments=80, size=1.0)
me = bpy.data.meshes.new("DensePlate")
bm.to_mesh(me)
bm.free()
me.uv_layers.new(name="UVMap")
dense_obj = bpy.data.objects.new("DensePlate", me)
bpy.context.scene.collection.objects.link(dense_obj)
dense_tris = sum(max(0, len(p.vertices) - 2) for p in dense_obj.data.polygons)
split_dir = os.path.join(OUT_DIR, "roblox_split")
split_res = roblox_emit.emit_roblox_asset(
    "DensePlate",
    [dense_obj],
    split_dir,
    source_unit_scale="meters",
    max_tris_per_mesh=10_000,
)
split_reimp = _inspect_reimported_scene(split_res["fbx_path"], ".fbx")
results["roblox_10k_split"] = {
    "src_tris": int(dense_tris),
    "ok": bool(split_res["ok"]),
    "reimp": split_reimp,
}

# -----------------------------------------------------------------------
# (D) Flow 2 Cine Rangefinder Saved .blend Cleanliness (Zero Lookdev_Studio_Floor leak)
# -----------------------------------------------------------------------
f2_dir = os.path.join(OUT_DIR, "flow2")
os.makedirs(f2_dir, exist_ok=True)
f2_res = F2.build_cine_rangefinder(out_dir=f2_dir, render_sheet_path=None, render_diag_path=None)
bpy.ops.wm.open_mainfile(filepath=f2_res["blend_path"])
lookdev_leaks = [o.name for o in bpy.data.objects if o.type == "MESH" and ("Lookdev" in o.name or "Studio_Floor" in o.name or o.get("rbx_lookdev_rig"))]
results["flow2_clean_blend"] = {
    "blend_exists": os.path.isfile(f2_res["blend_path"]),
    "lookdev_leaks": lookdev_leaks,
}

print("V6_ROUNDTRIP_RESULT " + json.dumps(results))
'''


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender 5.2 not found")
class TestV6EngineRoundTripBlender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="parallax_v6_rt_")
        driver = os.path.join(cls._tmpdir.name, "_v6_rt_driver.py")
        with open(driver, "w", encoding="utf-8") as fh:
            fh.write(_BLENDER_ROUNDTRIP_DRIVER)
        proc = subprocess.run(
            [
                BLENDER,
                "-b",
                "--factory-startup",
                "--python-exit-code",
                "2",
                "-P",
                driver,
                "--",
                ROOT,
                cls._tmpdir.name,
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
        )
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("V6_ROUNDTRIP_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Blender v6 round-trip driver failed (code {proc.returncode}):\n"
                f"STDOUT:\n{proc.stdout[-2500:]}\nSTDERR:\n{proc.stderr[-2500:]}"
            )
        cls.data = json.loads(line[len("V6_ROUNDTRIP_RESULT ") :])

    @classmethod
    def tearDownClass(cls):
        cls._tmpdir.cleanup()

    def test_flow6_dual_uv_airlock_all_4_engines_roundtrip(self):
        f6 = self.data["flow6"]
        self.assertEqual(f6["rc"], 0, f6)
        src_parts = f6["src_parts"]

        # 1. Roblox: flattened single-UV0, <=1024px SurfaceAppearance maps, studs scale (~3.571x), separated files
        rbx = f6["roblox"]
        self.assertTrue(rbx["dual_uv_flattened"])
        self.assertTrue(rbx["has_lod1_fbx"])
        self.assertTrue(rbx["has_col_fbx"])
        self.assertEqual(rbx["reimp"]["col_count"], 0)  # Collision NEVER mixed into LOD0 FBX!
        self.assertEqual(rbx["reimp"]["lod0_count"], src_parts)
        self.assertLessEqual(rbx["reimp"]["max_part_tris"], 10_000)
        self.assertLessEqual(rbx["reimp"]["max_uv_layers"], 1)
        self.assertAlmostEqual(rbx["scale_ratio"], 1000.0 / 280.0, delta=0.08)
        for k in ("ColorMap", "NormalMap", "RoughnessMap", "MetalnessMap"):
            self.assertIn(k, rbx["tex_sizes"], rbx["tex_sizes"])
            self.assertLessEqual(rbx["tex_sizes"][k][0], 1024)
            self.assertLessEqual(rbx["tex_sizes"][k][1], 1024)

        # 2. Godot 4: LOD0 preserved, valid res:// double slash, ORM PNG present
        gd = f6["godot4"]
        self.assertEqual(gd["reimp"]["lod0_count"], src_parts)
        self.assertGreater(gd["reimp"]["col_count"], 0)
        self.assertTrue(gd["has_res_double_slash"])
        self.assertFalse(gd["has_bad_single_slash"])
        self.assertTrue(gd["has_orm"])

        # 3. Unreal 5: LOD0 preserved, cm scale (~100x), UCX_ hulls, bit-exact -Y DirectX normal flip
        ue = f6["unreal5"]
        self.assertEqual(ue["reimp"]["lod0_count"], src_parts)
        self.assertGreater(ue["reimp"]["col_count"], 0)
        self.assertAlmostEqual(ue["scale_ratio"], 100.0, delta=1.5)
        self.assertTrue(ue["dx_flip_exact"])
        self.assertTrue(ue["has_orm"])

        # 4. Unity: LOD0 preserved, m scale (~1x), 4-tier LODGroup, MetallicSmoothness PNG
        uni = f6["unity"]
        self.assertEqual(uni["reimp"]["lod0_count"], src_parts)
        self.assertGreater(uni["reimp"]["col_count"], 0)
        self.assertAlmostEqual(uni["scale_ratio"], 1.0, delta=0.05)
        self.assertEqual(uni["lodgroup_tiers"], 4)
        self.assertTrue(uni["has_metallic_smoothness"])

        # 5. Real round-trip --pbr-parity (re-imported exported file vs original .blend)
        par = f6["pbr_parity"]
        self.assertIsNotNone(par)
        self.assertTrue(par["roundtrip_verified"])
        self.assertGreater(par["reimported_tris"], 0)
        self.assertIsNotNone(par["mean_ssim"])
        self.assertGreaterEqual(float(par["mean_ssim"]), 0.90, par)

    def test_flow7b_rigged_bust_cape_bones_and_weights_survive_all_4_engines(self):
        f7b = self.data["flow7b"]
        self.assertEqual(f7b["rc"], 0, f7b)
        self.assertTrue(f7b["ue5_import_as_skeletal"])
        for eng in ("roblox", "godot4", "unreal5", "unity"):
            r = f7b[eng]
            self.assertEqual(r["armature_count"], 1, f"{eng}: {r}")
            self.assertEqual(r["bone_count"], 9, f"{eng}: {r}")
            self.assertEqual(r["skinned_meshes"], 8, f"{eng}: {r}")
            self.assertLessEqual(r["max_influences"], 4, f"{eng}: {r}")
            self.assertLessEqual(r["max_norm_drift"], 1e-3, f"{eng}: {r}")

    def test_roblox_10k_tri_splitter_preserves_all_tris_under_cap(self):
        sp = self.data["roblox_10k_split"]
        self.assertTrue(sp["ok"])
        self.assertGreater(sp["src_tris"], 10_000)
        self.assertGreaterEqual(sp["reimp"]["mesh_count"], 2)
        self.assertLessEqual(sp["reimp"]["max_part_tris"], 10_000)
        self.assertEqual(sp["reimp"]["total_tris"], sp["src_tris"])

    def test_flow2_cine_rangefinder_has_no_lookdev_floor_leak(self):
        f2 = self.data["flow2_clean_blend"]
        self.assertTrue(f2["blend_exists"])
        self.assertEqual(f2["lookdev_leaks"], [])


if __name__ == "__main__":
    unittest.main()
