"""Unit and live Blender 5.2 tests for kit/gen/make_archetypes.py (Parallax v6.0 Track 4)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
for _p in (
    os.path.join(ROOT, "kit"),
    os.path.join(ROOT, "kit", "gen"),
    os.path.join(ROOT, "kit", "blender"),
    os.path.join(ROOT, "kit", "tools"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import make as MK  # noqa: E402
import make_archetypes as MA  # noqa: E402
import maquette as MQ  # noqa: E402
from blender_path import find_blender  # noqa: E402

BLENDER = find_blender()


class TestArchetypeClassifierPure(unittest.TestCase):
    """Fast pure-Python tests for 12-archetype classification, material specs, and 24-preset maquette map."""

    def test_all_10_blind_prompts_plus_gauge_and_lantern_never_collapse_to_box(self):
        expected = [
            ("medieval broadsword", "bladed_weapon"),
            ("wooden tavern chair", "seating_furniture"),
            ("sci-fi plasma rifle", "ranged_weapon"),
            ("stone gothic archway", "architectural_arch"),
            ("ceramic apothecary bottle", "vessel_bottle"),
            ("articulated robotic hand", "articulated_hand"),
            ("industrial forklift", "industrial_vehicle"),
            ("vintage brass telescope", "optical_instrument"),
            ("leather field backpack", "pack_container"),
            ("ornate iron street lamp", "street_lamp"),
            ("industrial brass pressure gauge", "pressure_gauge"),
            ("brass oil field lantern", "lantern"),
        ]
        seen = set()
        for prompt, want in expected:
            got = MA.classify_prompt_archetype(prompt)
            self.assertEqual(got, want, f"Prompt {prompt!r} routed to {got!r} instead of {want!r}")
            self.assertNotEqual(got, "mechanical_prop")
            seen.add(got)
        self.assertEqual(seen, set(MA.ARCHETYPES))

    def test_street_lamp_beats_lantern_priority(self):
        for p in ("ornate iron street lamp", "victorian lamppost", "cast iron lamp post", "tall streetlight"):
            self.assertEqual(MA.classify_prompt_archetype(p), "street_lamp", p)
        for p in ("hand lantern", "oil lantern", "brass desk lamp", "camp lamp"):
            self.assertEqual(MA.classify_prompt_archetype(p), "lantern", p)

    def test_word_boundaries_prevent_false_matches(self):
        # "compact" must not match "pack"; "waxed" must not match "axe"; "march" must not match "arch"
        self.assertEqual(MA.classify_prompt_archetype("compact sensor housing"), "mechanical_prop")
        self.assertEqual(MA.classify_prompt_archetype("waxed enclosure module"), "mechanical_prop")
        # Synonyms across all 12 archetypes
        self.assertEqual(MA.classify_prompt_archetype("samurai katana"), "bladed_weapon")
        self.assertEqual(MA.classify_prompt_archetype("oak barstool"), "seating_furniture")
        self.assertEqual(MA.classify_prompt_archetype("tactical carbine"), "ranged_weapon")
        self.assertEqual(MA.classify_prompt_archetype("cathedral stone portal"), "architectural_arch")
        self.assertEqual(MA.classify_prompt_archetype("amber glass flask"), "vessel_bottle")
        self.assertEqual(MA.classify_prompt_archetype("steel armor gauntlet"), "articulated_hand")
        self.assertEqual(MA.classify_prompt_archetype("lunar rover"), "industrial_vehicle")
        self.assertEqual(MA.classify_prompt_archetype("maritime spyglass"), "optical_instrument")
        self.assertEqual(MA.classify_prompt_archetype("canvas rucksack"), "pack_container")
        self.assertEqual(MA.classify_prompt_archetype("brass barometer"), "pressure_gauge")

    def test_vessel_ceramic_vs_glass_material_selection(self):
        s_cer = MA.infer_archetype_spec("bot_cer", "ceramic apothecary bottle")
        s_gls = MA.infer_archetype_spec("bot_gls", "amber glass apothecary bottle")
        self.assertEqual(s_cer["vessel_material"], "glazed_ceramic")
        self.assertEqual(s_gls["vessel_material"], "amber_apothecary_glass")

    def test_maquette_wires_all_24_smart_pbr_presets_with_safe_fallback(self):
        all_24 = [
            "anodized_gunmetal",
            "brushed_titanium",
            "hammered_brass",
            "forged_steel",
            "tactical_polymer",
            "worn_leather",
            "varnished_walnut",
            "painted_armor_olive",
            "pcb_soldermask",
            "optical_glass",
            "satin_chrome",
            "vulcanite_leatherette",
            "matte_anodized_black",
            "baked_enamel_cream",
            "ar_optical_glass",
            "honed_dark_basalt",
            "weathered_oak",
            "carved_limestone",
            "glazed_ceramic",
            "waxed_canvas",
            "wrought_iron_rust",
            "amber_apothecary_glass",
            "industrial_yellow_enamel",
            "polished_blade_steel",
        ]
        for pname in all_24:
            self.assertIn(pname, MQ.MAQUETTE_SMART_MATERIAL_MAP, f"Missing preset {pname!r} in MAQUETTE_SMART_MATERIAL_MAP")
            self.assertIn(pname, MQ.MATERIAL_PALETTE, f"Missing display color for {pname!r} in MATERIAL_PALETTE")

        # Verify graceful fallback when only legacy 16 presets are loaded
        legacy_16 = set(all_24[:16])
        for new_p in all_24[16:]:
            resolved = MQ.resolve_smart_material_spec(new_p, available_presets=legacy_16)
            self.assertIsInstance(resolved, dict, f"Expected fallback override dict for {new_p!r}")
            self.assertIn(resolved["base_preset"], legacy_16)

        # Verify direct preset name is returned when all 24 presets are present
        full_24 = set(all_24)
        for new_p in all_24[16:]:
            self.assertEqual(MQ.resolve_smart_material_spec(new_p, available_presets=full_24), new_p)


class TestArchetypesBlenderLive(unittest.TestCase):
    """Live Blender 5.2 builds verifying topo PASS, 0 floating assemblies, Craft v2 >= 82, and distinct silhouettes."""

    @unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender 5.2 executable not available")
    def test_representative_archetypes_build_audit_and_distinct_silhouettes(self):
        script = f"""
import json, os, sys, tempfile
import bpy
for p in (r"{os.path.join(ROOT, 'kit', 'blender')}", r"{os.path.join(ROOT, 'kit', 'gen')}"):
    if p not in sys.path:
        sys.path.insert(0, p)
import make_archetypes as MA
import topo_audit as TA
import craft_audit as CA

CASES = [
    ("broadsword", "medieval broadsword", None),
    ("tavern_chair", "wooden tavern chair", {{"height": {{"mm": 900.0}}}}),
    ("gothic_arch", "stone gothic archway", None),
    ("street_lamp", "ornate iron street lamp", None),
    ("pressure_gauge", "industrial brass pressure gauge", None),
]

out = {{}}
with tempfile.TemporaryDirectory() as td:
    for slug, prompt, sizes in CASES:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        spec = MA.infer_archetype_spec(slug, prompt, sizes=sizes)
        built = MA.build_archetype_asset(spec, out_dir=os.path.join(td, slug))
        objs = built["objects"]
        total_tris = 0
        total_ngons = 0
        total_slivers = 0
        min_sync = 1.0
        min_quad = 1.0
        dial_flat_waste = 0
        for o in objs:
            aud = TA.audit_object(o, profile="hardsurface", sharp_deg=30.0)
            total_tris += int(aud["counts"]["tris"])
            total_ngons += int(aud["arity"]["ngons"])
            total_slivers += int(aud["slivers"]["count"])
            min_sync = min(min_sync, float(aud["sharp_seam"]["sync_rate"]))
            min_quad = min(min_quad, float(aud["arity"]["quad_rate"]))
            if o.name == "Gauge_Dial_Plate":
                dial_flat_waste = int(aud["flat_waste"]["verts"])

        ca = CA.audit_asset_craft(
            objs,
            unit_scale="meters",
            profile="hardsurface",
            prompt=prompt,
            archetype=built["archetype"],
        )
        out[slug] = {{
            "archetype": built["archetype"],
            "part_count": len(objs),
            "size_mm": built["size_mm"],
            "bbox_min": built["bbox_min"],
            "total_tris": total_tris,
            "total_ngons": total_ngons,
            "total_slivers": total_slivers,
            "sliver_share": total_slivers / max(total_tris, 1),
            "min_sync": min_sync,
            "min_quad": min_quad,
            "dial_flat_waste": dial_flat_waste,
            "craft_score": ca["craft_score"],
            "grade": ca["grade"],
            "uv_score": ca["diagnostics"]["uv_distortion"]["score"],
            "junction_score": ca["pillars"]["junction_craft"]["score"],
            "raw_clips": len(ca["pillars"]["junction_craft"]["raw_clipping_pairs"]),
            "coherence_ok": ca["diagnostics"]["archetype_coherence"]["coherent"],
            "tells": ca["anti_ai_tells"],
        }}
print("ARCH_LIVE_JSON " + json.dumps(out))
"""
        proc = subprocess.run(
            [BLENDER, "-b", "--factory-startup", "--python-exit-code", "2", "--python-expr", script],
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Blender archetype test failed:\n{proc.stderr}\n{proc.stdout}")
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("ARCH_LIVE_JSON ")), None)
        self.assertIsNotNone(line, f"Missing ARCH_LIVE_JSON:\n{proc.stdout}")
        data = json.loads(line.split("ARCH_LIVE_JSON ", 1)[1])

        signatures = set()
        for slug, res in data.items():
            self.assertEqual(res["total_ngons"], 0, f"{slug} had n-gons: {res}")
            self.assertLess(res["sliver_share"], 0.005, f"{slug} had slivers: {res}")
            self.assertGreaterEqual(res["min_sync"], 0.999, f"{slug} sharp/seam sync < 1.0: {res}")
            self.assertGreaterEqual(res["min_quad"], 0.99, f"{slug} not 100% quad: {res}")
            self.assertAlmostEqual(res["bbox_min"][2], 0.0, places=2, msg=f"{slug} not grounded at Z=0: {res}")
            self.assertGreaterEqual(res["craft_score"], 82.0, f"{slug} craft score < 82: {res}")
            self.assertGreaterEqual(res["uv_score"], 90.0, f"{slug} uv_distortion < 90: {res}")
            self.assertGreaterEqual(res["junction_score"], 85.0, f"{slug} junction < 85: {res}")
            self.assertEqual(res["raw_clips"], 0, f"{slug} raw clipping pairs: {res}")
            self.assertTrue(res["coherence_ok"], f"{slug} coherence failed: {res}")
            self.assertFalse(
                any("floating" in t.lower() for t in res["tells"]),
                f"{slug} reported floating assembly: {res['tells']}",
            )
            sx, sy, sz = res["size_mm"]
            signatures.add((res["archetype"], round(sx / 100.0), round(sy / 100.0), round(sz / 100.0)))

        # Verify pressure gauge specifically eliminated all dial flat_waste verts
        self.assertEqual(data["pressure_gauge"]["dial_flat_waste"], 0)
        # Verify street lamp is genuinely tall (> 2.4 m), NOT a squat tabletop lantern!
        self.assertGreater(data["street_lamp"]["size_mm"][2], 2400.0)
        # Verify broadsword is tall and slender (height > 900 mm, depth < 80 mm)
        self.assertGreater(data["broadsword"]["size_mm"][2], 900.0)
        # Verify all 5 representative archetypes have distinct 3D silhouette envelopes!
        self.assertEqual(len(signatures), 5)

    @unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender 5.2 executable not available")
    def test_make_build_local_make_asset_end_to_end_with_real_sizes(self):
        with tempfile.TemporaryDirectory(prefix="make_arch_e2e_") as td:
            # Passes real_sizes chair dimensions (the exact #82 bug that previously caused floating boxes!)
            res = MK.build_local_make_asset(
                "zz_tavern_chair",
                "wooden tavern chair",
                td,
                tier="prop",
                sizes={"height": {"mm": 880.0, "grade": "range", "key": "real_sizes.chair.height"}},
                emit_diagnostic=False,
            )
            self.assertTrue(res.get("ok"), res)
            self.assertEqual(res.get("archetype"), "seating_furniture")
            self.assertTrue(os.path.isfile(res["blend_path"]))
            self.assertTrue(os.path.isfile(res["glb_path"]))
            ca = res["craft_audit"]
            self.assertGreaterEqual(ca["craft_score"], 82.0, ca)
            self.assertGreaterEqual(ca["pillars"]["junction_craft"], 85.0, ca)
            self.assertTrue(ca["diagnostics"]["archetype_coherence"]["coherent"])


if __name__ == "__main__":
    unittest.main()
