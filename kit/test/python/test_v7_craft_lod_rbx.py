"""test_v7_craft_lod_rbx.py — Parallax 3D v7.0 Pillar 5 & Branch A (.rbxmx) Test Suite.

Covers all 5 v7.0 deliverables on Tier 0-1 CPU (pure-Python + headless Blender 5.2):
  1. `rbx_detail_craft`: `build_articulated_link_chain` (3-piece oyster watch links +
     cylindrical pivot pins, 100% quads, topo_audit PASS) and `build_perforated_ribbon_strip`
     (supple 16mm catenary film/belt strip, clean quad UVs, optional physical sprockets).
  2. `lod_chain`: `LOD0 dist=0 -> 0.0` precision fix (`dev <= 1e-5 -> 0.0` & `ratio >= 0.9999 -> err_px = 0.0`).
  3. `craft_audit`: `PROFILE_WEIGHTS["rig_fixture"]` fair weighting + honest `fallback_mode="part_graph"`
     scoring (`<= 64.0` C vs generic box collapse `<= 54.0` D).
  4. `export3d_cli`: specular-aware `--pbr-parity` diagnostics computing BOTH raw `DE95` and
     Reinhard/AgX tone-mapped `DE95_tonemapped` alongside `SSIM` (`SSIM >= 0.94` and
     `DE95 <= 6.0` OR `DE95_tonemapped <= 5.5`).
  5. `roblox_emit` (Branch A): One-Click Roblox Studio XML `.rbxmx` (`<roblox version="4">`)
     emitter with `Model`, `MeshPart` (studs `Size`, `CFrame`, `CollisionFidelity=3`),
     child `SurfaceAppearance` (`ColorMap`, `NormalMap`, `RoughnessMap`, `MetalnessMap`,
     `AlphaMode=Overlay`), and `Motor6D`/`Attachment` rig nodes, plus manifest `"rbxmx_path"`.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
KIT_DIR = os.path.join(ROOT, "kit")
BLENDER_DIR = os.path.join(KIT_DIR, "blender")
CORE_DIR = os.path.join(KIT_DIR, "core")
ENGINES_DIR = os.path.join(KIT_DIR, "engines")
TOOLS_DIR = os.path.join(KIT_DIR, "tools")

for _p in (KIT_DIR, BLENDER_DIR, CORE_DIR, ENGINES_DIR, TOOLS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import craft_audit as CA  # noqa: E402
import export3d_cli as E3D  # noqa: E402
import lod_chain as LC  # noqa: E402
import rbx_detail_craft as RDC  # noqa: E402
import roblox_emit as RBX  # noqa: E402
from blender_path import find_blender  # noqa: E402

BLENDER = find_blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


def _wrist_arc_mm(radius_mm: float = 34.0, n_pts: int = 9) -> list[tuple[float, float, float]]:
    """Curved 120-degree watch-strap arc in XZ plane (mm)."""
    pts = []
    for i in range(n_pts):
        ang = math.radians(-60.0 + 120.0 * i / (n_pts - 1))
        pts.append((radius_mm * math.sin(ang), 0.0, radius_mm * math.cos(ang)))
    return pts


def _catenary_film_mm(span_mm: float = 110.0, sag_mm: float = 22.0, n_pts: int = 9) -> list[tuple[float, float, float]]:
    """Supple hanging catenary curve for a 16mm celluloid film loop (mm)."""
    pts = []
    for i in range(n_pts):
        t = -1.0 + 2.0 * i / (n_pts - 1)
        x = 0.5 * span_mm * t
        z = sag_mm * (math.cosh(t * 1.15) - 1.0) / (math.cosh(1.15) - 1.0)
        pts.append((x, 0.0, z))
    return pts


def _make_256_pbr_maps() -> dict[str, np.ndarray]:
    sz = 128
    yy, xx = np.mgrid[0:sz, 0:sz].astype(np.float32) / float(sz - 1)
    albedo = np.stack(
        [
            np.clip(np.rint(70 + 120 * xx), 0, 255),
            np.clip(np.rint(85 + 90 * yy), 0, 255),
            np.full((sz, sz), 110),
        ],
        axis=-1,
    ).astype(np.uint8)
    nrm = np.full((sz, sz, 3), (128, 128, 255), dtype=np.uint8)
    rough = np.clip(np.rint((0.25 + 0.5 * xx) * 255.0), 0, 255).astype(np.uint8)
    metal = np.full((sz, sz), 200, dtype=np.uint8)
    return {"albedo": albedo, "normal": nrm, "roughness": rough, "metalness": metal}


class TestV7CraftLodRbxPurePython(unittest.TestCase):
    """Fast pure-Python tests for all 5 v7.0 Pillar 5 & Branch A features (zero Blender required)."""

    def test_detail_craft_link_chain_and_ribbon_planners(self):
        self.assertIn("build_articulated_link_chain", RDC.DETAIL_OPERATORS)
        self.assertIn("build_perforated_ribbon_strip", RDC.DETAIL_OPERATORS)

        arc = _wrist_arc_mm()
        plan = RDC.plan_link_chain(
            arc,
            link_w_mm=20.0,
            link_t_mm=3.4,
            link_pitch_mm=10.5,
            bevel_mm=0.55,
            style="oyster_3piece",
        )
        self.assertEqual(plan["style"], "oyster_3piece")
        self.assertEqual(plan["piece_count_per_link"], 3)
        self.assertGreaterEqual(plan["link_count"], 6)
        self.assertEqual(plan["pivot_pin_count"], plan["link_count"] - 1)

        # Parallel-transport frames must be right-handed & orthonormal everywhere
        for i in range(len(plan["stations_mm"])):
            t = plan["tangents"][i]
            b = plan["binormals"][i]
            n = plan["normals"][i]
            self.assertAlmostEqual(float(np.linalg.norm(t)), 1.0, places=5)
            self.assertAlmostEqual(float(np.linalg.norm(b)), 1.0, places=5)
            self.assertAlmostEqual(float(np.linalg.norm(n)), 1.0, places=5)
            self.assertAlmostEqual(float(np.dot(t, b)), 0.0, places=5)
            self.assertAlmostEqual(float(np.dot(np.cross(t, b), n)), 1.0, places=5)

        cat = _catenary_film_mm()
        rplan = RDC.plan_ribbon_strip(cat, width_mm=16.0, thickness_mm=0.18, sprocket_pitch_mm=7.62)
        self.assertGreaterEqual(rplan["quad_segments"], 16)
        self.assertGreaterEqual(rplan["sprocket_count"], 12)
        self.assertEqual(rplan["width_mm"], 16.0)
        self.assertEqual(rplan["thickness_mm"], 0.18)

    def test_lod0_dist_zero_precision_fix(self):
        # Zero and floating-point BVH noise <= 1e-5 mm at dist=0 must return 0.0 (never Infinity)
        self.assertEqual(LC.screen_error_px(0.0, 0.0), 0.0)
        self.assertEqual(LC.screen_error_px(1e-7, 0.0), 0.0)
        self.assertEqual(LC.screen_error_px(1e-5, 0.0), 0.0)
        # Real geometric deviation (> 1e-5 mm) at dist=0 must still flag Infinity
        self.assertTrue(math.isinf(LC.screen_error_px(0.5, 0.0)))

    def test_rig_fixture_profile_and_part_graph_honest_scoring(self):
        rf = CA.PROFILE_WEIGHTS["rig_fixture"]
        self.assertEqual(
            rf,
            {
                "wireframe_rhythm": 0.35,
                "bevel_hierarchy": 0.05,
                "junction_craft": 0.25,
                "surface_storytelling": 0.25,
                "silhouette_massing": 0.10,
            },
        )
        # Verify strict hardsurface & organic gates were NOT weakened
        self.assertEqual(CA.PROFILE_WEIGHTS["hardsurface"]["bevel_hierarchy"], 0.25)
        self.assertEqual(CA.PROFILE_WEIGHTS["organic"]["wireframe_rhythm"], 0.35)

        # part_graph OOD fallback recognized & capped <= 64.0 (C), distinct from generic box <= 54.0 (D)
        pg = CA.audit_archetype_coherence(
            "part_graph",
            prompt_text="ethereal clockwork coral astrolabe",
            fallback_mode="part_graph",
        )
        self.assertFalse(pg["coherent"])
        self.assertTrue(pg["part_graph_fallback"])
        self.assertFalse(pg["fallback_collapsed"])
        self.assertEqual(pg["fallback_mode"], "part_graph")
        self.assertLessEqual(pg["score"], 64.0)

        box = CA.audit_archetype_coherence("mechanical_prop", prompt_text="medieval broadsword")
        self.assertTrue(box["fallback_collapsed"])
        self.assertFalse(box["part_graph_fallback"])
        self.assertLessEqual(box["score"], 30.0)

    def test_pbr_parity_specular_aware_tonemapped_de95(self):
        # Build a realistic lit metallic foreground (128x128 RGBA) with a crisp metallic body
        # and a narrow 8% bright bevel specular glint band.
        h, w = 128, 128
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32) / float(h - 1)
        fg = (xx >= 0.12) & (xx <= 0.88) & (yy >= 0.12) & (yy <= 0.88)

        master = np.zeros((h, w, 4), dtype=np.float32)
        game = np.zeros((h, w, 4), dtype=np.float32)

        # Smooth shaded metallic base (identical diffuse + subtle gradient)
        base_r = 0.26 + 0.12 * xx + 0.06 * np.sin(yy * math.pi)
        base_g = 0.28 + 0.11 * xx + 0.05 * np.sin(yy * math.pi)
        base_b = 0.31 + 0.10 * xx + 0.05 * np.sin(yy * math.pi)
        for img in (master, game):
            img[fg, 0] = base_r[fg]
            img[fg, 1] = base_g[fg]
            img[fg, 2] = base_b[fg]
            img[fg, 3] = 1.0

        # Narrow bevel specular glint covering ~7% of foreground pixels:
        # Live Bevel modifier catches a slightly brighter specular peak (0.98) vs exported baked normal (0.76)
        glint = fg & (np.abs(xx - 0.30) < 0.028)
        master[glint, :3] = (0.98, 0.96, 0.94)
        game[glint, :3] = (0.76, 0.75, 0.74)

        res_glint = E3D.evaluate_specular_aware_parity(master, game)
        self.assertGreaterEqual(res_glint["ssim"], 0.94, res_glint)
        self.assertGreater(res_glint["DE95"], 6.0, f"Expected raw DE95 > 6.0 on specular glint: {res_glint}")
        self.assertLessEqual(res_glint["DE95_tonemapped"], 5.5, res_glint)
        self.assertFalse(res_glint["pass_raw"])
        self.assertTrue(res_glint["pass_tonemapped"])
        self.assertTrue(res_glint["specular_glint_rescued"])
        self.assertTrue(res_glint["pass"])

        # Real diffuse albedo / roughness regression MUST still FAIL both raw and tone-mapped!
        wrong_diffuse = master.copy()
        wrong_diffuse[fg, 0] = np.clip(master[fg, 0] + 0.16, 0.0, 1.0)
        wrong_diffuse[fg, 2] = np.clip(master[fg, 2] - 0.12, 0.0, 1.0)
        res_bad = E3D.evaluate_specular_aware_parity(master, wrong_diffuse)
        self.assertGreater(res_bad["DE95"], 6.0)
        self.assertGreater(res_bad["DE95_tonemapped"], 5.5)
        self.assertFalse(res_bad["pass"])

        # Exact match passes both raw and tone-mapped
        res_same = E3D.evaluate_specular_aware_parity(master, master.copy())
        self.assertAlmostEqual(res_same["ssim"], 1.0, places=5)
        self.assertEqual(res_same["DE95"], 0.0)
        self.assertEqual(res_same["DE95_tonemapped"], 0.0)
        self.assertTrue(res_same["pass_raw"])
        self.assertTrue(res_same["pass"])

    def test_roblox_rbxmx_xml_schema_static_and_rigged_and_manifest(self):
        with tempfile.TemporaryDirectory(prefix="rbxmx_test_") as tmp:
            parts_meta = [
                {
                    "name": "WatchCase",
                    "tris": 2400,
                    "size_studs": [0.16, 0.05, 0.18],
                    "center_studs": [0.0, 0.025, 0.0],
                },
                {
                    "name": "OysterBracelet",
                    "tris": 3800,
                    "size_studs": [0.22, 0.18, 0.07],
                    "center_studs": [0.0, -0.09, 0.0],
                },
            ]
            tex_map = {
                "ColorMap": "textures/Chronograph_ColorMap.png",
                "NormalMap": "textures/Chronograph_NormalMap.png",
                "RoughnessMap": "textures/Chronograph_RoughnessMap.png",
                "MetalnessMap": "textures/Chronograph_MetalnessMap.png",
            }
            bones = [
                {"name": "Root", "parent": None, "head_studs": [0.0, 0.0, 0.0], "tail_studs": [0.0, 0.1, 0.0]},
                {"name": "Clasp", "parent": "Root", "head_studs": [0.0, -0.15, 0.0], "tail_studs": [0.0, -0.2, 0.0]},
            ]

            rbxmx_path = RBX.emit_roblox_rbxmx(
                "Chronograph",
                parts_meta,
                tex_map,
                tmp,
                bones=bones,
            )
            self.assertTrue(os.path.isfile(rbxmx_path))
            self.assertTrue(rbxmx_path.endswith("Chronograph.rbxmx"))

            # Parse with ElementTree -> proves XML well-formedness & validates Roblox schema!
            tree = ET.parse(rbxmx_path)
            root = tree.getroot()
            self.assertEqual(root.tag, "roblox")
            self.assertEqual(root.attrib.get("version"), "4")

            models = [el for el in root.findall("Item") if el.attrib.get("class") == "Model"]
            self.assertEqual(len(models), 1)
            model = models[0]
            model_name = model.find("./Properties/string[@name='Name']")
            self.assertIsNotNone(model_name)
            self.assertEqual(model_name.text, "Chronograph")

            meshparts = [el for el in model.findall("Item") if el.attrib.get("class") == "MeshPart"]
            self.assertEqual(len(meshparts), 2)
            part_refs = {mp.attrib["referent"] for mp in meshparts}
            primary_ref = model.find("./Properties/Ref[@name='PrimaryPart']").text
            self.assertIn(primary_ref, part_refs)

            # Validate MeshPart studs Size, CFrame, CollisionFidelity=3 (PreciseConvexDecomposition), SurfaceAppearance
            for mp, meta in zip(meshparts, parts_meta):
                props = mp.find("Properties")
                self.assertEqual(props.find("string[@name='Name']").text, meta["name"])
                sz = props.find("Vector3[@name='Size']")
                self.assertAlmostEqual(float(sz.find("X").text), meta["size_studs"][0], places=4)
                self.assertAlmostEqual(float(sz.find("Y").text), meta["size_studs"][1], places=4)
                self.assertAlmostEqual(float(sz.find("Z").text), meta["size_studs"][2], places=4)
                cf = props.find("CoordinateFrame[@name='CFrame']")
                self.assertAlmostEqual(float(cf.find("Y").text), meta["center_studs"][1], places=4)
                # Enum.CollisionFidelity.PreciseConvexDecomposition == 3
                self.assertEqual(props.find("token[@name='CollisionFidelity']").text, "3")

                sas = [el for el in mp.findall("Item") if el.attrib.get("class") == "SurfaceAppearance"]
                self.assertEqual(len(sas), 1)
                sa_props = sas[0].find("Properties")
                # Enum.AlphaMode.Overlay == 0
                self.assertEqual(sa_props.find("token[@name='AlphaMode']").text, "0")
                for map_k, map_url in tex_map.items():
                    url_el = sa_props.find(f"Content[@name='{map_k}']/url")
                    self.assertIsNotNone(url_el, f"Missing {map_k}")
                    self.assertEqual(url_el.text, map_url)

            # Validate Attachment & Motor6D rig nodes
            atts = model.findall(".//Item[@class='Attachment']")
            motors = model.findall(".//Item[@class='Motor6D']")
            self.assertEqual(len(atts), 2)
            self.assertEqual(len(motors), 2)
            for m6d in motors:
                mp_p = m6d.find("Properties")
                self.assertIn(mp_p.find("Ref[@name='Part0']").text, part_refs)
                self.assertIn(mp_p.find("Ref[@name='Part1']").text, part_refs)
                self.assertIsNotNone(mp_p.find("CoordinateFrame[@name='C0']"))
                self.assertIsNotNone(mp_p.find("CoordinateFrame[@name='C1']"))
                self.assertEqual(mp_p.find("bool[@name='Enabled']").text, "true")

            # Verify automatic emission inside emit_roblox(...) + "rbxmx_path" in manifest!
            auto_dir = os.path.join(tmp, "auto_emit")
            res = RBX.emit_roblox(
                "CineCamera",
                mesh_objs=["CameraBody", "LensBarrel"],
                out_dir=auto_dir,
                textures=_make_256_pbr_maps(),
                source_unit_scale="meters",
                export_fbx=False,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(os.path.isfile(res["rbxmx_path"]))
            self.assertIn(res["rbxmx_path"], res["files"])
            with open(res["manifest_path"], encoding="utf-8") as fh:
                man = json.load(fh)
            self.assertEqual(man["rbxmx_path"], "CineCamera.rbxmx")
            self.assertEqual(man["files"]["rbxmx_path"], "CineCamera.rbxmx")
            # Static (unrigged) export must NOT emit Motor6D/Attachment nodes
            static_root = ET.parse(res["rbxmx_path"]).getroot()
            self.assertEqual(len(static_root.findall(".//Item[@class='MeshPart']")), 2)
            self.assertEqual(len(static_root.findall(".//Item[@class='Motor6D']")), 0)


_BLENDER_V7_DRIVER = r"""
import json
import math
import os
import sys
import xml.etree.ElementTree as ET

import bmesh
import bpy

ROOT = sys.argv[sys.argv.index("--") + 1]
OUT_DIR = sys.argv[sys.argv.index("--") + 2]
for sub in ("kit", "kit/blender", "kit/core", "kit/engines", "kit/tools"):
    p = os.path.join(ROOT, sub)
    if p not in sys.path:
        sys.path.insert(0, p)

import craft_audit as CA
import lod_chain as LC
import rbx_detail_craft as RDC
import roblox_emit as RBX
import topo_audit as TA

bpy.ops.wm.read_factory_settings(use_empty=True)

# 1. Articulated 3-piece oyster link chain along a 120-deg wrist arc
arc = [
    (34.0 * math.sin(math.radians(-60.0 + 120.0 * i / 8.0)), 0.0, 34.0 * math.cos(math.radians(-60.0 + 120.0 * i / 8.0)))
    for i in range(9)
]
chain_obj = RDC.build_articulated_link_chain(
    "OysterStrap",
    arc,
    link_w_mm=20.0,
    link_t_mm=3.4,
    link_pitch_mm=10.5,
    bevel_mm=0.55,
    style="oyster_3piece",
)
chain_topo = TA.audit_object(chain_obj, profile="hardsurface", unit_scale="meters")

# 2. Perforated 16mm celluloid ribbon strip (smooth alpha-ready + physical sprockets variant)
cat = [
    (-55.0 + 110.0 * i / 8.0, 0.0, 22.0 * (math.cosh((-1.0 + 2.0 * i / 8.0) * 1.15) - 1.0) / (math.cosh(1.15) - 1.0))
    for i in range(9)
]
ribbon_obj = RDC.build_perforated_ribbon_strip(
    "FilmStrip16mm",
    cat,
    width_mm=16.0,
    thickness_mm=0.18,
    sprocket_pitch_mm=7.62,
)
ribbon_topo = TA.audit_object(ribbon_obj, profile="hardsurface", unit_scale="meters")
ribbon_uv = CA.audit_uv_distortion([ribbon_obj])

ribbon_phys_obj = RDC.build_perforated_ribbon_strip(
    "FilmStrip16mm_Notched",
    cat,
    width_mm=16.0,
    thickness_mm=0.18,
    sprocket_pitch_mm=7.62,
    physical_sprockets=True,
)
ribbon_phys_topo = TA.audit_object(ribbon_phys_obj, profile="hardsurface", unit_scale="meters")

# 3. LOD0 dist=0 -> err_px = 0.0 and all_pass_screen_error = True
lod_res = LC.build_lod_chain(
    chain_obj,
    tiers=[
        {"name": "LOD0", "ratio": 1.0, "distance_mm": 0.0, "max_screen_err_px": 0.5},
        {"name": "LOD1", "ratio": 0.5, "distance_mm": 42000.0, "max_screen_err_px": 0.75},
        {"name": "LOD2", "ratio": 0.25, "distance_mm": 98000.0, "max_screen_err_px": 0.9},
    ],
    unit_scale="meters",
)

# 4. Live Blender Roblox emit_roblox -> .rbxmx with real studs Size, SurfaceAppearance, Armature Motor6D/Attachment
arm_data = bpy.data.armatures.new("WatchRig")
arm_obj = bpy.data.objects.new("WatchRig", arm_data)
bpy.context.scene.collection.objects.link(arm_obj)
bpy.context.view_layer.objects.active = arm_obj
bpy.ops.object.mode_set(mode="EDIT")
b_root = arm_data.edit_bones.new("Root")
b_root.head = (0.0, 0.0, 0.0)
b_root.tail = (0.0, 0.0, 0.04)
b_strap = arm_data.edit_bones.new("StrapLink")
b_strap.head = (0.0, 0.0, 0.04)
b_strap.tail = (0.0, 0.0, 0.08)
b_strap.parent = b_root
bpy.ops.object.mode_set(mode="OBJECT")

vg = chain_obj.vertex_groups.new(name="Root")
vg.add(list(range(len(chain_obj.data.vertices))), 1.0, "REPLACE")
amod = chain_obj.modifiers.new("Armature", "ARMATURE")
amod.object = arm_obj

rbx_out = os.path.join(OUT_DIR, "rbx_live")
import numpy as np
albedo = np.full((64, 64, 3), (150, 155, 165), dtype=np.uint8)
nrm = np.full((64, 64, 3), (128, 128, 255), dtype=np.uint8)
rough = np.full((64, 64), 80, dtype=np.uint8)
metal = np.full((64, 64), 230, dtype=np.uint8)
rbx_res = RBX.emit_roblox(
    "OysterWatch",
    [chain_obj, ribbon_obj],
    rbx_out,
    textures={"albedo": albedo, "normal": nrm, "roughness": rough, "metalness": metal},
    armature_objs=[arm_obj],
    source_unit_scale="meters",
)

root_xml = ET.parse(rbx_res["rbxmx_path"]).getroot()
mp_nodes = root_xml.findall(".//Item[@class='MeshPart']")
sa_nodes = root_xml.findall(".//Item[@class='SurfaceAppearance']")
att_nodes = root_xml.findall(".//Item[@class='Attachment']")
m6d_nodes = root_xml.findall(".//Item[@class='Motor6D']")
first_sz = mp_nodes[0].find("./Properties/Vector3[@name='Size']")
first_sz_vals = [float(first_sz.find(ax).text) for ax in ("X", "Y", "Z")]

payload = {
    "chain": {
        "pass": bool(chain_topo["pass"]),
        "issues": chain_topo["issues"],
        "quad_rate": chain_topo["arity"]["quad_rate"],
        "tris": chain_topo["arity"]["tris"],
        "ngons": chain_topo["arity"]["ngons"],
        "sharp_seam_sync": chain_topo["sharp_seam"]["sync_rate"],
        "link_count": int(chain_obj["detail_craft_link_count"]),
        "pivot_pins": int(chain_obj["detail_craft_pivot_pins"]),
        "has_wn": any(m.type == "WEIGHTED_NORMAL" for m in chain_obj.modifiers),
    },
    "ribbon": {
        "pass": bool(ribbon_topo["pass"]),
        "issues": ribbon_topo["issues"],
        "quad_rate": ribbon_topo["arity"]["quad_rate"],
        "ngons": ribbon_topo["arity"]["ngons"],
        "sharp_seam_sync": ribbon_topo["sharp_seam"]["sync_rate"],
        "uv_p90_stretch": ribbon_uv["p90_stretch"],
        "sprocket_count": int(ribbon_obj["sprocket_count"]),
    },
    "ribbon_phys": {
        "pass": bool(ribbon_phys_topo["pass"]),
        "issues": ribbon_phys_topo["issues"],
        "quad_rate": ribbon_phys_topo["arity"]["quad_rate"],
        "ngons": ribbon_phys_topo["arity"]["ngons"],
    },
    "lod_zero_dist": {
        "lod0_err_px": lod_res["levels"][0]["screen_error_px"],
        "lod0_pass": lod_res["levels"][0]["pass_screen_error"],
        "all_pass": lod_res["all_pass_screen_error"],
    },
    "rbxmx": {
        "ok": bool(rbx_res["ok"]),
        "exists": os.path.isfile(rbx_res["rbxmx_path"]),
        "manifest_rbxmx": rbx_res["manifest"].get("rbxmx_path"),
        "version": root_xml.attrib.get("version"),
        "meshparts": len(mp_nodes),
        "surface_appearances": len(sa_nodes),
        "attachments": len(att_nodes),
        "motor6ds": len(m6d_nodes),
        "first_size_studs": first_sz_vals,
    },
}
print("V7_BLENDER_RESULT " + json.dumps(payload))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender 5.2 not found")
class TestV7CraftLodRbxBlender(unittest.TestCase):
    """Live Blender 5.2 integration tests for Pillar 5 craft helpers, LOD0 dist=0, and .rbxmx emission."""

    @classmethod
    def setUpClass(cls):
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="parallax_v7_test_")
        driver = os.path.join(cls._tmpdir.name, "_v7_driver.py")
        with open(driver, "w", encoding="utf-8") as fh:
            fh.write(_BLENDER_V7_DRIVER)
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
            timeout=180,
        )
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("V7_BLENDER_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Blender v7 driver failed (code {proc.returncode}):\n"
                f"STDOUT:\n{proc.stdout[-2500:]}\nSTDERR:\n{proc.stderr[-2500:]}"
            )
        cls.data = json.loads(line[len("V7_BLENDER_RESULT ") :])

    @classmethod
    def tearDownClass(cls):
        cls._tmpdir.cleanup()

    def test_articulated_link_chain_passes_topo_audit_100_quads(self):
        ch = self.data["chain"]
        self.assertTrue(ch["pass"], f"Oyster link chain failed topo_audit: {ch}")
        self.assertEqual(ch["quad_rate"], 1.0)
        self.assertEqual(ch["tris"], 0)
        self.assertEqual(ch["ngons"], 0)
        self.assertGreaterEqual(ch["sharp_seam_sync"], 0.99)
        self.assertGreaterEqual(ch["link_count"], 6)
        self.assertGreaterEqual(ch["pivot_pins"], 5)
        self.assertTrue(ch["has_wn"])

    def test_perforated_ribbon_strip_passes_topo_audit_and_conformal_uvs(self):
        rb = self.data["ribbon"]
        self.assertTrue(rb["pass"], f"Ribbon strip failed topo_audit: {rb}")
        self.assertEqual(rb["quad_rate"], 1.0)
        self.assertEqual(rb["ngons"], 0)
        self.assertGreaterEqual(rb["sharp_seam_sync"], 0.99)
        self.assertLessEqual(rb["uv_p90_stretch"], 1.15)
        self.assertGreaterEqual(rb["sprocket_count"], 12)

        rbp = self.data["ribbon_phys"]
        self.assertTrue(rbp["pass"], f"Notched ribbon strip failed topo_audit: {rbp}")
        self.assertEqual(rbp["quad_rate"], 1.0)
        self.assertEqual(rbp["ngons"], 0)

    def test_lod0_dist_zero_all_pass_in_blender(self):
        ld = self.data["lod_zero_dist"]
        self.assertEqual(ld["lod0_err_px"], 0.0)
        self.assertTrue(ld["lod0_pass"])
        self.assertTrue(ld["all_pass"])

    def test_live_blender_roblox_rbxmx_emission(self):
        rx = self.data["rbxmx"]
        self.assertTrue(rx["ok"])
        self.assertTrue(rx["exists"])
        self.assertEqual(rx["manifest_rbxmx"], "OysterWatch.rbxmx")
        self.assertEqual(rx["version"], "4")
        self.assertEqual(rx["meshparts"], 2)
        self.assertEqual(rx["surface_appearances"], 2)
        self.assertEqual(rx["attachments"], 2)
        self.assertEqual(rx["motor6ds"], 2)
        for dim in rx["first_size_studs"]:
            self.assertGreater(dim, 0.05)


if __name__ == "__main__":
    unittest.main()
