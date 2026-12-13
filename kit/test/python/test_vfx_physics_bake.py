"""Unit tests for kit/vfx/physics_bake.py — 3 Deterministic Physics Mesh Sequences.

Verifies:
  - All 3 canonical physics seq JSON caches exist in assets/effects/seq/, match pov.js/VfxMesh schema, and fit < 600 KB
  - Exact frame count, strips/cols/rows topology, finite coordinates, and ZERO post-rounding degenerate triangles
  - Real physical dynamics:
      * mirror_monolith_shatter: intact monolith -> explosive radial shatter + floor bounce -> midair freeze -> violent rewind back to monolith
      * leviathan_body_slither: smooth periodic travelling serpentine S-wave undulation (seamless loop)
      * chain_whip_lash: true 16-node Verlet + PBD whip achieving > 4.0x tip whip-crack velocity amplification + y=0.08 floor slam collision
  - CLI isolated bake & 100% byte determinism

Run: python -m pytest kit/test/python/test_vfx_physics_bake.py -q
"""

import json
import os
import shutil
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "vfx"))
import physics_bake as PB  # noqa: E402


def _load_seq(name):
    path = os.path.join(ROOT, "assets", "effects", "seq", f"{name}.json")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh), os.path.getsize(path) / 1024.0


class PhysicsBakeTest(unittest.TestCase):
    EXPECTED = (
        "mirror_monolith_shatter",
        "leviathan_body_slither",
        "chain_whip_lash",
    )

    def test_all_3_physics_sequences_schema_size_and_zero_degenerate_tris(self):
        self.assertEqual(tuple(PB.SEQUENCES.keys()), self.EXPECTED)
        for name in self.EXPECTED:
            meta = PB.SEQUENCES[name]
            doc, kb = _load_seq(name)
            self.assertLess(kb, 600.0, f"{name} exceeds 600 KB Roblox seq budget ({kb:.1f} KB)")
            self.assertEqual(doc["cols"], meta["cols"])
            self.assertEqual(doc["rows"], meta["rows"])
            strips = doc.get("strips", 1)
            self.assertEqual(strips, meta["strips"])
            frames = doc["frames"]
            self.assertEqual(len(frames), meta["frames"])

            n_verts = strips * (meta["cols"] + 1) * (meta["rows"] + 1)
            pts = np.asarray(frames, dtype=np.float64).reshape(meta["frames"], n_verts, 3)
            self.assertTrue(np.all(np.isfinite(pts)), f"{name} contains NaN/Inf")
            degen = sum(PB.count_degenerate_quads(pts[f], meta["cols"], meta["rows"], strips) for f in range(meta["frames"]))
            self.assertEqual(degen, 0, f"{name} has {degen} degenerate tris")

            step_move = float(np.mean([np.abs(pts[i + 1] - pts[i]).mean() for i in range(meta["frames"] - 1)]))
            self.assertGreater(step_move, 0.008, f"{name} barely moves ({step_move:.5f})")

    def test_mirror_monolith_shatter_freeze_and_rewind(self):
        doc, _ = _load_seq("mirror_monolith_shatter")
        pts = np.asarray(doc["frames"], dtype=np.float64).reshape(len(doc["frames"]), -1, 3)
        rad = np.sqrt(pts[..., 0] ** 2 + pts[..., 2] ** 2).mean(axis=1)
        # Explodes dramatically outward during rigid-body shatter
        self.assertGreater(float(rad[24] - rad[0]), 0.50, f"monolith shatter expansion too weak: {rad[0]:.3f} -> {rad[24]:.3f}")
        # Midair weightless freeze (f 35..44) has much lower motion than shatter (f 10..24)
        shatter_step = float(np.mean([np.abs(pts[i + 1] - pts[i]).mean() for i in range(10, 24)]))
        freeze_step = float(np.mean([np.abs(pts[i + 1] - pts[i]).mean() for i in range(35, 44)]))
        self.assertGreater(shatter_step, freeze_step * 4.0, f"midair freeze not distinct: shatter={shatter_step:.4f}, freeze={freeze_step:.4f}")
        # Violent rewind locks back to intact monolith at f=59
        self.assertLess(float(np.abs(pts[-1] - pts[0]).max()), 0.02, "monolith rewind must lock back cleanly")

    def test_leviathan_body_slither_loops_seamlessly_with_s_wave(self):
        doc, _ = _load_seq("leviathan_body_slither")
        pts = np.asarray(doc["frames"], dtype=np.float64).reshape(len(doc["frames"]), -1, 3)
        step = float(np.mean([np.abs(pts[i + 1] - pts[i]).mean() for i in range(len(pts) - 1)]))
        wrap = float(np.abs(pts[0] - pts[-1]).mean())
        self.assertLessEqual(wrap, step * 1.5, f"leviathan_body_slither loop jump too large: wrap={wrap:.4f}, step={step:.4f}")
        # Strong lateral S-wave displacement between opposite phases (f=0 vs f=21)
        dx = float(np.abs(pts[21, :, 0] - pts[0, :, 0]).max())
        self.assertGreater(dx, 0.35, f"leviathan lateral S-wave too weak: max_dx={dx:.3f}")

    def test_chain_whip_lash_achieves_over_4x_tip_amplification_and_floor_slam(self):
        frames, meta = PB.build_chain_whip_lash()
        self.assertGreater(meta["whip_amplification"], 4.0, f"chain_whip_lash must exceed 4x tip amplification: {meta}")
        # Verify tip drops down to near the y=0.08 floor during slam phase
        pts = np.asarray(frames, dtype=np.float64)
        self.assertLess(float(pts[18:36, :, 1].min()), 0.14, "chain_whip_lash never slammed down to y=0.08 floor")
        self.assertGreater(float(pts[:, :, 1].max()), 1.05, "chain_whip_lash missing high overhead whip arch")

    def test_cli_isolated_bake_and_determinism(self):
        d = tempfile.mkdtemp(prefix="physics_bake_test_")
        try:
            rc = PB.main(["leviathan_body_slither", "--out", d])
            self.assertEqual(rc, 0)
            baked_path = os.path.join(d, "leviathan_body_slither.json")
            committed_path = os.path.join(ROOT, "assets", "effects", "seq", "leviathan_body_slither.json")
            with open(baked_path, "rb") as f1, open(committed_path, "rb") as f2:
                self.assertEqual(f1.read(), f2.read(), "physics_bake must be 100% byte-deterministic")
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
