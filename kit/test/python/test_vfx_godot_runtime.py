"""Validation & contract tests for the Godot 4 Live Runtime SDK (runtime/godot/addons/parallax/vfx/).

Verifies:
  1. All required addon files exist and are non-empty.
  2. plugin.cfg is valid INI with [plugin] metadata pointing at plugin.gd.
  3. GDScript files use Godot 4 typed declarations and match Parallax multi-POV parity math
     (edge_fade smoothstep(0.02, ...), pov_tilt clamped to 0.75, ground_lift) and 4-tier LOD
     (hero / mid / low / culled matching VfxPool.evaluateLOD).
  4. parallax_vfx_pov.gdshader declares `shader_type spatial;`, vertex/fragment entrypoints,
     balanced braces, flipbook/UV-scroll uniforms, and grazing-angle edge_fade.
  5. Stage script metadata/property consumption aligns with kit/engines/godot/vfx/compiler.py output
     and contains zero Roblox-specific identifiers.
  6. If `godot` or `godot4` is installed on PATH, executes `godot --headless --check-only` on a
     minimal project referencing the addon (gracefully skipped if Godot is not installed).

Run: python -m pytest kit/test/python/test_vfx_godot_runtime.py -q
"""

from __future__ import annotations

import configparser
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from kit.engines.godot.vfx.compiler import compile_preset_to_godot, validate_godot_tscn  # noqa: E402

ADDON_DIR = os.path.join(ROOT, "runtime", "godot", "addons", "parallax", "vfx")
REQUIRED_FILES = (
    "plugin.cfg",
    "plugin.gd",
    "parallax_vfx_pov.gd",
    "parallax_vfx_stage.gd",
    "parallax_vfx_pov.gdshader",
)
ROBLOX_FORBIDDEN = (
    "ReplicatedStorage",
    "EditableMesh",
    "ParticleEmitter",
    "SurfaceAppearance",
    "rbxassetid://",
)


def _read_addon(filename: str) -> str:
    path = os.path.join(ADDON_DIR, filename)
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class TestGodotRuntimeAddonStructure(unittest.TestCase):
    def test_all_required_addon_files_exist_and_are_non_empty(self):
        for fname in REQUIRED_FILES:
            path = os.path.join(ADDON_DIR, fname)
            self.assertTrue(os.path.isfile(path), f"missing Godot addon file: {path}")
            self.assertGreater(os.path.getsize(path), 32, f"Godot addon file unexpectedly small: {path}")

    def test_plugin_cfg_is_valid_ini_with_plugin_section(self):
        cfg = configparser.ConfigParser()
        cfg.read(os.path.join(ADDON_DIR, "plugin.cfg"), encoding="utf-8")
        self.assertTrue(cfg.has_section("plugin"))
        for key in ("name", "description", "author", "version", "script"):
            self.assertTrue(cfg.has_option("plugin", key), f"plugin.cfg missing key {key!r}")
            self.assertTrue(cfg.get("plugin", key).strip('" '), f"plugin.cfg empty value for {key!r}")
        self.assertEqual(cfg.get("plugin", "script").strip('"'), "plugin.gd")

    def test_plugin_gd_registers_and_unregisters_custom_types(self):
        src = _read_addon("plugin.gd")
        self.assertIn("@tool", src)
        self.assertIn("extends EditorPlugin", src)
        self.assertIn('add_custom_type("ParallaxVfxStage", "Node3D"', src)
        self.assertIn('remove_custom_type("ParallaxVfxStage")', src)

    def test_zero_roblox_leaks_in_godot_runtime_sdk(self):
        for fname in REQUIRED_FILES:
            src = _read_addon(fname)
            for forbidden in ROBLOX_FORBIDDEN:
                self.assertNotIn(forbidden, src, f"{fname} must not reference Roblox identifier {forbidden!r}")


class TestGodotPovAndStageScripts(unittest.TestCase):
    def test_pov_script_contains_exact_multi_pov_parity_math(self):
        src = _read_addon("parallax_vfx_pov.gd")
        for token in (
            "class_name ParallaxVfxPov",
            "extends Node",
            "smoothstep",
            "0.02",
            "0.75",
            "edge_fade",
            "pov_tilt",
            "ground_lift",
            "compute_edge_fade_factor",
            "compute_pov_tilt_basis",
            "compute_ground_lift_y",
            "apply_to_node",
        ):
            self.assertIn(token, src, f"parallax_vfx_pov.gd missing {token!r}")
        # Verify typed Godot 4 function signatures
        self.assertRegex(src, r"static func compute_edge_fade_factor\([^)]*\)\s*->\s*float:")
        self.assertRegex(src, r"static func compute_pov_tilt_basis\([^)]*\)\s*->\s*Dictionary:")
        self.assertRegex(src, r"static func compute_ground_lift_y\([^)]*\)\s*->\s*float:")

    def test_stage_script_contains_beat_clock_lod_and_compiler_alignment(self):
        src = _read_addon("parallax_vfx_stage.gd")
        for token in (
            "class_name ParallaxVfxStage",
            "extends Node3D",
            "func play(",
            "func seek(",
            "func pause(",
            "func stop(",
            "evaluate_lod",
            "should_step",
            '"hero"',
            '"mid"',
            '"low"',
            '"culled"',
            "ParallaxVfxPov",
            "AnimationPlayer",
            "vfx_node_type",
            "vfx_start",
            "vfx_duration",
            "parallax_layer_kind",
            "parallax_at",
            "parallax_life",
            "parallax_shell",
            "parallax_edge_fade",
            "parallax_pov_tilt",
            "parallax_ground_lift",
            "parallax_flipbook",
            "parallax_scroll_uv",
        ):
            self.assertIn(token, src, f"parallax_vfx_stage.gd missing {token!r}")
        self.assertRegex(src, r"static func evaluate_lod\([^)]*\)\s*->\s*Dictionary:")
        # Match VfxPool.evaluateLOD distance & FPS thresholds
        for num in ("45.0", "120.0", "260.0", "60.0", "30.0", "15.0"):
            self.assertIn(num, src, f"parallax_vfx_stage.gd missing LOD threshold {num}")

    def test_pov_gdshader_is_syntactically_well_formed(self):
        src = _read_addon("parallax_vfx_pov.gdshader")
        self.assertTrue(src.lstrip().startswith("shader_type spatial;"))
        self.assertEqual(src.count("{"), src.count("}"), "unbalanced braces in parallax_vfx_pov.gdshader")
        for token in (
            "void vertex()",
            "void fragment()",
            "uniform float edge_fade",
            "uniform float pov_tilt",
            "uniform float ground_lift",
            "uniform vec2 uv_scroll",
            "uniform vec2 flipbook_grid",
            "uniform float flipbook_frame",
            "smoothstep(0.02",
            "ALBEDO =",
            "ALPHA =",
        ):
            self.assertIn(token, src, f"parallax_vfx_pov.gdshader missing {token!r}")

    def test_stage_aligns_with_compiler_emitted_tscn_and_tres(self):
        preset = {
            "version": 3,
            "duration": 1.2,
            "layers": [
                {
                    "name": "ring_shell",
                    "kind": "mesh",
                    "shell": "shockwave_ring",
                    "at": 0.1,
                    "life": 0.6,
                    "material": "Neon",
                    "color": [80, 200, 255],
                    "scroll": [0.2, 0.0],
                },
                {
                    "name": "sparks",
                    "kind": "sprite",
                    "at": 0.15,
                    "life": 0.4,
                    "count": 16,
                    "lifetime": [0.2, 0.4],
                },
                {
                    "name": "flash_light",
                    "kind": "light",
                    "at": 0.1,
                    "life": 0.3,
                    "range": 18,
                    "brightness": 4,
                },
                {
                    "name": "hit_post",
                    "kind": "impact",
                    "at": 0.1,
                    "life": 0.08,
                },
            ],
        }
        compiled = compile_preset_to_godot(preset, name="sdk_check")
        self.assertEqual(validate_godot_tscn(compiled["tscn"]), [])
        stage_src = _read_addon("parallax_vfx_stage.gd")
        # Compiler emits AnimationPlayer with "play", shader_parameter/opacity, uv_scroll, metadata/vfx_node_type
        self.assertIn('[node name="AnimationPlayer" type="AnimationPlayer"', compiled["tscn"])
        self.assertIn('resource_name = "play"', compiled["tscn"])
        self.assertIn("shader_parameter/opacity", compiled["tscn"])
        self.assertIn("metadata/vfx_node_type", compiled["tscn"])
        self.assertIn('get_node_or_null("AnimationPlayer")', stage_src)
        self.assertIn('"opacity"', stage_src)
        self.assertIn('"uv_scroll"', stage_src)
        self.assertIn('"vfx_node_type"', stage_src)


class TestGodotHeadlessCliCheck(unittest.TestCase):
    def test_godot_headless_check_only_if_installed(self):
        godot = shutil.which("godot4") or shutil.which("godot")
        if not godot:
            self.skipTest("godot / godot4 not installed on PATH")
        with tempfile.TemporaryDirectory(prefix="parallax_godot_chk_") as tmp:
            with open(os.path.join(tmp, "project.godot"), "w", encoding="utf-8") as fh:
                fh.write('config_version=5\n\n[application]\nconfig/name="ParallaxVfxCheck"\n')
            dst = os.path.join(tmp, "addons", "parallax", "vfx")
            shutil.copytree(ADDON_DIR, dst)
            for script in ("parallax_vfx_pov.gd", "parallax_vfx_stage.gd"):
                proc = subprocess.run(
                    [godot, "--headless", "--check-only", "--path", tmp, "--script", f"res://addons/parallax/vfx/{script}"],
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, f"godot --check-only failed for {script}:\n{proc.stdout}\n{proc.stderr}")


if __name__ == "__main__":
    unittest.main()
