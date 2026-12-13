"""Unit + Blender 5.2 integration tests for Wave 3 Functional Kits, Blueprint Grammar & Fine Knurling.

Verifies:
  - Pure-Python `kit/gen/blueprint_guide.py`: `BLUEPRINT_RULES`, `validate_asset_proportions`
    across all 5 archetypes, and `measure_detail_rest_ratio` (balanced 60/30/10 vs
    over-greebled clutter vs under-detailed bare primitives).
  - Calibrated fine knurl styles (`diamond`, `straight_flute`, `coin_edge`) in
    `kit/blender/rbx_detail_craft.py` at tactile depths (0.25-0.65 mm) with 100%
    `topo_audit` PASS, 0 n-gons, < 0.5% slivers, 0 star poles, and 100% seam sync.
  - All 4 functional sub-assembly kits in `kit/blender/rbx_functional_kits.py`:
      1. `build_optical_lens_assembly`
      2. `build_camera_top_controls`
      3. `build_tactical_helmet_kit`
      4. `build_uav_aerospace_kit`
    verifying 100% `topo_audit` PASS on every generated part (100% pure quads, 0 n-gons,
    < 0.5% slivers, >= 99% sharp/seam sync, metric UVs, WeightedNormal), real part counts,
    semantic material role mappings, and `blueprint_guide` proportion & 60/30/10 compliance.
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
GEN_DIR = os.path.join(ROOT, "kit", "gen")
TOOLS_DIR = os.path.join(ROOT, "kit", "tools")
for _p in (BLENDER_DIR, GEN_DIR, TOOLS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import blueprint_guide as BG  # noqa: E402
import cad_check  # noqa: E402
import rbx_detail_craft as DC  # noqa: E402

BLENDER = cad_check.blender() or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


def _run_blender_snippet(code: str, timeout: int = 240) -> dict:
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


class TestBlueprintGuidePure(unittest.TestCase):
    def test_blueprint_rules_archetypes_present(self):
        self.assertIn("visual_rest_hierarchy", BG.BLUEPRINT_RULES)
        self.assertIn("archetypes", BG.BLUEPRINT_RULES)
        for arch in ("camera", "helmet", "uav", "industrial_prop", "bust"):
            self.assertIn(arch, BG.BLUEPRINT_RULES["archetypes"])

    def test_validate_asset_proportions_pass_and_fail(self):
        # Realistic 35mm rangefinder camera with mounted prime lens (meters)
        cam_bbox = ((-0.070, -0.062, 0.0), (0.070, 0.018, 0.095))
        res_ok = BG.validate_asset_proportions(cam_bbox, "camera", unit_scale="meters")
        self.assertTrue(res_ok["pass"], f"Expected camera pass: {res_ok['issues']}")
        self.assertEqual(res_ok["score"], 100.0)
        self.assertAlmostEqual(res_ok["dimensions_mm"]["width"], 140.0, places=1)

        # Realistic tactical helmet (mm dict)
        hel_ok = BG.validate_asset_proportions({"width_mm": 258.0, "depth_mm": 292.0, "height_mm": 238.0}, "helmet")
        self.assertTrue(hel_ok["pass"], f"Expected helmet pass: {hel_ok['issues']}")

        # Realistic aerospace UAV (420 mm wheelbase + props)
        uav_ok = BG.validate_asset_proportions({"width_mm": 470.0, "depth_mm": 470.0, "height_mm": 145.0}, "uav")
        self.assertTrue(uav_ok["pass"], f"Expected uav pass: {uav_ok['issues']}")

        # Wildly malformed tall-tower camera must FAIL honestly
        bad_cam = BG.validate_asset_proportions({"width_mm": 60.0, "depth_mm": 40.0, "height_mm": 240.0}, "camera")
        self.assertFalse(bad_cam["pass"])
        self.assertGreater(len(bad_cam["issues"]), 0)
        self.assertLess(bad_cam["score"], 75.0)

        with self.assertRaises(ValueError):
            BG.validate_asset_proportions(cam_bbox, "unknown_archetype")

    def test_measure_detail_rest_ratio_60_30_10(self):
        balanced = [
            {"name": "MainBody_Shell", "area": 0.60, "tier": "primary"},
            {"name": "LensBarrel", "area": 0.18, "tier": "secondary"},
            {"name": "ViewfinderDeck", "area": 0.12, "tier": "secondary"},
            {"name": "ShutterDial", "area": 0.06, "tier": "tertiary"},
            {"name": "StrapLugs", "area": 0.04, "tier": "tertiary"},
        ]
        r_bal = BG.measure_detail_rest_ratio(balanced)
        self.assertTrue(r_bal["pass"], f"Expected balanced pass: {r_bal['issues']}")
        self.assertEqual(r_bal["status"], "balanced")
        self.assertAlmostEqual(r_bal["primary_share"], 0.60, places=3)
        self.assertAlmostEqual(r_bal["secondary_share"], 0.30, places=3)
        self.assertAlmostEqual(r_bal["tertiary_share"], 0.10, places=3)

        # Over-greebled noisy mess must be flagged
        greebled = [
            {"name": "TinyCore", "area": 0.25, "tier": "primary"},
            {"name": "Panels", "area": 0.35, "tier": "secondary"},
            {"name": "GreebleBolts", "area": 0.40, "tier": "tertiary"},
        ]
        r_grb = BG.measure_detail_rest_ratio(greebled)
        self.assertFalse(r_grb["pass"])
        self.assertEqual(r_grb["status"], "over_greebled")

        # Bare primitive with zero detail must be flagged
        bare = [{"name": "PlainBox", "area": 1.0, "tier": "primary"}]
        r_bare = BG.measure_detail_rest_ratio(bare)
        self.assertFalse(r_bare["pass"])
        self.assertEqual(r_bare["status"], "under_detailed")

    def test_knurl_grid_dimensions_all_3_styles(self):
        for style in ("diamond", "straight_flute", "coin_edge"):
            plan = DC.knurl_grid_dimensions(radius_mm=27.0, length_mm=14.0, pitch_mm=1.6, depth_mm=0.38, style=style)
            self.assertEqual(plan["style"], style)
            self.assertEqual(plan["nu"] % 4, 0)
            self.assertGreaterEqual(plan["safe_depth_mm"], 0.25)
            self.assertLessEqual(plan["safe_depth_mm"], 0.39)

        with self.assertRaises(ValueError):
            DC.knurl_grid_dimensions(style="hex_bogus")


@unittest.skipUnless(os.path.isfile(BLENDER), "Blender 5.2 binary not found")
class TestFunctionalKitsBlender(unittest.TestCase):
    def test_fine_knurl_styles_in_blender_52(self):
        code = f"""
import json, math, sys
sys.path.insert(0, {BLENDER_DIR!r})
import bpy
import numpy as np
import rbx_detail_craft as DC
import topo_audit as TA

bpy.ops.wm.read_factory_settings(use_empty=True)

results = {{}}
specs = [
    ("diamond", 24.0, 14.0, 1.9, 0.42),
    ("straight_flute", 27.0, 14.0, 1.7, 0.38),
    ("coin_edge", 10.0, 5.4, 1.15, 0.32),
]
for style, r_mm, l_mm, p_mm, d_mm in specs:
    obj = DC.add_machined_knurl_band(
        f"Knurl_{{style}}",
        radius_mm=r_mm,
        length_mm=l_mm,
        pitch_mm=p_mm,
        depth_mm=d_mm,
        unit_scale="meters",
        style=style,
    )
    aud = TA.audit_object(obj, unit_scale="meters")
    pts = np.array([tuple(v.co) for v in obj.data.vertices], dtype=np.float64)
    rad_mm = np.hypot(pts[:, 0], pts[:, 1]) * 1000.0
    max_r_mm = float(rad_mm.max())
    results[style] = {{
        "pass": aud["pass"],
        "issues": aud["issues"],
        "faces": aud["arity"]["total_faces"],
        "quad_rate": aud["arity"]["quad_rate"],
        "ngons": aud["arity"]["ngons"],
        "slivers": aud["slivers"]["share"],
        "star_poles": aud["poles"]["star_pole_count"],
        "sync": aud["sharp_seam"]["sync_rate"],
        "flat_waste": aud["flat_waste"]["share"],
        "has_uv": obj.data.uv_layers.active is not None,
        "has_wn": any(m.type == "WEIGHTED_NORMAL" and m.keep_sharp for m in obj.modifiers),
        "style_prop": obj.get("detail_craft_knurl_style"),
        "max_r_mm": round(max_r_mm, 3),
        "expected_r_mm": r_mm,
        "depth_mm": d_mm,
    }}

print("JSON_RESULT:" + json.dumps(results))
"""
        res = _run_blender_snippet(code)
        for style in ("diamond", "straight_flute", "coin_edge"):
            r = res[style]
            self.assertTrue(r["pass"], f"{style} failed topo_audit: {r['issues']}")
            self.assertEqual(r["quad_rate"], 1.0, f"{style} not 100% quads")
            self.assertEqual(r["ngons"], 0, f"{style} has n-gons")
            self.assertLess(r["slivers"], 0.005, f"{style} sliver rate too high: {r['slivers']}")
            self.assertEqual(r["star_poles"], 0, f"{style} has star poles")
            self.assertGreaterEqual(r["sync"], 0.99, f"{style} seam sync < 0.99")
            self.assertTrue(r["has_uv"])
            self.assertTrue(r["has_wn"])
            self.assertEqual(r["style_prop"], style)
            # Peak radius must be cleanly calibrated (not spiky gear distortion!)
            overshoot = r["max_r_mm"] - r["expected_r_mm"]
            self.assertLessEqual(overshoot, r["depth_mm"] * 1.15, f"{style} spiky peak overshoot {overshoot} mm")
            self.assertGreaterEqual(overshoot, r["depth_mm"] * 0.10, f"{style} missing ridge relief {overshoot} mm")

    def test_all_4_functional_kits_pass_topo_audit_and_blueprints(self):
        code = f"""
import json, sys
sys.path.insert(0, {BLENDER_DIR!r})
sys.path.insert(0, {GEN_DIR!r})
import bpy
import numpy as np
import rbx_functional_kits as FK
import topo_audit as TA
import blueprint_guide as BG


def audit_kit(objs):
    failed = []
    min_quad = 1.0
    max_ngons = 0
    max_slivers = 0.0
    min_sync = 1.0
    max_star_rate = 0.0
    all_uv = True
    all_wn = True
    total_faces = 0
    for o in objs:
        aud = TA.audit_object(o, unit_scale="meters")
        total_faces += aud["arity"]["total_faces"]
        min_quad = min(min_quad, aud["arity"]["quad_rate"])
        max_ngons = max(max_ngons, aud["arity"]["ngons"])
        max_slivers = max(max_slivers, aud["slivers"]["share"])
        min_sync = min(min_sync, aud["sharp_seam"]["sync_rate"])
        max_star_rate = max(max_star_rate, aud["poles"]["star_pole_rate"])
        if o.data.uv_layers.active is None:
            all_uv = False
        if not any(m.type == "WEIGHTED_NORMAL" and m.keep_sharp for m in o.modifiers):
            all_wn = False
        if not aud["pass"]:
            failed.append({{"name": o.name, "issues": aud["issues"]}})
    return {{
        "count": len(objs),
        "total_faces": total_faces,
        "all_pass": len(failed) == 0,
        "failed": failed,
        "min_quad_rate": min_quad,
        "max_ngons": max_ngons,
        "max_slivers": max_slivers,
        "min_sync": min_sync,
        "max_star_rate": max_star_rate,
        "all_uv": all_uv,
        "all_wn": all_wn,
    }}


# 1. Optical Lens Assembly (with iris + hood)
bpy.ops.wm.read_factory_settings(use_empty=True)
lens = FK.build_optical_lens_assembly(
    "Summicron50",
    mount_center=(0.0, -0.0172, 0.038),
    axis="-Y",
    barrel_diameter_mm=54.0,
    barrel_length_mm=44.0,
    include_iris=True,
    include_hood=True,
)
lens_stats = audit_kit(lens["objects"])
glass_aud = TA.audit_object(lens["front_glass"], unit_scale="meters")
baffle_y = [v.co.y for v in lens["optical_baffle"].data.vertices]
glass_y = [v.co.y for v in lens["front_glass"].data.vertices]
lens_extra = {{
    "has_keys": all(k in lens for k in ("objects", "roles", "focus_ring", "aperture_ring", "front_glass", "scale_ring")),
    "roles_count": len(lens["roles"]),
    "glass_star_poles": glass_aud["poles"]["star_pole_count"],
    "glass_role": lens["roles"][lens["front_glass"]],
    "baffle_role": lens["roles"][lens["optical_baffle"]],
    "baffle_depth_mm": round((max(baffle_y) - min(baffle_y)) * 1000.0, 2),
    "iris_present": lens["iris"] is not None,
    "hood_present": lens["hood"] is not None,
}}

# 2. Camera Top Controls (paired with lens + camera body box for proportion check)
top = FK.build_camera_top_controls(
    "RangefinderDeck",
    deck_top_z_m=0.0815,
    deck_front_y_m=-0.0172,
    width_mm=138.0,
)
top_stats = audit_kit(top["objects"])
# Check composed camera proportions (chassis + lens + top controls)
cam_prop = BG.validate_asset_proportions(
    [((-0.069, -0.0172, 0.0), (0.069, 0.0172, 0.0815))] + lens["objects"] + top["objects"],
    "camera",
    unit_scale="meters",
)
top_extra = {{
    "has_keys": all(k in top for k in ("objects", "roles", "viewfinder", "rangefinder_windows", "hot_shoe", "shutter_dial", "advance_lever", "shutter_button", "rewind_knob", "strap_lugs")),
    "strap_lugs": len(top["strap_lugs"]),
    "cam_prop_pass": cam_prop["pass"],
    "cam_prop_issues": cam_prop["issues"],
    "cam_dims_mm": cam_prop["dimensions_mm"],
}}

# 3. Tactical Helmet Kit
bpy.ops.wm.read_factory_settings(use_empty=True)
helmet = FK.build_tactical_helmet_kit("OpsCoreFAST", head_center=(0.0, 0.0, 0.125))
helmet_stats = audit_kit(helmet["objects"])
shell_aud = TA.audit_object(helmet["shell"], unit_scale="meters")
hel_prop = BG.validate_asset_proportions(helmet["objects"], "helmet", unit_scale="meters")
hel_rest = BG.measure_detail_rest_ratio(helmet["objects"])
helmet_extra = {{
    "has_keys": all(k in helmet for k in ("objects", "roles", "shell", "rim_gasket", "nvg_shroud", "arc_rails", "comms_headset", "boom_mic", "visor", "mandible", "battery_pack")),
    "shell_star_poles": shell_aud["poles"]["star_pole_count"],
    "shell_sym_rate": shell_aud["symmetry"]["rate"],
    "prop_pass": hel_prop["pass"],
    "prop_issues": hel_prop["issues"],
    "dims_mm": hel_prop["dimensions_mm"],
    "rest_status": hel_rest["status"],
    "rest_shares": [hel_rest["primary_share"], hel_rest["secondary_share"], hel_rest["tertiary_share"]],
    "rest_pass": hel_rest["pass"],
    "rest_issues": hel_rest["issues"],
}}

# 4. Aerospace UAV Kit
bpy.ops.wm.read_factory_settings(use_empty=True)
uav = FK.build_uav_aerospace_kit("ReconQuad420", center=(0.0, 0.0, 0.12), wheelbase_mm=420.0)
uav_stats = audit_kit(uav["objects"])
uav_prop = BG.validate_asset_proportions(uav["objects"], "uav", unit_scale="meters")
uav_rest = BG.measure_detail_rest_ratio(uav["objects"])
uav_extra = {{
    "has_keys": all(k in uav for k in ("objects", "roles", "fuselage", "avionics_cowl", "battery", "arms", "hinges", "motors", "stators", "propellers", "gimbal", "gimbal_lens", "landing_skids", "nav_leds")),
    "arms": len(uav["arms"]),
    "hinges": len(uav["hinges"]),
    "stators": len(uav["stators"]),
    "propellers": len(uav["propellers"]),
    "nav_leds": len(uav["nav_leds"]),
    "gimbal_lens_parts": len(uav["gimbal_lens"]["objects"]),
    "prop_pass": uav_prop["pass"],
    "prop_issues": uav_prop["issues"],
    "dims_mm": uav_prop["dimensions_mm"],
    "rest_status": uav_rest["status"],
    "rest_shares": [uav_rest["primary_share"], uav_rest["secondary_share"], uav_rest["tertiary_share"]],
    "rest_pass": uav_rest["pass"],
    "rest_issues": uav_rest["issues"],
}}

print("JSON_RESULT:" + json.dumps({{
    "lens": lens_stats,
    "lens_extra": lens_extra,
    "top": top_stats,
    "top_extra": top_extra,
    "helmet": helmet_stats,
    "helmet_extra": helmet_extra,
    "uav": uav_stats,
    "uav_extra": uav_extra,
}}))
"""
        res = _run_blender_snippet(code)

        for kit_name in ("lens", "top", "helmet", "uav"):
            st = res[kit_name]
            self.assertTrue(st["all_pass"], f"{kit_name} failed parts: {st['failed']}")
            self.assertEqual(st["min_quad_rate"], 1.0, f"{kit_name} had non-quads")
            self.assertEqual(st["max_ngons"], 0, f"{kit_name} had n-gons")
            self.assertLess(st["max_slivers"], 0.005, f"{kit_name} slivers >= 0.5%: {st['max_slivers']}")
            self.assertGreaterEqual(st["min_sync"], 0.99, f"{kit_name} seam sync < 0.99")
            self.assertTrue(st["all_uv"], f"{kit_name} missing UV layer")
            self.assertTrue(st["all_wn"], f"{kit_name} missing WeightedNormal")

        # 1. Optical Lens specifics
        le = res["lens_extra"]
        self.assertTrue(le["has_keys"])
        self.assertEqual(res["lens"]["count"], 9)
        self.assertEqual(le["roles_count"], 9)
        self.assertEqual(le["glass_star_poles"], 0)
        self.assertEqual(le["glass_role"], "ar_optical_glass")
        self.assertEqual(le["baffle_role"], "optical_baffle")
        self.assertGreater(le["baffle_depth_mm"], 25.0)
        self.assertTrue(le["iris_present"])
        self.assertTrue(le["hood_present"])

        # 2. Camera Top Controls specifics
        te = res["top_extra"]
        self.assertTrue(te["has_keys"])
        self.assertGreaterEqual(res["top"]["count"], 18)
        self.assertEqual(te["strap_lugs"], 2)
        self.assertTrue(te["cam_prop_pass"], f"Camera proportions failed: {te['cam_prop_issues']}")

        # 3. Tactical Helmet specifics
        he = res["helmet_extra"]
        self.assertTrue(he["has_keys"])
        self.assertGreaterEqual(res["helmet"]["count"], 16)
        self.assertEqual(he["shell_star_poles"], 0)
        self.assertGreaterEqual(he["shell_sym_rate"], 0.98)
        self.assertTrue(he["prop_pass"], f"Helmet proportions failed: {he['prop_issues']} dims={he['dims_mm']}")
        self.assertTrue(he["rest_pass"], f"Helmet 60/30/10 failed: {he['rest_issues']} shares={he['rest_shares']}")

        # 4. Aerospace UAV specifics
        ue = res["uav_extra"]
        self.assertTrue(ue["has_keys"])
        self.assertGreaterEqual(res["uav"]["count"], 35)
        self.assertEqual(ue["arms"], 4)
        self.assertEqual(ue["hinges"], 4)
        self.assertEqual(ue["stators"], 4)
        self.assertEqual(ue["propellers"], 4)
        self.assertEqual(ue["nav_leds"], 4)
        self.assertEqual(ue["gimbal_lens_parts"], 8)
        self.assertTrue(ue["prop_pass"], f"UAV proportions failed: {ue['prop_issues']} dims={ue['dims_mm']}")
        self.assertTrue(ue["rest_pass"], f"UAV 60/30/10 failed: {ue['rest_issues']} shares={ue['rest_shares']}")


if __name__ == "__main__":
    unittest.main()
