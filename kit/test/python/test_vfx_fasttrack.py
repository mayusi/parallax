"""Tests for VFX v3.2 Simple Combat Fast-Track, `vfx parity` CLI wiring, director_rules hygiene, and starter records.

Verifies:
  1. `"tier": "simple"` presets in kit/cmd/content.luau bypass multi-beat sceneGate, methodsGate, and stagesGate
     while STILL enforcing VfxValidate (particle/layer caps) and parityGate (Browser-to-Roblox parity contract).
  2. Complex, hero, and omitted-tier presets retain full 8-stage enforcement (sceneGate still blocks missing breakdown).
  3. `vfx parity` subcommand wiring in kit/cmd/content.luau invokes kit/vfx/parity_gate.py for both preset validation
     and `--compare <browser_dir> <studio_dir>`.
  4. kit/knowledge/vault/vfx/director_rules.json and kit/skills/parallax-vfx/SKILL.md load cleanly with zero private
     game/effect leaks and pass `director.py calibrate --evidence-only`.
  5. `python kit/vfx/starters.py --check` passes and starter presets nuke_v4 / techniques carry zero legacy keys.

Run: python -m pytest kit/test/python/test_vfx_fasttrack.py -q
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
CONTENT_LUAU = os.path.join(ROOT, "kit", "cmd", "content.luau")
DIRECTOR_RULES = os.path.join(ROOT, "kit", "knowledge", "vault", "vfx", "director_rules.json")
SKILL_MD = os.path.join(ROOT, "kit", "skills", "parallax-vfx", "SKILL.md")
STARTERS_PY = os.path.join(ROOT, "kit", "vfx", "starters.py")
LEGACY_PY = os.path.join(ROOT, "kit", "vfx", "legacy.py")
DIRECTOR_PY = os.path.join(ROOT, "kit", "vfx", "director.py")


def _run_lune(script_body: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Execute a small Luau snippet in ROOT/build so `require("../kit/cmd/content")` resolves cleanly."""
    build_dir = os.path.join(ROOT, "build")
    os.makedirs(build_dir, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix="_test_fasttrack_", suffix=".luau", dir=build_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(script_body)
        return subprocess.run(
            ["lune", "run", path, *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _make_vfx_fixture_dir(preset_name: str, preset_data: dict, with_refs_measured: bool = True) -> str:
    tmp = tempfile.mkdtemp(prefix="vfx_fasttrack_")
    textures = {
        "spark": {"grid": 1, "id": "rbxassetid://1", "fallback": "rbxasset://textures/particles/sparkles_main.dds"},
        "glow": {"grid": 1, "id": "rbxassetid://2", "fallback": "rbxasset://textures/particles/sparkles_main.dds"},
        "smoke": {"grid": 4, "id": "rbxassetid://3", "fallback": "rbxasset://textures/particles/smoke_main.dds"},
    }
    with open(os.path.join(tmp, "_textures.json"), "w", encoding="utf-8") as fh:
        json.dump(textures, fh)
    with open(os.path.join(tmp, "_meshes.json"), "w", encoding="utf-8") as fh:
        json.dump({}, fh)
    if with_refs_measured:
        os.makedirs(os.path.join(tmp, "refs_measured"), exist_ok=True)
    with open(os.path.join(tmp, f"{preset_name}.json"), "w", encoding="utf-8") as fh:
        json.dump(preset_data, fh, indent=2)
    return tmp


def _presets_step_result(fixture_dir: str) -> dict:
    lua = """
local process = require("@lune/process")
local serde = require("@lune/serde")
local Content = require("../kit/cmd/content")
local step = Content.vfxPresetsStep(process.args[1])
print(serde.encode("json", {
    ok = step.ok,
    tail = step.tail,
    summary = step.result and step.result.summary or "",
    next_action = step.result and step.result.next_action or "",
}))
"""
    proc = _run_lune(lua, fixture_dir.replace("\\", "/"))
    if proc.returncode != 0:
        raise AssertionError(f"lune exited {proc.returncode}:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    return json.loads(lines[-1])


def _valid_simple_spark(**overrides) -> dict:
    preset: dict = {
        "version": 3,
        "tier": "simple",
        "mode": "burst",
        "duration": 0.6,
        "layers": [
            {
                "name": "hit_burst",
                "kind": "sprite",
                "at": 0,
                "count": 20,
                "texture": "spark",
                "lifetime": [0.1, 0.25],
                "size": [[0, 1.0], [1, 0.0]],
                "color": [255, 220, 120],
                "lightEmission": 1,
                "speed": [10, 22],
                "drag": 4,
            }
        ],
    }
    preset.update(overrides)
    return preset


@unittest.skipIf(shutil.which("lune") is None, "lune is not installed")
class TestSimpleFastTrack(unittest.TestCase):
    """Simple Combat Fast-Track gating logic in kit/cmd/content.luau."""

    def test_simple_tier_bypasses_scene_methods_and_stages_gates(self):
        tmp = _make_vfx_fixture_dir("combat_spark", _valid_simple_spark(), with_refs_measured=True)
        try:
            res = _presets_step_result(tmp)
            self.assertTrue(res["ok"], f"expected simple preset to pass, got: {res}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_simple_tier_with_scene_field_also_bypasses_methods_and_stages(self):
        preset = _valid_simple_spark(scene={"set": "unapproved_set"})
        tmp = _make_vfx_fixture_dir("combat_spark_scene", preset, with_refs_measured=True)
        try:
            res = _presets_step_result(tmp)
            self.assertTrue(res["ok"], f"expected simple preset with scene to bypass methods/stages, got: {res}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_omitted_and_complex_and_hero_tiers_keep_full_scene_enforcement(self):
        for label, tier in (("omitted", None), ("complex", "complex"), ("hero", "hero")):
            preset = _valid_simple_spark()
            if tier is None:
                preset.pop("tier", None)
            else:
                preset["tier"] = tier
            tmp = _make_vfx_fixture_dir(f"spark_{label}", preset, with_refs_measured=True)
            try:
                res = _presets_step_result(tmp)
                self.assertFalse(res["ok"], f"tier={label} without scene breakdown must fail sceneGate")
                self.assertIn("no scene breakdown", res["tail"] + res["summary"])
            finally:
                shutil.rmtree(tmp, ignore_errors=True)

    def test_simple_tier_still_enforces_parity_gate(self):
        # Mesh with banned `seq` + `pivot: "base"` (and no refs_measured folder) must still fail parityGate.
        preset = _valid_simple_spark(
            layers=[
                {
                    "name": "bad_seq",
                    "kind": "mesh",
                    "shape": "seq",
                    "pivot": "base",
                    "at": 0,
                    "life": 0.4,
                    "params": {"seq": "s", "fps": 12},
                }
            ]
        )
        for with_refs in (True, False):
            tmp = _make_vfx_fixture_dir("bad_parity_simple", preset, with_refs_measured=with_refs)
            try:
                res = _presets_step_result(tmp)
                self.assertFalse(res["ok"], f"simple preset with parity violation must fail (with_refs={with_refs})")
                self.assertIn("parity:", res["tail"] + res["summary"])
            finally:
                shutil.rmtree(tmp, ignore_errors=True)

    def test_simple_tier_still_enforces_vfx_validate_caps(self):
        # Exceeding particle count cap (> 200) must still fail VfxValidate.
        preset = _valid_simple_spark()
        preset["layers"][0]["count"] = 999
        tmp = _make_vfx_fixture_dir("overcap_simple", preset, with_refs_measured=True)
        try:
            res = _presets_step_result(tmp)
            self.assertFalse(res["ok"], "simple preset exceeding particle count cap must fail VfxValidate")
            self.assertIn("200", res["tail"] + res["summary"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


@unittest.skipIf(shutil.which("lune") is None, "lune is not installed")
class TestVfxParityCliWiring(unittest.TestCase):
    """`vfx parity` subcommand wiring in kit/cmd/content.luau."""

    def test_cli_registration_exposes_vfx_parity_subcommand(self):
        lua = """
local serde = require("@lune/serde")
local Content = require("../kit/cmd/content")
local cmds = {}
local fakeCli = {
    command = function(group, name, usage, desc, fn)
        cmds[name] = { group = group, usage = usage, desc = desc, fn = fn }
    end,
}
Content.register(fakeCli, {})
local vfx = cmds["vfx"]
local codeUsage = vfx.fn({ "parity" })
print(serde.encode("json", {
    hasVfx = vfx ~= nil,
    hasParityInUsage = vfx ~= nil and string.find(vfx.usage, "vfx parity", 1, true) ~= nil,
    hasVfxParityFn = type(Content.vfxParity) == "function",
    usageExitCode = codeUsage,
}))
"""
        proc = _run_lune(lua)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        out = json.loads([ln for ln in proc.stdout.splitlines() if ln.strip()][-1])
        self.assertTrue(out["hasVfx"])
        self.assertTrue(out["hasParityInUsage"])
        self.assertTrue(out["hasVfxParityFn"])
        self.assertNotEqual(out["usageExitCode"], 0)

    def test_vfx_parity_preset_pass_and_fail(self):
        tmp = tempfile.mkdtemp(prefix="vfx_parity_cli_")
        try:
            good_path = os.path.join(tmp, "good.json")
            bad_path = os.path.join(tmp, "bad.json")
            with open(good_path, "w", encoding="utf-8") as fh:
                json.dump(_valid_simple_spark(), fh)
            bad = _valid_simple_spark(
                layers=[
                    {
                        "name": "bad_mesh",
                        "kind": "mesh",
                        "shape": "ring",
                        "at": 0,
                        "life": 0.4,
                        "erode": [0.5, 1.0],
                    }
                ]
            )
            with open(bad_path, "w", encoding="utf-8") as fh:
                json.dump(bad, fh)

            lua = """
local process = require("@lune/process")
local serde = require("@lune/serde")
local Content = require("../kit/cmd/content")
local goodCode = Content.vfxParity(process.args[1], {})
local badCode = Content.vfxParity(process.args[2], {})
print(serde.encode("json", { goodCode = goodCode, badCode = badCode }))
"""
            proc = _run_lune(lua, good_path.replace("\\", "/"), bad_path.replace("\\", "/"))
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            out = json.loads([ln for ln in proc.stdout.splitlines() if ln.strip()][-1])
            self.assertEqual(out["goodCode"], 0)
            self.assertNotEqual(out["badCode"], 0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_vfx_parity_compare_dirs_wired_to_parity_gate(self):
        tmp = tempfile.mkdtemp(prefix="vfx_parity_cmp_")
        try:
            br = os.path.join(tmp, "browser")
            st = os.path.join(tmp, "studio")
            os.makedirs(br)
            os.makedirs(st)
            img = Image.new("RGB", (64, 36), (40, 90, 140))
            img.save(os.path.join(br, "cine_000.png"))
            img.save(os.path.join(st, "cine_000.png"))
            preset_path = os.path.join(tmp, "spark.json")
            with open(preset_path, "w", encoding="utf-8") as fh:
                json.dump(_valid_simple_spark(), fh)
            diff_out = os.path.join(tmp, "diff.png")

            lua = """
local process = require("@lune/process")
local serde = require("@lune/serde")
local Content = require("../kit/cmd/content")
local code = Content.vfxParity(process.args[1], {
    "--compare", process.args[2], process.args[3],
    "--view", "cine",
    "--diff-out", process.args[4],
})
print(serde.encode("json", { code = code }))
"""
            proc = _run_lune(
                lua,
                preset_path.replace("\\", "/"),
                br.replace("\\", "/"),
                st.replace("\\", "/"),
                diff_out.replace("\\", "/"),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            out = json.loads([ln for ln in proc.stdout.splitlines() if ln.strip()][-1])
            self.assertEqual(out["code"], 0)
            self.assertTrue(os.path.isfile(diff_out), "expected --diff-out strip image to be written")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestDirectorRulesAndDocsHygiene(unittest.TestCase):
    """director_rules.json and SKILL.md load cleanly with zero private game/effect leaks."""

    FORBIDDEN_TOKENS = (
        "rasengan",
        "saiyan",
        "starblade",
        "hollow purple",
        "delaware",
        "ember_murmuration",
        "sumi_seal",
        "gravity_lance",
        "hoarfrost",
        "sandfall",
        "noctiluca",
    )

    def test_director_rules_loads_cleanly_with_all_rules_and_no_private_leaks(self):
        raw = open(DIRECTOR_RULES, encoding="utf-8").read()
        data = json.loads(raw)
        self.assertIsInstance(data.get("rules"), list)
        self.assertGreaterEqual(len(data["rules"]), 16)
        for rule in data["rules"]:
            self.assertTrue(rule.get("id"))
            self.assertTrue(rule.get("type"))
            self.assertTrue(rule.get("lesson"))
        lower = raw.lower()
        for tok in self.FORBIDDEN_TOKENS:
            self.assertNotIn(tok, lower, f"director_rules.json still contains private/historical name {tok!r}")

    def test_director_calibrate_evidence_only_passes(self):
        proc = subprocess.run(
            [sys.executable, DIRECTOR_PY, "calibrate", "--evidence-only"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        verdict = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(verdict["status"], "pass")

    def test_skill_md_has_no_private_leaks_and_documents_v32(self):
        text = open(SKILL_MD, encoding="utf-8").read()
        lower = text.lower()
        for tok in self.FORBIDDEN_TOKENS:
            self.assertNotIn(tok, lower, f"SKILL.md still contains private/historical name {tok!r}")
        for marker in ("vfx parity", "VfxShells", "VfxImpactV2", "VfxPool", "VfxInteract", "look_gate", "sim_fx", "Simple Combat Fast-Track"):
            self.assertIn(marker, text, f"SKILL.md missing v3.2 documentation for {marker!r}")


class TestStartersRecordAndLegacyClean(unittest.TestCase):
    """starters.py --check passes and updated starters carry zero legacy keys."""

    def test_starters_check_passes(self):
        proc = subprocess.run(
            [sys.executable, STARTERS_PY, "--check"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        verdict = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(verdict["status"], "pass")

    def test_nuke_v4_and_techniques_have_no_legacy_keys(self):
        proc = subprocess.run(
            [sys.executable, LEGACY_PY, "--effects", os.path.join(ROOT, "kit", "starter", "vfx"), "nuke_v4", "techniques"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        verdict = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(verdict["status"], "ok")
        self.assertEqual(verdict["presets"], [])


if __name__ == "__main__":
    unittest.main()
