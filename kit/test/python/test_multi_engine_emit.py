"""Unit & Blender 5.2 end-to-end tests for kit/engines/ multi-engine emitters (Track C2)."""

import ast
import json
import os
import re
import sys
import tempfile
import unittest

import numpy as np

_KIT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_CORE_DIR = os.path.join(_KIT_DIR, "core")
_BLENDER_DIR = os.path.join(_KIT_DIR, "blender")
_ENGINES_DIR = os.path.join(_KIT_DIR, "engines")
for _p in (_KIT_DIR, _CORE_DIR, _BLENDER_DIR, _ENGINES_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import collision_build as cb  # noqa: E402
import export_profiles as ep  # noqa: E402
import engines  # noqa: E402
from engines import (  # noqa: E402
    deterministic_unity_guid,
    emit_asset,
    emit_godot4_asset,
    emit_unity_asset,
    emit_unreal5_asset,
    generate_godot_tres,
    generate_godot_tscn,
    generate_ue5_import_script,
    generate_ue5_manifest,
    generate_unity_material,
    generate_unity_meta,
    generate_unity_prefab,
    pack_unity_metallic_smoothness,
)
from godot_emit import _read_png_u8  # noqa: E402

try:
    import bpy  # type: ignore
except ImportError:
    bpy = None


def _make_synthetic_pbr_textures(size=32):
    """Build deterministic PBR maps with non-trivial spatial gradients for exact channel verification."""
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32) / float(max(size - 1, 1))

    albedo = np.zeros((size, size, 3), dtype=np.uint8)
    albedo[..., 0] = np.clip(np.rint(70 + 150 * xx), 0, 255).astype(np.uint8)
    albedo[..., 1] = np.clip(np.rint(90 + 120 * yy), 0, 255).astype(np.uint8)
    albedo[..., 2] = 160

    # OpenGL +Y tangent normal map with distinctive R/G/B slopes
    nx = (xx - 0.5) * 0.7
    ny = (yy - 0.5) * 0.7  # +Y OpenGL
    nz = np.sqrt(np.maximum(1.0 - nx * nx - ny * ny, 0.05))
    normal_gl = np.stack([nx * 0.5 + 0.5, ny * 0.5 + 0.5, nz * 0.5 + 0.5], axis=-1)
    normal_u8 = np.clip(np.rint(normal_gl * 255.0), 0, 255).astype(np.uint8)

    ao = np.clip(0.55 + 0.45 * (1.0 - np.hypot(xx - 0.5, yy - 0.5)), 0.0, 1.0).astype(np.float32)
    roughness = np.clip(0.15 + 0.75 * xx, 0.0, 1.0).astype(np.float32)
    metalness = np.where(yy > 0.5, 0.9, 0.1).astype(np.float32)

    return {
        "albedo": albedo,
        "normal": normal_u8,
        "ao": ao,
        "roughness": roughness,
        "metalness": metalness,
    }


def _parse_godot_text_sections(text):
    """Minimal strict parser verifying Godot 4 .tscn/.tres section headers & key=value lines."""
    sections = []
    cur = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            cur = {"header": line, "props": {}}
            sections.append(cur)
        else:
            if cur is None or "=" not in line:
                raise AssertionError(f"Invalid Godot resource line: {line!r}")
            k, v = line.split("=", 1)
            cur["props"][k.strip()] = v.strip()
    return sections


def _parse_unity_yaml_documents(text):
    """Minimal strict parser verifying Unity YAML %YAML header and '--- !u!<class> &<id>' docs."""
    lines = text.splitlines()
    if len(lines) < 3 or lines[0].strip() != "%YAML 1.1" or not lines[1].strip().startswith("%TAG !u!"):
        raise AssertionError("Missing Unity YAML header")
    docs = []
    cur = None
    for line in lines[2:]:
        if line.startswith("--- !u!"):
            m = re.match(r"^--- !u!(\d+) &(\d+)$", line.strip())
            if not m:
                raise AssertionError(f"Malformed Unity YAML doc separator: {line!r}")
            cur = {"class_id": int(m.group(1)), "file_id": int(m.group(2)), "body": []}
            docs.append(cur)
        elif cur is not None:
            cur["body"].append(line)
    if not docs:
        raise AssertionError("Unity YAML contained zero documents")
    return docs


class TestMultiEnginePurePython(unittest.TestCase):
    def test_godot4_pure_python_emit_and_parsers(self):
        tex = _make_synthetic_pbr_textures(32)
        with tempfile.TemporaryDirectory() as tmp:
            res = emit_godot4_asset(
                "MechBracket",
                mesh_objs=["LOD0"],
                out_dir=tmp,
                textures=tex,
                lod_objs=["L0", "L1", "L2"],
                collision_objs=["C0", "C1"],
                export_glb=False,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["engine"], "godot4")
            self.assertEqual(res["normal_y"], "+Y")
            self.assertEqual(
                res["lod_names"],
                [ep.format_lod_name("MechBracket", i, "godot4") for i in range(3)],
            )
            self.assertEqual(
                res["collision_names"],
                [ep.format_collision_name("MechBracket", i, "godot4", single=False) for i in range(2)],
            )
            self.assertTrue(all(c.endswith("-col") for c in res["collision_names"]))

            # Verify .tres parses cleanly and maps ORM channels (R=0 AO, G=1 Rough, B=2 Metal)
            with open(res["tres_path"], "r", encoding="utf-8") as f:
                tres_text = f.read()
            tres_sec = _parse_godot_text_sections(tres_text)
            self.assertTrue(tres_sec[0]["header"].startswith('[gd_resource type="StandardMaterial3D"'))
            res_block = [s for s in tres_sec if s["header"] == "[resource]"][0]
            self.assertEqual(res_block["props"]["ao_texture_channel"], "0")
            self.assertEqual(res_block["props"]["roughness_texture_channel"], "1")
            self.assertEqual(res_block["props"]["metallic_texture_channel"], "2")
            self.assertEqual(res_block["props"]["normal_enabled"], "true")

            # Verify .tscn parses cleanly with LOD MeshInstance3D + StaticBody3D/CollisionShape3D
            with open(res["tscn_path"], "r", encoding="utf-8") as f:
                tscn_text = f.read()
            tscn_sec = _parse_godot_text_sections(tscn_text)
            self.assertTrue(tscn_sec[0]["header"].startswith("[gd_scene "))
            lod_nodes = [s for s in tscn_sec if 'type="MeshInstance3D"' in s["header"]]
            col_nodes = [s for s in tscn_sec if 'type="CollisionShape3D"' in s["header"]]
            self.assertEqual(len(lod_nodes), 3)
            self.assertEqual(len(col_nodes), 2)
            self.assertIn("visibility_range_begin", lod_nodes[0]["props"])
            self.assertIn("visibility_range_end", lod_nodes[2]["props"])

            # Verify exact pixel-level ORM & +Y normal output
            orm_disk = _read_png_u8(res["textures"]["orm"])
            expected_orm = ep.pack_orm_channels(
                tex["ao"], tex["roughness"], tex["metalness"], profile="godot4", as_uint8=True
            )
            self.assertTrue(np.array_equal(orm_disk, expected_orm))

            norm_disk = _read_png_u8(res["textures"]["normal"])
            self.assertTrue(np.array_equal(norm_disk, tex["normal"]))

    def test_unreal5_pure_python_emit_directx_normal_and_scripts(self):
        tex = _make_synthetic_pbr_textures(32)
        with tempfile.TemporaryDirectory() as tmp:
            res = emit_unreal5_asset(
                "MechBracket",
                mesh_objs=["LOD0"],
                out_dir=tmp,
                textures=tex,
                lod_objs=["L0", "L1", "L2"],
                collision_objs=["C0", "C1"],
                export_fbx=False,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["engine"], "unreal5")
            self.assertEqual(res["normal_y"], "-Y")
            self.assertAlmostEqual(res["scale_factor"], 100.0, places=5)
            self.assertEqual(
                res["lod_names"],
                [ep.format_lod_name("MechBracket", i, "unreal5") for i in range(3)],
            )
            self.assertEqual(
                res["collision_names"],
                [ep.format_collision_name("MechBracket", i, "unreal5") for i in range(2)],
            )
            self.assertEqual(res["collision_names"], ["UCX_MechBracket_01", "UCX_MechBracket_02"])

            # Verify DirectX -Y green-channel flip is mathematically exact (G_dx == 255 - G_gl)
            norm_dx = _read_png_u8(res["textures"]["normal"])
            self.assertTrue(np.array_equal(norm_dx[..., 0], tex["normal"][..., 0]))
            self.assertTrue(np.array_equal(norm_dx[..., 1], 255 - tex["normal"][..., 1]))
            self.assertTrue(np.array_equal(norm_dx[..., 2], tex["normal"][..., 2]))

            # Verify ORM packing exactness
            orm_disk = _read_png_u8(res["textures"]["orm"])
            expected_orm = ep.pack_orm_channels(
                tex["ao"], tex["roughness"], tex["metalness"], profile="unreal5", as_uint8=True
            )
            self.assertTrue(np.array_equal(orm_disk, expected_orm))

            # Verify manifest JSON parses cleanly
            with open(res["manifest_path"], "r", encoding="utf-8") as f:
                manifest = json.load(f)
            self.assertEqual(manifest["engine"], "unreal5")
            self.assertEqual(manifest["units"]["unit_scale"], "cm")
            self.assertEqual(manifest["collision"]["hulls"], ["UCX_MechBracket_01", "UCX_MechBracket_02"])
            self.assertEqual(len(manifest["mesh"]["lods"]), 3)
            self.assertEqual(manifest["material"]["textures"]["normal"]["normal_y"], "-Y")

            # Verify UE5 Python import script is syntactically valid Python
            with open(res["import_script_path"], "r", encoding="utf-8") as f:
                py_src = f.read()
            tree = ast.parse(py_src)
            fn_names = [n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]
            self.assertIn("import_parallax_asset", fn_names)

    def test_unity_pure_python_emit_metallic_smoothness_yaml_and_guids(self):
        tex = _make_synthetic_pbr_textures(32)
        with tempfile.TemporaryDirectory() as tmp:
            res = emit_unity_asset(
                "MechBracket",
                mesh_objs=["LOD0"],
                out_dir=tmp,
                textures=tex,
                lod_objs=["L0", "L1", "L2"],
                collision_objs=["C0", "C1"],
                export_fbx=False,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["engine"], "unity")
            self.assertEqual(res["normal_y"], "+Y")
            self.assertAlmostEqual(res["scale_factor"], 1.0, places=5)
            self.assertEqual(
                res["lod_names"],
                [ep.format_lod_name("MechBracket", i, "unity") for i in range(3)],
            )
            self.assertEqual(
                res["collision_names"],
                [ep.format_collision_name("MechBracket", i, "unity", single=False) for i in range(2)],
            )

            # Verify exact Unity MetallicSmoothness RGBA: R=Metalness, G=0, B=0, A=1-Roughness
            ms_disk = _read_png_u8(res["textures"]["metallic_smoothness"])
            self.assertEqual(ms_disk.shape, (32, 32, 4))
            expected_r = np.clip(np.rint(tex["metalness"] * 255.0), 0, 255).astype(np.uint8)
            expected_a = np.clip(np.rint((1.0 - tex["roughness"]) * 255.0), 0, 255).astype(np.uint8)
            self.assertTrue(np.array_equal(ms_disk[..., 0], expected_r))
            self.assertTrue(np.all(ms_disk[..., 1] == 0))
            self.assertTrue(np.all(ms_disk[..., 2] == 0))
            self.assertTrue(np.array_equal(ms_disk[..., 3], expected_a))

            # Verify OpenGL +Y normals preserved
            norm_disk = _read_png_u8(res["textures"]["normal"])
            self.assertTrue(np.array_equal(norm_disk, tex["normal"]))

            # Verify HDRP MaskMap helper too (R=Metal, G=AO, B=255, A=Smoothness)
            hdrp_mask = pack_unity_metallic_smoothness(
                tex["roughness"], tex["metalness"], tex["ao"], pipeline="hdrp", as_uint8=True
            )
            self.assertTrue(np.all(hdrp_mask[..., 2] == 255))
            self.assertTrue(np.array_equal(hdrp_mask[..., 3], expected_a))

            # Verify .mat and .prefab parse cleanly as Unity YAML with LODGroup (205) + MeshCollider (64)
            with open(res["material_path"], "r", encoding="utf-8") as f:
                mat_docs = _parse_unity_yaml_documents(f.read())
            self.assertEqual(mat_docs[0]["class_id"], 21)

            with open(res["prefab_path"], "r", encoding="utf-8") as f:
                prefab_text = f.read()
            prefab_docs = _parse_unity_yaml_documents(prefab_text)
            class_ids = [d["class_id"] for d in prefab_docs]
            self.assertIn(205, class_ids)  # LODGroup
            self.assertEqual(class_ids.count(64), 2)  # 2 MeshColliders
            self.assertEqual(class_ids.count(23), 3)  # 3 MeshRenderers (LOD0..2)
            self.assertIn(res["model_guid"], prefab_text)
            self.assertIn(res["material_guid"], prefab_text)

            # Verify deterministic GUID .meta sidecars exist and match
            self.assertGreaterEqual(len(res["meta_paths"]), 5)
            for rel, mpath in res["meta_paths"].items():
                self.assertTrue(os.path.isfile(mpath))
                with open(mpath, "r", encoding="utf-8") as mf:
                    mtxt = mf.read()
                expected_guid = deterministic_unity_guid(rel)
                self.assertIn(f"guid: {expected_guid}", mtxt)

    def test_unified_emit_asset_all_and_aliases(self):
        tex = _make_synthetic_pbr_textures(16)
        with tempfile.TemporaryDirectory() as tmp:
            all_res = emit_asset(
                "all",
                "HeroProp",
                mesh_objs=["LOD0"],
                out_dir=tmp,
                textures=tex,
                lod_objs=["L0", "L1"],
                collision_objs=["C0"],
                export_glb=False,
                export_fbx=False,
            )
            self.assertTrue(all_res["ok"])
            self.assertEqual(set(all_res["results"].keys()), {"godot4", "unreal5", "unity"})
            self.assertEqual(all_res["results"]["godot4"]["collision_names"], ["HeroProp-col"])
            self.assertEqual(all_res["results"]["unreal5"]["collision_names"], ["UCX_HeroProp_01"])
            self.assertEqual(all_res["results"]["unity"]["collision_names"], ["HeroProp_Col"])

            # Verify engine alias dispatch
            ue_alias = emit_asset("ue5", "AliasProp", ["LOD0"], os.path.join(tmp, "ue_alias"), export_fbx=False)
            self.assertEqual(ue_alias["engine"], "unreal5")
            gd_alias = emit_asset("godot", "AliasProp", ["LOD0"], os.path.join(tmp, "gd_alias"), export_glb=False)
            self.assertEqual(gd_alias["engine"], "godot4")


def _make_blender_l_bracket_asset(name="MechBracket"):
    """Create a beveled mechanical concave L-bracket master + LOD1/LOD2 + collision hulls in Blender."""
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete()

    # Concave L-bracket prism (meters scale)
    poly_xy = [
        (0.0, 0.0),
        (1.4, 0.0),
        (1.4, 0.38),
        (0.38, 0.38),
        (0.38, 1.2),
        (0.0, 1.2),
    ]
    n = len(poly_xy)
    depth = 0.45
    verts = [(x, y, 0.0) for x, y in poly_xy] + [(x, y, depth) for x, y in poly_xy]
    tris = [
        (0, 2, 1), (0, 3, 2), (0, 4, 3), (0, 5, 4),
        (n + 0, n + 1, n + 2), (n + 0, n + 2, n + 3), (n + 0, n + 3, n + 4), (n + 0, n + 4, n + 5),
    ]
    for k in range(n):
        kn = (k + 1) % n
        tris.append((k, kn, n + kn))
        tris.append((k, n + kn, n + k))

    def _build_lod_obj(obj_name, subsurf_levels=0, bevel_segments=0):
        me = bpy.data.meshes.new(obj_name)
        me.from_pydata(verts, [], tris)
        me.update()
        obj = bpy.data.objects.new(obj_name, me)
        bpy.context.scene.collection.objects.link(obj)
        if bevel_segments > 0:
            bev = obj.modifiers.new("Bevel", "BEVEL")
            bev.width = 0.025
            bev.segments = bevel_segments
        if subsurf_levels > 0:
            sub = obj.modifiers.new("Subd", "SUBSURF")
            sub.subdivision_type = "SIMPLE"
            sub.levels = subsurf_levels
            sub.render_levels = subsurf_levels
        deps = bpy.context.evaluated_depsgraph_get()
        eval_obj = obj.evaluated_get(deps)
        baked_me = bpy.data.meshes.new_from_object(eval_obj)
        baked_me.name = obj_name
        obj.modifiers.clear()
        old_me = obj.data
        obj.data = baked_me
        bpy.data.meshes.remove(old_me)
        return obj

    lod0 = _build_lod_obj(f"{name}_Master_LOD0", subsurf_levels=2, bevel_segments=2)
    lod1 = _build_lod_obj(f"{name}_Master_LOD1", subsurf_levels=1, bevel_segments=1)
    lod2 = _build_lod_obj(f"{name}_Master_LOD2", subsurf_levels=0, bevel_segments=0)

    col_res = cb.build_collision_hulls(lod2, profile="unreal5", max_hulls=6, use_coacd=False)
    return lod0, [lod0, lod1, lod2], col_res["collider_objects"]


@unittest.skipIf(bpy is None, "Blender bpy not available")
class TestMultiEngineBlenderEndToEnd(unittest.TestCase):
    def test_single_master_asset_exports_to_godot4_unreal5_and_unity(self):
        lod0, lod_objs, col_objs = _make_blender_l_bracket_asset("MechBracket")
        self.assertGreaterEqual(len(col_objs), 2)
        tex = _make_synthetic_pbr_textures(64)

        with tempfile.TemporaryDirectory() as tmp:
            res = emit_asset(
                "all",
                "MechBracket",
                mesh_objs=lod0,
                out_dir=tmp,
                textures=tex,
                lod_objs=lod_objs,
                collision_objs=col_objs,
                source_unit_scale="meters",
                source_normal_y="+Y",
            )
            self.assertTrue(res["ok"])

            # 1. Godot 4: non-empty .glb + .tscn + .tres + ORM + OpenGL +Y normal
            gd = res["results"]["godot4"]
            self.assertTrue(gd["glb_path"] and os.path.isfile(gd["glb_path"]))
            self.assertGreater(os.path.getsize(gd["glb_path"]), 512)
            self.assertTrue(os.path.isfile(gd["tscn_path"]))
            self.assertTrue(os.path.isfile(gd["tres_path"]))
            self.assertEqual(gd["lod_names"], ["MechBracket_LOD0", "MechBracket_LOD1", "MechBracket_LOD2"])
            self.assertTrue(all(n.endswith("-col") for n in gd["collision_names"]))

            # 2. Unreal 5: non-empty cm .fbx + DirectX -Y normal + ORM + manifest + import script
            ue = res["results"]["unreal5"]
            self.assertTrue(ue["fbx_path"] and os.path.isfile(ue["fbx_path"]))
            self.assertGreater(os.path.getsize(ue["fbx_path"]), 512)
            self.assertAlmostEqual(ue["scale_factor"], 100.0, places=5)
            self.assertTrue(all(n.startswith("UCX_MechBracket_") for n in ue["collision_names"]))
            norm_dx = _read_png_u8(ue["textures"]["normal"])
            self.assertTrue(np.array_equal(norm_dx[..., 1], 255 - tex["normal"][..., 1]))
            with open(ue["manifest_path"], "r", encoding="utf-8") as f:
                ue_manifest = json.load(f)
            self.assertEqual(ue_manifest["mesh"]["fbx_file"], "MechBracket.fbx")
            with open(ue["import_script_path"], "r", encoding="utf-8") as f:
                ast.parse(f.read())

            # 3. Unity: non-empty m .fbx + MetallicSmoothness + .prefab + .mat + .meta sidecars
            uni = res["results"]["unity"]
            self.assertTrue(uni["fbx_path"] and os.path.isfile(uni["fbx_path"]))
            self.assertGreater(os.path.getsize(uni["fbx_path"]), 512)
            self.assertAlmostEqual(uni["scale_factor"], 1.0, places=5)
            self.assertTrue(all("_Col_" in n for n in uni["collision_names"]))
            ms = _read_png_u8(uni["textures"]["metallic_smoothness"])
            self.assertEqual(ms.shape, (64, 64, 4))
            self.assertTrue(np.all(ms[..., 1] == 0))
            self.assertTrue(np.all(ms[..., 2] == 0))
            with open(uni["prefab_path"], "r", encoding="utf-8") as f:
                docs = _parse_unity_yaml_documents(f.read())
            self.assertIn(205, [d["class_id"] for d in docs])
            self.assertIn(64, [d["class_id"] for d in docs])

            # 4. Verify master Blender scene objects were NOT mutated or renamed!
            self.assertEqual(lod0.name, "MechBracket_Master_LOD0")


if __name__ == "__main__":
    if bpy is not None:
        res = unittest.main(argv=[sys.argv[0], "-v"], exit=False)
        sys.exit(0 if res.result.wasSuccessful() else 1)
    unittest.main()
