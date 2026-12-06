"""Tests for core/vfx vs engines/roblox & engines/godot boundary, neutral IR, and per-preset VFX clock scoping."""

import json
import os
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))

from kit.core.vfx import ir as core_ir  # noqa: E402
from kit.core.vfx import parity as core_parity  # noqa: E402
from kit.core.vfx import shells as core_shells  # noqa: E402
from kit.engines.godot.vfx import compiler as godot_compiler  # noqa: E402
from kit.engines.roblox.vfx import manifest as rbx_manifest  # noqa: E402
import lanecheck as LC  # noqa: E402


ROBLOX_FORBIDDEN_IN_CORE = (
    "rojo",
    "rbxassetid",
    "surfaceappearance",
    "meshpart",
    "particleemitter",
    "editablemesh",
    "cframe",
)

ROBLOX_FORBIDDEN_IN_IR = (
    "roblox",
    "rojo",
    "rbxassetid",
    "surfaceappearance",
    "meshpart",
    "particleemitter",
    "editablemesh",
    "cframe",
    "colorcorrectioneffect",
    "smoothplastic",
    "forcefield",
)


class TestCoreVsEnginesBoundary(unittest.TestCase):
    def test_core_vfx_has_no_roblox_engine_references(self):
        core_dir = os.path.join(ROOT, "kit", "core", "vfx")
        py_files = [fn for fn in os.listdir(core_dir) if fn.endswith(".py")]
        self.assertIn("ir.py", py_files)
        for fn in py_files:
            text = open(os.path.join(core_dir, fn), encoding="utf-8").read().lower()
            for token in ROBLOX_FORBIDDEN_IN_CORE:
                self.assertNotIn(token, text, f"{fn} leaked engine token {token!r}")

    def test_core_exports_and_roblox_16_shell_rojo_model_emission(self):
        self.assertTrue(callable(core_parity.validate_preset))
        self.assertTrue(callable(core_shells.build_shells))
        self.assertTrue(callable(core_ir.compile_preset_to_ir))
        with tempfile.TemporaryDirectory() as tmp:
            reg = os.path.join(tmp, "_shells.json")
            core_shells.build_shells(out_dir=os.path.join(tmp, "objs"), registry_path=reg)
            out_model = os.path.join(tmp, "VfxShells.model.json")
            model = rbx_manifest.emit_rojo_shell_model(registry_path=reg, out_path=out_model, require_all_canonical=True)
            self.assertEqual(model["Name"], "VfxShells")
            self.assertEqual(model["ClassName"], "Folder")
            self.assertEqual(len(model["Children"]), 16)
            self.assertEqual(rbx_manifest.validate_rojo_shell_model(model), [])
            self.assertTrue(os.path.isfile(out_model))

            parsed = json.load(open(out_model, encoding="utf-8"))
            emitted_names = [ch["Name"] for ch in parsed["Children"]]
            self.assertEqual(tuple(emitted_names), rbx_manifest.CANONICAL_SHELL_NAMES)
            for ch in parsed["Children"]:
                self.assertEqual(ch["ClassName"], "MeshPart")
                self.assertTrue(ch["Properties"]["DoubleSided"])
                self.assertTrue(ch["Properties"]["Anchored"])
                self.assertFalse(ch["Properties"]["CanCollide"])

    def test_rojo_manifest_rejects_incomplete_registry_when_strict(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = os.path.join(tmp, "_shells.json")
            core_shells.build_shells(["slash_crescent"], out_dir=os.path.join(tmp, "objs"), registry_path=reg)
            with self.assertRaises(ValueError):
                rbx_manifest.emit_rojo_shell_model(registry_path=reg, require_all_canonical=True)

    def test_neutral_vfx_ir_compiles_v3_preset_with_zero_roblox_names(self):
        preset = {
            "version": 3,
            "mode": "burst",
            "duration": 1.6,
            "palette": {"core": [255, 220, 120], "rim": [80, 190, 255]},
            "points": {"origin": [0.0, 1.5, 0.0], "target": [0.0, 1.5, -10.0]},
            "layers": [
                {
                    "name": "slash_arc",
                    "kind": "mesh",
                    "shell": "slash_double_arc",
                    "material": "Neon",
                    "point": "origin",
                    "at": 0.0,
                    "life": 0.45,
                    "color": "core",
                    "scale": [[0, [1, 1, 1]], [1, [3.2, 3.2, 3.2]]],
                    "transparency": [[0, 0.0], [1, 1.0]],
                    "scroll": [2.0, 0.0],
                },
                {
                    "name": "energy_shell",
                    "kind": "mesh",
                    "shell": "energy_sphere_layered",
                    "material": "ForceField",
                    "point": "origin",
                    "at": 0.05,
                    "life": 0.6,
                    "color": "rim",
                    "transparency": [[0, 0.1], [1, 1.0]],
                },
                {
                    "name": "hit_sparks",
                    "kind": "sprite",
                    "point": "origin",
                    "at": 0.02,
                    "life": 0.5,
                    "burst": 28,
                    "lifetime": [0.25, 0.55],
                    "speed": [6.0, 14.0],
                    "color": [[0, [255, 255, 220]], [1, [255, 110, 40]]],
                    "lightEmission": 1.0,
                    "lit": {"top": "spark_lit_top", "left": "spark_lit_left"},
                },
                {
                    "name": "flash_omni",
                    "kind": "light",
                    "point": "origin",
                    "at": 0.0,
                    "life": 0.35,
                    "color": "core",
                    "range": 24,
                    "brightness": [[0, 4.5], [1, 0.0]],
                },
                {
                    "name": "impact_boom",
                    "kind": "sound",
                    "at": 0.0,
                    "life": 0.8,
                    "sound": "slash_hit",
                    "volume": 0.9,
                },
            ],
        }
        shells_path = os.path.join(ROOT, "assets", "effects", "_shells.json")
        ir_doc = core_ir.compile_preset_to_ir(preset, name="blade_combo", shells=shells_path)
        self.assertEqual(ir_doc["schema"], 1)
        self.assertEqual(core_ir.validate_ir(ir_doc), [])
        self.assertEqual(len(ir_doc["layers"]), 5)
        self.assertIn("slash_double_arc", ir_doc["shells_used"])
        self.assertIn("energy_sphere_layered", ir_doc["shells_used"])

        serialized = json.dumps(ir_doc).lower()
        for tok in ROBLOX_FORBIDDEN_IN_IR:
            self.assertNotIn(tok, serialized, f"IR leaked engine token {tok!r}")

        # Verify Godot 4 compiler emits valid .tscn + .tres files
        with tempfile.TemporaryDirectory() as tmp:
            res = godot_compiler.compile_ir_to_godot(ir_doc, out_dir=tmp)
            tscn = res["tscn"]
            self.assertEqual(godot_compiler.validate_godot_tscn(tscn), [])
            self.assertIn("[gd_scene ", tscn)
            self.assertIn('type="MeshInstance3D"', tscn)
            self.assertIn('type="GPUParticles3D"', tscn)
            self.assertIn('type="OmniLight3D"', tscn)
            self.assertIn('type="AudioStreamPlayer3D"', tscn)
            self.assertIn('type="AnimationPlayer"', tscn)
            self.assertIn("slash_double_arc.obj", tscn)
            self.assertTrue(os.path.isfile(res["files"]["scene"]))

            self.assertGreaterEqual(len(res["materials"]), 3)
            for fname, mtext in res["materials"].items():
                self.assertEqual(godot_compiler.validate_godot_tres(mtext), [], fname)
                self.assertTrue(os.path.isfile(os.path.join(tmp, fname)))

    def test_godot_compiler_handles_starter_nuke_v4_preset(self):
        nuke_path = os.path.join(ROOT, "kit", "starter", "vfx", "nuke_v4.json")
        shells_path = os.path.join(ROOT, "assets", "effects", "_shells.json")
        with open(nuke_path, encoding="utf-8") as fh:
            preset = json.load(fh)
        res = godot_compiler.compile_preset_to_godot(preset, name="nuke_v4", shells=shells_path)
        self.assertEqual(core_ir.validate_ir(res["ir"]), [])
        self.assertEqual(godot_compiler.validate_godot_tscn(res["tscn"]), [])
        for fname, mtext in res["materials"].items():
            self.assertEqual(godot_compiler.validate_godot_tres(mtext), [], fname)

    def test_godot_validators_catch_malformed_resources(self):
        bad_tscn = '[gd_scene load_steps=99 format=3]\n[node name="Root" type="Node3D"]\nmesh = SubResource("Missing_1")\n'
        probs = godot_compiler.validate_godot_tscn(bad_tscn)
        self.assertTrue(any("load_steps" in p for p in probs), probs)
        self.assertTrue(any("Missing_1" in p for p in probs), probs)

        bad_tres = '[gd_resource type="ShaderMaterial" load_steps=2 format=3]\n[resource]\nshader = SubResource("Nope")\n'
        tprobs = godot_compiler.validate_godot_tres(bad_tres)
        self.assertTrue(any("Nope" in p for p in tprobs), tprobs)


class TestPerPresetVfxClocks(unittest.TestCase):
    def test_expired_preset_does_not_lock_out_unrelated_vfx_presets(self):
        with tempfile.TemporaryDirectory() as tmp:
            keep = LC.ROOT
            LC.ROOT = tmp
            try:
                vfx_dir = os.path.join(tmp, "assets", "effects")
                os.makedirs(vfx_dir, exist_ok=True)
                with open(os.path.join(vfx_dir, "expired_fx.json"), "w", encoding="utf-8") as fh:
                    json.dump({"layers": [{"kind": "sprite"}]}, fh)
                with open(os.path.join(vfx_dir, "fresh_fx.json"), "w", encoding="utf-8") as fh:
                    json.dump({"layers": [{"kind": "sprite"}]}, fh)

                past = time.time() - 3600
                self.assertFalse(LC.prebuild("vfx", "expired_fx", vfx_dir, tier="simple", now=past)[0])
                # Mutate expired_fx past its 10m budget
                with open(os.path.join(vfx_dir, "expired_fx.json"), "w", encoding="utf-8") as fh:
                    json.dump({"layers": [{"kind": "sprite"}, {"kind": "light"}]}, fh)

                # Individual prebuild on expired_fx still stops
                self.assertTrue(LC.prebuild("vfx", "expired_fx", vfx_dir)[0])
                # Individual prebuild on unrelated fresh_fx succeeds
                self.assertFalse(LC.prebuild("vfx", "fresh_fx", vfx_dir)[0])
                # Lane-wide prebuild_all with per_preset=True skips expired_fx without failing fresh_fx
                stop, _summary, _act, lines = LC.prebuild_all("vfx", "", per_preset=True)
                self.assertFalse(stop)
                self.assertTrue(any("SKIP" in ln and "expired_fx" in ln for ln in lines), lines)
            finally:
                LC.ROOT = keep


if __name__ == "__main__":
    unittest.main()
