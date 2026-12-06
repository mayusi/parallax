"""test_starter_worlds.py — End-to-end Python validation of the 3 turnkey starter worlds
in examples/worlds/: JSON schema, MIT-safety, style-pack references, real Lune World.compile
output audited by nav_audit (R6 + R15 traversal & per-cell perf budgets) and hlod_baker
(<= 2000 tris/cell, <= 2048 studs/axis, PBR skyline atlas).
"""

import importlib.util
import json
import os
import re
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
WORLD_DIR = os.path.join(REPO_ROOT, "kit", "world")
STYLE_PACK_DIR = os.path.join(WORLD_DIR, "style_packs")
EXAMPLES_DIR = os.path.join(REPO_ROOT, "examples", "worlds")

STARTER_WORLDS = [
    {
        "name": "HarborKeep",
        "file": "HarborKeep.json",
        "style": "medieval_stone",
        "min_stairs": 1,
        "min_ramps": 0,
        "min_doorways": 1,
    },
    {
        "name": "KyotoShrine",
        "file": "KyotoShrine.json",
        "style": "japanese_timber",
        "min_stairs": 2,
        "min_ramps": 1,
        "min_doorways": 1,
    },
    {
        "name": "NeonDistrict",
        "file": "NeonDistrict.json",
        "style": "cyberpunk_concrete",
        "min_stairs": 2,
        "min_ramps": 1,
        "min_doorways": 1,
    },
]

FORBIDDEN_PATTERNS = [
    r"(?i)c:\\users\\",
    r"(?i)/users/",
    r"(?i)elden\s*ring",
    r"(?i)lands\s*between",
    r"(?i)erdtree",
    r"(?i)miyazaki",
    r"(?i)fromsoftware",
    r"(?i)one\s*piece",
    r"(?i)blox\s*fruits",
    r"(?i)grand\s*piece",
    r"(?i)cyberpunk\s*2077",
    r"(?i)night\s*city",
    r"(?i)genshin",
    r"(?i)naruto",
    r"(?i)demon\s*slayer",
    r"(?i)bleach",
]


def _load_world_module(mod_name, filename):
    path = os.path.join(WORLD_DIR, filename)
    spec = importlib.util.spec_from_file_location(f"starter_test_{mod_name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


NA = _load_world_module("nav_audit", "nav_audit.py")
HB = _load_world_module("hlod_baker", "hlod_baker.py")


def _compile_starter_worlds_with_lune(td):
    """Compile all 3 examples/worlds/*.json via the real Luau World.compile into temp JSON files."""
    rel_world = os.path.relpath(os.path.join(REPO_ROOT, "kit", "lib", "world"), td).replace("\\", "/")
    if not rel_world.startswith("."):
        rel_world = "./" + rel_world

    script_path = os.path.join(td, "compile_starters.luau")
    script = f'''
local fs = require("@lune/fs")
local process = require("@lune/process")
local serde = require("@lune/serde")
local World = require("{rel_world}")

local outDir = process.args[1]
for i = 2, #process.args do
\tlocal bpPath = process.args[i]
\tlocal bp = serde.decode("json", fs.readFile(bpPath))
\tlocal _, parts, issues, extras = World.compile(bp)
\tlocal errs = {{}}
\tfor _, iss in issues do
\t\tif iss.severity == "error" then
\t\t\ttable.insert(errs, iss.path .. ": " .. iss.message)
\t\tend
\tend
\tif #errs > 0 then
\t\terror("World.compile failed for " .. bp.name .. ": " .. table.concat(errs, "; "))
\tend
\tlocal flat = {{}}
\tfor _, p in parts do
\t\ttable.insert(flat, {{
\t\t\tname = p.name,
\t\t\tsize = p.size,
\t\t\tpos = p.pos,
\t\t\trot = p.rot,
\t\t\tcolor = p.color,
\t\t\ttransparency = p.transparency,
\t\t\tshape = p.shape,
\t\t\tspawn = p.spawn,
\t\t\tclass = p.class,
\t\t\tcollide = p.collide,
\t\t\tmaterial = p.material,
\t\t\tbackdrop = p.backdrop,
\t\t\tmesh = p.mesh,
\t\t\tmeshCollide = p.meshCollide,
\t\t\tcastShadow = p.castShadow,
\t\t\tchildren = p.children,
\t\t}})
\tend
\tlocal payload = {{
\t\tname = bp.name,
\t\tstyle = bp.style,
\t\tparts = flat,
\t\tfits = extras and extras.fits or {{}},
\t\thlod = extras and extras.hlod or nil,
\t\tterrain = {{ ground = {{}}, solids = {{}}, water = {{}} }},
\t}}
\tfs.writeFile(outDir .. "/" .. bp.name .. ".compiled.json", serde.encode("json", payload))
end
'''
    with open(script_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(script)

    out_dir = os.path.join(td, "compiled")
    os.makedirs(out_dir, exist_ok=True)
    bp_paths = [os.path.join(EXAMPLES_DIR, entry["file"]) for entry in STARTER_WORLDS]
    cmd = ["lune", "run", script_path, out_dir, *bp_paths]
    proc = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"lune compile failed ({proc.returncode}): {proc.stderr}\n{proc.stdout}")

    compiled = {}
    for entry in STARTER_WORLDS:
        out_file = os.path.join(out_dir, f"{entry['name']}.compiled.json")
        with open(out_file, encoding="utf-8") as fh:
            compiled[entry["name"]] = json.load(fh)
    return compiled


class StarterWorldsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.compiled = _compile_starter_worlds_with_lune(cls._td.name)

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    def test_blueprints_valid_json_mit_safe_and_valid_style_packs(self):
        available_styles = {
            os.path.splitext(fn)[0]
            for fn in os.listdir(STYLE_PACK_DIR)
            if fn.endswith(".json")
        }
        self.assertGreaterEqual(len(available_styles), 6)

        for entry in STARTER_WORLDS:
            bp_path = os.path.join(EXAMPLES_DIR, entry["file"])
            self.assertTrue(os.path.isfile(bp_path), f"Missing starter blueprint {bp_path}")
            raw_text = open(bp_path, encoding="utf-8").read()

            for pat in FORBIDDEN_PATTERNS:
                self.assertIsNone(
                    re.search(pat, raw_text),
                    f"{entry['file']} matched forbidden non-MIT/private pattern {pat}",
                )

            bp = json.loads(raw_text)
            self.assertEqual(bp["name"], entry["name"])
            self.assertEqual(bp["style"], entry["style"])
            self.assertIn(bp["style"], available_styles)
            self.assertIn("lighting", bp)
            self.assertIn("dof", bp)
            self.assertIn("lightingZones", bp)
            self.assertGreaterEqual(len(bp["lightingZones"]), 2)
            self.assertIn("hlod", bp)
            self.assertLessEqual(bp["hlod"]["maxTris"], 2000)
            self.assertLessEqual(bp["hlod"]["cell"], 2048)
            self.assertIn("palette", bp)
            self.assertIsInstance(bp["build"], list)
            self.assertGreater(len(bp["build"]), 0)

            for step in bp["build"]:
                for spec in step.values():
                    if isinstance(spec, dict) and "style" in spec:
                        self.assertIn(spec["style"], available_styles)

        readme_path = os.path.join(EXAMPLES_DIR, "README.md")
        self.assertTrue(os.path.isfile(readme_path), "Missing examples/worlds/README.md")
        readme_text = open(readme_path, encoding="utf-8").read()
        for pat in FORBIDDEN_PATTERNS:
            self.assertIsNone(
                re.search(pat, readme_text),
                f"examples/worlds/README.md matched forbidden non-MIT/private pattern {pat}",
            )
        for entry in STARTER_WORLDS:
            self.assertIn(entry["file"], readme_text)
            self.assertIn(entry["style"], readme_text)

    def test_nav_audit_r6_r15_and_perf_budgets_for_all_starter_worlds(self):
        for entry in STARTER_WORLDS:
            world = self.compiled[entry["name"]]
            report = NA.run_audit(world, rigs=("r6", "r15"))

            self.assertEqual(report["status"], "pass", f"{entry['name']} nav errors: {report['errors']}")
            self.assertTrue(report["rig_capsule"]["passed"], f"{entry['name']} rig failures: {report['rig_capsule']['failures']}")
            self.assertIn("r6", report["rig_capsule"]["rigs"])
            self.assertIn("r15", report["rig_capsule"]["rigs"])
            self.assertTrue(report["rig_capsule"]["rigs"]["r6"]["passed"])
            self.assertTrue(report["rig_capsule"]["rigs"]["r15"]["passed"])

            checked = report["rig_capsule"]["checked"]
            self.assertGreaterEqual(checked["stairs"], entry["min_stairs"], f"{entry['name']} stairs checked")
            self.assertGreaterEqual(checked["ramps"], entry["min_ramps"], f"{entry['name']} ramps checked")
            self.assertGreaterEqual(checked["doorways"], entry["min_doorways"], f"{entry['name']} doorways checked")

            self.assertTrue(
                report["perf_cells"]["passed"],
                f"{entry['name']} perf budget warnings: {report['perf_cells']['warnings']}",
            )

    def test_hlod_baker_all_starter_worlds_within_roblox_limits(self):
        with tempfile.TemporaryDirectory() as td:
            for entry in STARTER_WORLDS:
                world = self.compiled[entry["name"]]
                hlod_cfg = world["hlod"]
                out_dir = os.path.join(td, entry["name"])

                res = HB.bake_world_hlod(
                    world,
                    out_dir,
                    cell_size=float(hlod_cfg["cell"]),
                    max_tris=int(hlod_cfg["maxTris"]),
                    atlas_size=256,
                )
                manifest = res["manifest"]
                self.assertEqual(manifest["world"], entry["name"])
                self.assertGreaterEqual(manifest["proxy_cells"], 1)
                self.assertTrue(os.path.isfile(res["manifest_file"]))
                self.assertTrue(os.path.isfile(manifest["atlas"]))
                self.assertTrue(os.path.isfile(manifest["atlas_normal"]))
                self.assertTrue(os.path.isfile(manifest["atlas_roughness"]))

                for desc in manifest["descriptors"]:
                    self.assertLessEqual(desc["tri_count"], 2000, f"{entry['name']} {desc['Name']} tris > 2000")
                    self.assertLessEqual(
                        desc["tri_count"],
                        int(hlod_cfg["maxTris"]),
                        f"{entry['name']} {desc['Name']} tris > blueprint maxTris",
                    )
                    size_vec = desc["Properties"]["Size"]["Vector3"]
                    for axis_len in size_vec:
                        self.assertGreater(axis_len, 0.0)
                        self.assertLessEqual(axis_len, 2048.0, f"{entry['name']} {desc['Name']} axis > 2048 studs")
                    self.assertTrue(os.path.isfile(desc["obj"]))
                    self.assertTrue(os.path.isfile(desc["meshJson"]))


if __name__ == "__main__":
    unittest.main()
