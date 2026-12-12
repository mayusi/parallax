"""Unit tests for kit/vfx/shell_library.py static MeshPart shell generator."""

import json
import os
import struct
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(HERE, "..", "..", "vfx"))
import shell_library as SL  # noqa: E402
from kit.engines.roblox.vfx import manifest as RM  # noqa: E402


EXPECTED_SHELLS = (
    "slash_crescent",
    "slash_double_arc",
    "slash_thrust_lance",
    "beam_cone",
    "beam_cylinder_ribbed",
    "shockwave_ring",
    "shockwave_dome",
    "shockwave_torus",
    "vortex_spiral",
    "lightning_bolt",
    "aura_crown",
    "ground_crack_disc",
    "ground_crater_bowl",
    "impact_starburst",
    "energy_sphere_layered",
    "wind_ribbon_wrap",
    "crystal_spire_cluster",
    "claw_rake_triple",
    "wave_crest_curl",
    "meteor_boulder",
    "tendril_whip",
    "chain_link_helix",
    "portal_rift_tear",
    "shield_hex_dome",
    "wing_feather_fan",
    "flame_lick_crown",
    "slash_smear_ribbon",
    "rift_curtain_tear",
    "ornate_incense_censer",
    "spiral_torsion_ribbons",
    "water_bore_crest",
    "water_crescent_wave",
    "water_splash_crown",
    "vortex_lance_helix",
    "crescent_slash_blade",
    "hex_aegis_buckler",
    "lotus_petal_bloom",
    "glacial_crystal_cluster",
    "origami_crane_folded",
    "time_mirror_shards",
    "cymatic_wave_lens",
    "void_singularity_horizon",
    "marionette_crossbar_3d",
    "glitch_rift_shard",
    "abyssal_jelly_bell",
    "ferrofluid_spike_crown",
    "cathedral_rose_window",
    "orrery_armillary_rings",
    "kintsugi_vessel_shards",
    "aurora_curtain_ribbon",
    "clockwork_butterfly_wing",
    "basalt_hex_pillars",
    "mycelium_canopy_cluster",
    "leviathan_dragon_head",
    "leviathan_spine_seg",
    "chain_link_spiked",
)


class TestShellLibrary(unittest.TestCase):
    def test_build_and_verify_all_56_canonical_shells(self):
        self.assertEqual(len(EXPECTED_SHELLS), 56)
        self.assertEqual(tuple(SL.SHELL_DEFS.keys()), EXPECTED_SHELLS)
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, "shells")
            reg_path = os.path.join(tmp, "_shells.json")
            res = SL.build_shells(out_dir=out_dir, registry_path=reg_path)
            self.assertEqual(res["status"], "pass", res)
            self.assertEqual(len(res["shells"]), 56)

            ver = SL.verify_registry(registry_path=reg_path)
            self.assertEqual(ver["status"], "pass", ver)

            with open(reg_path, encoding="utf-8") as fh:
                manifest = json.load(fh)
            for name in EXPECTED_SHELLS:
                entry = manifest["shells"][name]
                self.assertTrue(entry["doubleSided"])
                self.assertGreater(entry["tris"], 0)
                self.assertLessEqual(entry["tris"], 10000)
                self.assertEqual(len(entry["native"]), 3)
                self.assertTrue(all(d > 0 for d in entry["native"]))
                self.assertTrue(os.path.isfile(entry["file"]))
                # Parse OBJ to validate vertex/UV bounds and triangle indices
                verts, uvs, faces = 0, [], 0
                with open(entry["file"], encoding="utf-8") as obj:
                    for line in obj:
                        if line.startswith("v "):
                            verts += 1
                        elif line.startswith("vt "):
                            _, su, sv = line.split()
                            u, v = float(su), float(sv)
                            self.assertGreaterEqual(u, 0.0)
                            self.assertLessEqual(u, 1.0)
                            self.assertGreaterEqual(v, 0.0)
                            self.assertLessEqual(v, 1.0)
                            uvs.append((u, v))
                        elif line.startswith("f "):
                            faces += 1
                self.assertEqual(verts, entry["verts"])
                self.assertEqual(len(uvs), verts)
                self.assertEqual(faces, entry["tris"])

    def test_unknown_shell_fails_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = SL.build_shells(["nonexistent_shell"], out_dir=tmp, registry_path=os.path.join(tmp, "_shells.json"))
            self.assertEqual(res["status"], "fail")

    def test_blender_fbx_flag_graceful_without_blender_and_records_fbx_when_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, "shells")
            reg_path = os.path.join(tmp, "_shells.json")
            with mock.patch.object(SL, "find_blender", return_value=None):
                res = SL.build_shells(["slash_crescent"], out_dir=out_dir, registry_path=reg_path, use_blender=True)
                self.assertEqual(res["status"], "pass")
                self.assertEqual(res["fbx_exported"], [])
                self.assertTrue(any("blender not found" in w for w in res["warnings"]))

            def fake_export(obj_p, fbx_p, blender_exe=None):
                with open(fbx_p, "wb") as fh:
                    fh.write(b"Kaydara FBX Binary  \x00")
                return True, fbx_p

            with mock.patch.object(SL, "find_blender", return_value="/fake/blender"), mock.patch.object(
                SL, "export_fbx_via_blender", side_effect=fake_export
            ):
                res2 = SL.build_shells(["slash_crescent"], out_dir=out_dir, registry_path=reg_path, use_blender=True)
                self.assertEqual(res2["status"], "pass")
                self.assertEqual(len(res2["fbx_exported"]), 1)
                self.assertTrue(os.path.isfile(res2["fbx_exported"][0]))
                with open(reg_path, encoding="utf-8") as fh:
                    manifest = json.load(fh)
                self.assertEqual(manifest["shells"]["slash_crescent"]["fbx"], res2["fbx_exported"][0])

    def test_generate_all_glb_and_fbx_and_preserve_asset_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, "shells")
            reg_path = os.path.join(tmp, "_shells.json")

            # Pre-seed an existing assetId to verify generate_all preserves it
            os.makedirs(tmp, exist_ok=True)
            with open(reg_path, "w", encoding="utf-8") as fh:
                json.dump(
                    {"schema": 1, "shells": {"slash_crescent": {"name": "slash_crescent", "assetId": "rbxassetid://123456789"}}},
                    fh,
                )

            res = SL.generate_all(out_dir=out_dir, registry_path=reg_path, formats=("obj", "glb", "fbx"), use_blender=False)
            self.assertEqual(res["status"], "pass", res)
            self.assertEqual(len(res["glb_exported"]), 56)
            self.assertEqual(len(res["fbx_exported"]), 56)

            ver = SL.verify_registry(registry_path=reg_path)
            self.assertEqual(ver["status"], "pass", ver)

            with open(reg_path, encoding="utf-8") as fh:
                manifest = json.load(fh)
            self.assertEqual(manifest["shells"]["slash_crescent"]["assetId"], "rbxassetid://123456789")

            for name in EXPECTED_SHELLS:
                entry = manifest["shells"][name]
                self.assertEqual(SL.validate_glb(entry["glb"]), [], name)
                self.assertEqual(SL.validate_fbx(entry["fbx"]), [], name)

                # Inspect GLB binary header + JSON chunk directly
                raw = open(entry["glb"], "rb").read()
                magic, version, total_len = struct.unpack_from("<4sII", raw, 0)
                self.assertEqual(magic, b"glTF")
                self.assertEqual(version, 2)
                self.assertEqual(total_len, len(raw))
                j_len, j_type = struct.unpack_from("<II", raw, 12)
                self.assertEqual(j_type, 0x4E4F534A)
                gltf = json.loads(raw[20 : 20 + j_len].decode("utf-8"))
                pos_acc = gltf["accessors"][0]
                self.assertEqual(pos_acc["count"], entry["verts"])
                self.assertEqual(len(pos_acc["min"]), 3)
                self.assertEqual(len(pos_acc["max"]), 3)
                self.assertEqual(gltf["accessors"][3]["count"], entry["tris"] * 3)
                self.assertTrue(gltf["materials"][0]["doubleSided"])

    def test_manifest_verify_ids_and_strict_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, "shells")
            reg_path = os.path.join(tmp, "_shells.json")
            model_path = os.path.join(tmp, "VfxShells.model.json")
            SL.generate_all(out_dir=out_dir, registry_path=reg_path, formats=("obj",))

            # Missing IDs: --verify-ids passes with warning, --strict-publish fails non-zero
            rc_warn = RM.main(["--registry", reg_path, "--out", model_path, "--require-all", "--verify-ids"])
            self.assertEqual(rc_warn, 0)
            rc_strict_fail = RM.main(["--registry", reg_path, "--require-all", "--strict-publish"])
            self.assertEqual(rc_strict_fail, 1)

            # Populate all 25 assetIds: --strict-publish passes with uploaded_count == 25
            doc = json.load(open(reg_path, encoding="utf-8"))
            for idx, name in enumerate(EXPECTED_SHELLS, start=1001):
                doc["shells"][name]["assetId"] = f"rbxassetid://{idx}"
            with open(reg_path, "w", encoding="utf-8") as fh:
                json.dump(doc, fh)

            model = RM.emit_rojo_shell_model(reg_path, out_path=model_path, require_all_canonical=True)
            rep = RM.verify_shell_ids(model)
            self.assertEqual(rep["uploaded_count"], 56)
            self.assertEqual(rep["missing_ids"], [])
            # Verify Rojo 7 schema: Attributes is a sibling of Properties, not nested inside Properties
            for ch in model["Children"]:
                self.assertIn("Attributes", ch)
                self.assertNotIn("Attributes", ch["Properties"])
            rc_strict_pass = RM.main(["--registry", reg_path, "--require-all", "--strict-publish"])
            self.assertEqual(rc_strict_pass, 0)

    def test_zero_degenerate_triangles_and_verify_catches_zero_area_faces(self):
        for name, spec in SL.SHELL_DEFS.items():
            geo = spec["builder"]()
            self.assertEqual(geo.count_degenerate_tris(), 0, f"{name} has degenerate zero-area tris")

        # Verify verify_registry() fails loudly if an .obj contains a collapsed zero-area triangle
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, "shells")
            reg_path = os.path.join(tmp, "_shells.json")
            SL.build_shells(out_dir=out_dir, registry_path=reg_path)
            ok_ver = SL.verify_registry(registry_path=reg_path)
            self.assertEqual(ok_ver["status"], "pass")
            self.assertEqual(ok_ver["degenerate_tris"], 0)

            bad_obj = os.path.join(out_dir, "shockwave_dome.obj")
            with open(bad_obj, "w", encoding="utf-8") as fh:
                fh.write("v 0 0 0\nv 0 0 0\nv 1 0 0\nvt 0 0\nvt 0 0\nvt 1 0\nf 1/1 2/2 3/3\n")
            bad_ver = SL.verify_registry(registry_path=reg_path)
            self.assertEqual(bad_ver["status"], "fail")
            self.assertGreater(bad_ver["degenerate_tris"], 0)
            self.assertTrue(any("degenerate" in p for p in bad_ver["problems"]), bad_ver["problems"])

    def test_repo_registry_contains_all_25_verified_shells(self):
        reg_path = os.path.join(ROOT, "assets", "effects", "_shells.json")
        self.assertTrue(os.path.isfile(reg_path))
        with open(reg_path, encoding="utf-8") as fh:
            manifest = json.load(fh)
        for name in EXPECTED_SHELLS:
            self.assertIn(name, manifest["shells"])
            entry = manifest["shells"][name]
            self.assertIn("glb", entry)
            self.assertIn("fbx", entry)
            self.assertEqual(SL.validate_glb(os.path.join(ROOT, entry["glb"])), [], name)
            self.assertEqual(SL.validate_fbx(os.path.join(ROOT, entry["fbx"])), [], name)
        model_path = os.path.join(ROOT, "src", "vfx", "VfxShells.model.json")
        self.assertTrue(os.path.isfile(model_path))
        model = json.load(open(model_path, encoding="utf-8"))
        self.assertEqual(RM.validate_rojo_shell_model(model), [])


if __name__ == "__main__":
    unittest.main()
