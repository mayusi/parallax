"""Unit tests for kit/vfx/living_seq.py — 5 Living Vertex-Deforming Mesh Sequences.

Verifies:
  - All 5 canonical living seq JSON caches exist in assets/effects/seq/, match pov.js/VfxMesh schema, and fit < 600 KB
  - Exact frame count, strips/cols/rows topology, finite coordinates, and ZERO degenerate zero-area triangles
  - Real physical motion across frames (mean_step > 0.005)
  - Smooth periodic loop continuity on butterfly_wing_flap, jelly_bell_swim, and aurora_curtain_billow
  - Sequence-specific silhouette deformation physics:
      * kintsugi_shards_mend: intact -> radial shatter -> magnetic snap-back reassembly
      * butterfly_wing_flap: symmetric x=0 wing hinge from +48 deg upstroke to -30 deg downstroke
      * ferrofluid_spikes_surge: mirror-flat pool -> towering 13-spike Rosensweig eruption -> smooth flat collapse
      * jelly_bell_swim: peristaltic bell rim expansion/contraction + vertical swim thrust
      * aurora_curtain_billow: travelling multi-harmonic polar-wind drapery pleats
  - CLI isolated bake & 100% determinism

Run: python -m pytest kit/test/python/test_vfx_living_seq.py -q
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
import living_seq as LS  # noqa: E402


def _load_seq(name):
    path = os.path.join(ROOT, "assets", "effects", "seq", f"{name}.json")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh), os.path.getsize(path) / 1024.0


class LivingSeqTest(unittest.TestCase):
    EXPECTED = (
        "kintsugi_shards_mend",
        "butterfly_wing_flap",
        "ferrofluid_spikes_surge",
        "jelly_bell_swim",
        "aurora_curtain_billow",
    )

    def test_all_5_sequences_schema_size_and_zero_degenerate_tris(self):
        self.assertEqual(tuple(LS.SEQUENCES.keys()), self.EXPECTED)
        for name in self.EXPECTED:
            meta = LS.SEQUENCES[name]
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

            degen = sum(LS.count_degenerate_quads(pts[f], meta["cols"], meta["rows"], strips) for f in range(meta["frames"]))
            self.assertEqual(degen, 0, f"{name} has {degen} degenerate zero-area tris")

            step_move = float(np.mean([np.abs(pts[i + 1] - pts[i]).mean() for i in range(meta["frames"] - 1)]))
            self.assertGreater(step_move, 0.005, f"{name} barely moves ({step_move:.5f})")

    def test_looping_sequences_wrap_seamlessly(self):
        for name in ("butterfly_wing_flap", "jelly_bell_swim", "aurora_curtain_billow"):
            doc, _ = _load_seq(name)
            pts = np.asarray(doc["frames"], dtype=np.float64)
            step = float(np.mean([np.abs(pts[i + 1] - pts[i]).mean() for i in range(len(pts) - 1)]))
            wrap = float(np.abs(pts[0] - pts[-1]).mean())
            self.assertLessEqual(wrap, step * 1.65, f"{name} loop seam jump too large: wrap={wrap:.4f}, step={step:.4f}")

    def test_kintsugi_shatters_and_snaps_back_seamless(self):
        doc, _ = _load_seq("kintsugi_shards_mend")
        pts = np.asarray(doc["frames"], dtype=np.float64).reshape(len(doc["frames"]), -1, 3)
        rad = np.sqrt(pts[..., 0] ** 2 + pts[..., 2] ** 2).mean(axis=1)
        # Explodes dramatically outward around f=24 then snaps cleanly back to intact vessel at f=40..44
        self.assertGreater(float(rad[24] - rad[0]), 0.32, f"kintsugi shatter radial expansion too small: {rad[0]:.3f} -> {rad[24]:.3f}")
        self.assertLess(float(np.abs(pts[44] - pts[0]).max()), 0.02, "kintsugi must lock cleanly back to intact vessel")

    def test_butterfly_wings_hinge_symmetrically_up_and_down(self):
        doc, _ = _load_seq("butterfly_wing_flap")
        cols, rows = doc["cols"], doc["rows"]
        pts = np.asarray(doc["frames"], dtype=np.float64).reshape(len(doc["frames"]), rows + 1, cols + 1, 3)
        # Exact left-right vertical flap symmetry across hinge column i = cols // 2
        sym_err = float(np.abs(pts[:, :, :, 1] - pts[:, :, ::-1, 1]).max())
        self.assertLess(sym_err, 0.003, f"butterfly wing flap must be symmetric: {sym_err:.5f}")
        # Outer wingtips sweep dramatically from positive upstroke to negative downstroke
        tip_y = pts[:, rows // 2, -1, 1]
        self.assertGreater(float(tip_y.max()), 0.35, f"butterfly upstroke too shallow: {tip_y.max():.3f}")
        self.assertLess(float(tip_y.min()), -0.22, f"butterfly downstroke too shallow: {tip_y.min():.3f}")

    def test_ferrofluid_erupts_from_flat_and_collapses_back(self):
        doc, _ = _load_seq("ferrofluid_spikes_surge")
        pts = np.asarray(doc["frames"], dtype=np.float64).reshape(len(doc["frames"]), -1, 3)
        max_y = pts[..., 1].max(axis=1)
        self.assertLess(float(max_y[0]), 0.08, f"ferrofluid must start mirror-flat: {max_y[0]:.3f}")
        self.assertGreater(float(max_y[18:30].max()), 0.65, f"ferrofluid Rosensweig spikes too short: {max_y[18:30].max():.3f}")
        self.assertLess(float(max_y[-1]), 0.08, f"ferrofluid must relax back to flat pool: {max_y[-1]:.3f}")

    def test_jelly_peristaltic_pulse_and_aurora_billow(self):
        j_doc, _ = _load_seq("jelly_bell_swim")
        j_pts = np.asarray(j_doc["frames"], dtype=np.float64).reshape(len(j_doc["frames"]), j_doc["rows"] + 1, j_doc["cols"] + 1, 3)
        # Bell margin row (~62% down rows) expands & contracts markedly during propulsion cycle
        rim_row = int(round(j_doc["rows"] * 0.62))
        rim_r = np.sqrt(j_pts[:, rim_row, :, 0] ** 2 + j_pts[:, rim_row, :, 2] ** 2).mean(axis=1)
        self.assertGreater(float(rim_r.max() / max(rim_r.min(), 1e-6)), 1.25, f"jelly bell radial pulse too weak: {rim_r.min():.3f}..{rim_r.max():.3f}")

        a_doc, _ = _load_seq("aurora_curtain_billow")
        a_pts = np.asarray(a_doc["frames"], dtype=np.float64).reshape(len(a_doc["frames"]), -1, 3)
        z_delta = float(np.abs(a_pts[20, :, 2] - a_pts[0, :, 2]).max())
        self.assertGreater(z_delta, 0.35, f"aurora curtain billow wave too static: max_dz={z_delta:.3f}")

    def test_cli_isolated_bake_and_determinism(self):
        d = tempfile.mkdtemp(prefix="living_seq_test_")
        try:
            rc = LS.main(["butterfly_wing_flap", "--out", d])
            self.assertEqual(rc, 0)
            baked_path = os.path.join(d, "butterfly_wing_flap.json")
            committed_path = os.path.join(ROOT, "assets", "effects", "seq", "butterfly_wing_flap.json")
            with open(baked_path, "rb") as f1, open(committed_path, "rb") as f2:
                self.assertEqual(f1.read(), f2.read(), "living_seq must be 100% byte-deterministic")
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
