"""Unit + Blender 5.2 integration tests for `kit/blender/rbx_assembly.py` (Phase 3.3 Kitbash Library).

Verifies:
  - Pure-Python registry (`list_parts`), LOD metadata (`part_lod_metadata`), and quad-cap helpers.
  - All 7 parametric kitbash generators across ALL 15 variants pass `topo_audit` in Blender 5.2
    with 0 n-gons, < 0.5% slivers, 100% sharp/seam sync, clean UVs, WeightedNormal(keep_sharp=True),
    and valid LOD0/LOD1/LOD2 metadata.
  - Physical unit-scale parity between `unit_scale="meters"` and `unit_scale="studs"`.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
BLENDER_DIR = os.path.join(ROOT, "kit", "blender")
sys.path.insert(0, BLENDER_DIR)
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))

import cad_check  # noqa: E402
import rbx_assembly as RA  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


def _run_blender_snippet(code: str, timeout: int = 120) -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fh:
        fh.write(code)
        script_path = fh.name
    try:
        proc = subprocess.run(
            [BLENDER, "-b", "--python-exit-code", "1", "-P", script_path],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(
                f"Blender exited with code {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        marker = "JSON_RESULT:"
        for line in reversed(proc.stdout.splitlines()):
            if line.startswith(marker):
                return json.loads(line[len(marker):])
        raise AssertionError(f"No JSON_RESULT line found in stdout:\n{proc.stdout}")
    finally:
        if os.path.isfile(script_path):
            os.remove(script_path)


class TestRbxAssemblyPure(unittest.TestCase):
    def test_list_parts_contains_all_seven_generators(self):
        parts = RA.list_parts()
        expected = [
            "fastener",
            "rail_segment",
            "vent_grille",
            "pipe_run",
            "hinge_latch",
            "heatsink_fin_array",
            "connector_port",
        ]
        self.assertEqual(parts, expected)

    def test_part_lod_metadata_structure_and_monotonic_targets(self):
        meta = RA.part_lod_metadata("fastener", tris_lod0=284, dims_mm=(7.4, 7.4, 5.7), unit_scale="meters")
        self.assertEqual(meta["kind"], "fastener")
        self.assertEqual(meta["lods"]["LOD0"]["tris"], 284)
        self.assertLess(meta["lods"]["LOD1"]["target_tris"], meta["lods"]["LOD0"]["tris"])
        self.assertLess(meta["lods"]["LOD2"]["target_tris"], meta["lods"]["LOD1"]["target_tris"])

    def test_quad_cap_indices_all_quads_for_even_rings(self):
        for n in (4, 6, 8, 12, 16):
            faces = RA._quad_cap_indices(n)
            self.assertEqual(len(faces), (n - 2) // 2)
            for f in faces:
                self.assertEqual(len(f), 4)
                self.assertEqual(len(set(f)), 4)
        with self.assertRaises(ValueError):
            RA._quad_cap_indices(5)

    def test_unknown_kind_raises_value_error(self):
        with self.assertRaises(ValueError):
            RA.build_part("nonexistent_widget", "BadWidget")


@unittest.skipUnless(os.path.isfile(BLENDER), "Blender 5.2 binary not found")
class TestRbxAssemblyBlender(unittest.TestCase):
    def test_all_seven_generators_and_variants_pass_topo_audit(self):
        code = f"""
import json, sys
sys.path.insert(0, {BLENDER_DIR!r})
import bpy, rbx_assembly as RA, topo_audit as TA

bpy.ops.wm.read_factory_settings(use_empty=True)
specs = [
    ("fastener_hex", ("fastener", "F_Hex", dict(kind="hex", diameter_mm=6.0, head_height_mm=3.5, recessed_seat=True))),
    ("fastener_socket", ("fastener", "F_Sock", dict(kind="socket", diameter_mm=6.0, head_height_mm=3.5, recessed_seat=True))),
    ("fastener_torx", ("fastener", "F_Torx", dict(kind="torx", diameter_mm=6.0, head_height_mm=3.5, recessed_seat=True))),
    ("fastener_phillips", ("fastener", "F_Phil", dict(kind="phillips", diameter_mm=6.0, head_height_mm=3.5, recessed_seat=False))),
    ("rail_picatinny", ("rail_segment", "R_Pic", dict(kind="picatinny", slots=5))),
    ("rail_mlok", ("rail_segment", "R_Mlok", dict(kind="mlok", slots=4))),
    ("rail_mounting", ("rail_segment", "R_Mnt", dict(kind="mounting", slots=5))),
    ("vent_grille", ("vent_grille", "V_Grille", dict(width_mm=60.0, height_mm=30.0, louver_count=6, frame_mm=4.0))),
    ("pipe_run", ("pipe_run", "P_Run", dict(points=[(0,0,0),(0.05,0,0),(0.08,0.04,0.02),(0.12,0.04,0.02)], radius_mm=6.0, collar_positions=(0.35, 0.72), flange_ends=True))),
    ("hinge_latch", ("hinge_latch", "H_Latch", dict(width_mm=28.0, barrel_radius_mm=4.0))),
    ("heatsink_fin_array", ("heatsink_fin_array", "HS_Fin", dict(width_mm=50.0, depth_mm=35.0, height_mm=18.0, fin_count=8))),
    ("conn_usb_c", ("connector_port", "C_USBC", dict(kind="usb_c"))),
    ("conn_rj45", ("connector_port", "C_RJ45", dict(kind="rj45"))),
    ("conn_power_barrel", ("connector_port", "C_PWR", dict(kind="power_barrel"))),
    ("conn_pin_header", ("connector_port", "C_HDR", dict(kind="pin_header", pins=8))),
]

out = {{}}
for label, (part_kind, obj_name, kw) in specs:
    obj = RA.build_part(part_kind, obj_name, unit_scale="meters", **kw)
    rep = TA.audit_object(obj, profile="hardsurface", unit_scale="meters")
    wn = [m for m in obj.modifiers if m.type == "WEIGHTED_NORMAL"]
    uv_ok = obj.data.uv_layers.active is not None and len(obj.data.uv_layers.active.data) == len(obj.data.loops)
    lod_meta = json.loads(obj.get("kit_lod_metadata", "{{}}"))
    out[label] = {{
        "pass": bool(rep["pass"]),
        "issues": rep["issues"],
        "quad_rate": rep["arity"]["quad_rate"],
        "ngons": rep["arity"]["ngons"],
        "sliver_share": rep["slivers"]["share"],
        "star_pole_rate": rep["poles"]["star_pole_rate"],
        "sharp_seam_sync": rep["sharp_seam"]["sync_rate"],
        "tris": rep["counts"]["tris"],
        "has_wn_keep_sharp": bool(wn and wn[0].keep_sharp),
        "has_uvs": bool(uv_ok),
        "has_lod_meta": bool("lods" in lod_meta and "LOD0" in lod_meta["lods"]),
    }}

print("JSON_RESULT:" + json.dumps(out))
"""
        res = _run_blender_snippet(code)
        self.assertEqual(len(res), 15)
        for label, row in res.items():
            with self.subTest(part=label):
                self.assertTrue(row["pass"], f"{label} failed topo_audit: {row['issues']}")
                self.assertEqual(row["ngons"], 0)
                self.assertLess(row["sliver_share"], 0.005)
                self.assertEqual(row["sharp_seam_sync"], 1.0)
                self.assertGreaterEqual(row["quad_rate"], 0.99)
                self.assertTrue(row["has_wn_keep_sharp"])
                self.assertTrue(row["has_uvs"])
                self.assertTrue(row["has_lod_meta"])

    def test_unit_scale_meters_vs_studs_physical_parity(self):
        code = f"""
import json, sys
sys.path.insert(0, {BLENDER_DIR!r})
import bpy, rbx_assembly as RA

bpy.ops.wm.read_factory_settings(use_empty=True)
m_obj = RA.heatsink_fin_array("HS_Meters", width_mm=56.0, depth_mm=28.0, height_mm=14.0, fin_count=6, unit_scale="meters")
s_obj = RA.heatsink_fin_array("HS_Studs", width_mm=56.0, depth_mm=28.0, height_mm=14.0, fin_count=6, unit_scale="studs")

m_dims_mm = [round(v * 1000.0, 2) for v in m_obj.dimensions]
s_dims_mm = [round(v * 280.0, 2) for v in s_obj.dimensions]
print("JSON_RESULT:" + json.dumps({{"m_dims_mm": m_dims_mm, "s_dims_mm": s_dims_mm}}))
"""
        res = _run_blender_snippet(code)
        for a, b in zip(res["m_dims_mm"], res["s_dims_mm"]):
            self.assertAlmostEqual(a, b, delta=0.25)
        self.assertAlmostEqual(res["m_dims_mm"][0], 56.0, delta=0.5)
        self.assertAlmostEqual(res["m_dims_mm"][1], 28.0, delta=0.5)
        self.assertAlmostEqual(res["m_dims_mm"][2], 14.0, delta=0.5)


if __name__ == "__main__":
    unittest.main()
