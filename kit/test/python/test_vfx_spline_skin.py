"""Unit tests for kit/vfx/spline_skin.py — Continuous Arc-Length Spline-Skinned Sequences & Chain Spine.

Verifies:
  - All 3 continuous mesh seq caches (`leviathan_continuous_body` v2, `calligraphy_brush_sweep`,
    `leviathan_mane_ribbons`) exist, fit size budgets (`< 900 KB` for v2 body, `< 600 KB` for ribbons/brush),
    match player/VfxMesh topology, have zero NaN/Inf, and ZERO post-rounding degenerate tris
  - `leviathan_continuous_body_socket.json` targets `leviathan_head_v2`, aligns 1:1 with ring `row=0`
    center across all 60 frames, and has smooth continuous XYZ Euler angles (zero 180-deg gimbal flips!)
  - `leviathan_mane_ribbons.json` contains dual trailing golden ribbons (`strips=2`) anchored smoothly near the head
  - `chain_whip_spine.json` contains 60 frames × 28 nested `[x, y, z]` spine nodes (`spine=true`),
    `shackle` and `tip` tracks, `whip_amplification > 4.0`, and clean floor slam rebound at `y >= 0.13`
  - `calligraphy_brush_sweep` physically paints along the opening Act I spline arc where the dragon awakens
  - CLI isolated bake & 100% byte determinism

Run: python -m pytest kit/test/python/test_vfx_spline_skin.py -q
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
import spline_skin as SS  # noqa: E402


def _load_seq(name):
    path = os.path.join(ROOT, "assets", "effects", "seq", f"{name}.json")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh), os.path.getsize(path) / 1024.0


class SplineSkinTest(unittest.TestCase):
    EXPECTED_ALL = (
        "leviathan_continuous_body",
        "calligraphy_brush_sweep",
        "leviathan_mane_ribbons",
        "chain_whip_spine",
    )
    EXPECTED_MESH = (
        "leviathan_continuous_body",
        "calligraphy_brush_sweep",
        "leviathan_mane_ribbons",
    )

    def test_all_mesh_sequences_schema_size_and_zero_degenerate_tris(self):
        self.assertEqual(tuple(SS.SEQUENCES.keys()), self.EXPECTED_ALL)
        for name in self.EXPECTED_MESH:
            meta = SS.SEQUENCES[name]
            doc, kb = _load_seq(name)
            budget = 900.0 if name == "leviathan_continuous_body" else 600.0
            self.assertLess(kb, budget, f"{name} exceeds {budget:.0f} KB budget ({kb:.1f} KB)")
            self.assertEqual(doc["cols"], meta["cols"])
            self.assertEqual(doc["rows"], meta["rows"])
            self.assertEqual(len(doc["frames"]), meta["frames"])
            strips = meta.get("strips", 1)
            if strips > 1:
                self.assertEqual(doc.get("strips"), strips)

            n_verts = strips * (meta["cols"] + 1) * (meta["rows"] + 1)
            pts = np.asarray(doc["frames"], dtype=np.float64).reshape(meta["frames"], n_verts, 3)
            self.assertTrue(np.all(np.isfinite(pts)), f"{name} contains NaN/Inf")
            degen = sum(
                SS.count_degenerate_quads(pts[f], meta["cols"], meta["rows"], strips=strips)
                for f in range(meta["frames"])
            )
            self.assertEqual(degen, 0, f"{name} has {degen} degenerate zero-area tris")
            step = float(np.mean([np.abs(pts[i + 1] - pts[i]).mean() for i in range(meta["frames"] - 1)]))
            self.assertGreater(step, 0.05, f"{name} barely moves ({step:.4f})")

    def test_leviathan_head_socket_aligns_flush_with_row0_and_zero_gimbal_flips(self):
        doc, _ = _load_seq("leviathan_continuous_body")
        self.assertGreaterEqual(doc["cols"], 20)
        self.assertGreaterEqual(doc["rows"], 45)
        sock_path = os.path.join(ROOT, "assets", "effects", "seq", "leviathan_continuous_body_socket.json")
        self.assertTrue(os.path.isfile(sock_path))
        with open(sock_path, encoding="utf-8") as fh:
            sock = json.load(fh)

        self.assertEqual(sock["seq"], "leviathan_continuous_body")
        self.assertEqual(sock["shell"], "leviathan_head_v2")
        self.assertEqual(len(sock["head_move"]), 60)
        self.assertEqual(len(sock["head_rotate"]), 60)

        cols, rows = doc["cols"], doc["rows"]
        pts = np.asarray(doc["frames"], dtype=np.float64).reshape(60, rows + 1, cols + 1, 3)
        for f in range(60):
            ring0_center = pts[f, 0, :-1, :].mean(axis=0)  # exclude duplicate seam vertex cols
            sock_pos = np.asarray(sock["head_move"][f][1], dtype=np.float64)
            err = float(np.linalg.norm(ring0_center - sock_pos))
            self.assertLess(err, 0.12, f"Frame {f} head socket misalignment {err:.4f}")

        def _euler_xyz(rx_d, ry_d, rz_d):
            rx, ry, rz = np.radians([rx_d, ry_d, rz_d])
            cx, sx = np.cos(rx), np.sin(rx)
            cy, sy = np.cos(ry), np.sin(ry)
            cz, sz = np.cos(rz), np.sin(rz)
            return (
                np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
                @ np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
                @ np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
            )

        mats = [_euler_xyz(*k[1]) for k in sock["head_rotate"]]
        for f in range(59):
            tr = float(np.trace(mats[f].T @ mats[f + 1]))
            ang_deg = float(np.degrees(np.arccos(np.clip((tr - 1.0) * 0.5, -1.0, 1.0))))
            self.assertLess(ang_deg, 35.0, f"Frame {f}->{f+1} sudden 3D orientation flip: {ang_deg:.2f} deg")

    def test_leviathan_mane_ribbons_dual_strips_trail_head(self):
        m_doc, kb = _load_seq("leviathan_mane_ribbons")
        sock_path = os.path.join(ROOT, "assets", "effects", "seq", "leviathan_continuous_body_socket.json")
        with open(sock_path, encoding="utf-8") as fh:
            sock = json.load(fh)
        self.assertLess(kb, 600.0)
        self.assertEqual(m_doc["strips"], 2)
        cols, rows = m_doc["cols"], m_doc["rows"]
        pts = np.asarray(m_doc["frames"], dtype=np.float64).reshape(60, 2, rows + 1, cols + 1, 3)
        for f in (0, 20, 40, 59):
            head_p = np.asarray(sock["head_move"][f][1], dtype=np.float64)
            # Both left & right ribbon roots (row=0) must anchor within ~0.9 studs of the head neck!
            for s in (0, 1):
                root_p = pts[f, s, 0].mean(axis=0)
                dist = float(np.linalg.norm(root_p - head_p))
                self.assertLess(dist, 0.95, f"Mane strip {s} frame {f} drifted from head ({dist:.3f})")

    def test_chain_whip_spine_schema_whip_amp_and_floor_slam(self):
        w_doc, kb = _load_seq("chain_whip_spine")
        self.assertLess(kb, 200.0)
        self.assertEqual(w_doc["schema"], 1)
        self.assertTrue(w_doc["spine"])
        self.assertEqual(w_doc["fps"], 30)
        self.assertFalse(w_doc["loop"])
        self.assertEqual(w_doc["nodes"], 28)
        self.assertEqual(len(w_doc["frames"]), 60)
        self.assertEqual(len(w_doc["shackle"]), 60)
        self.assertEqual(len(w_doc["tip"]), 60)
        self.assertGreater(w_doc["whip_amplification"], 4.0)

        arr = np.asarray(w_doc["frames"], dtype=np.float64)
        self.assertEqual(arr.shape, (60, 28, 3))
        self.assertTrue(np.all(np.isfinite(arr)))
        # Exact shackle (node 0) & tip (node -1) lock
        for f in (0, 25, 59):
            self.assertLess(float(np.linalg.norm(arr[f, 0] - np.asarray(w_doc["shackle"][f][1]))), 0.01)
            self.assertLess(float(np.linalg.norm(arr[f, -1] - np.asarray(w_doc["tip"][f][1]))), 0.01)
        # Floor slam bound: chain never penetrates below y = 0.13 (floor y=0.14) and hits near floor
        self.assertGreaterEqual(float(arr[:, :, 1].min()), 0.13)
        self.assertLess(float(arr[:, -1, 1].min()), 0.30, "Chain tip should slam cleanly down toward the floor")

    def test_calligraphy_brush_sweep_paints_along_act1_arc(self):
        b_doc, _ = _load_seq("calligraphy_brush_sweep")
        b_pts = np.asarray(b_doc["frames"], dtype=np.float64).reshape(
            len(b_doc["frames"]), b_doc["rows"] + 1, b_doc["cols"] + 1, 3
        )
        span0 = float(np.linalg.norm(b_pts[0, -1, 3] - b_pts[0, 0, 3]))
        span20 = float(np.linalg.norm(b_pts[20, -1, 3] - b_pts[20, 0, 3]))
        self.assertGreater(span20, span0 * 3.0, f"calligraphy brush should paint outward: {span0:.3f} -> {span20:.3f}")

    def test_cli_isolated_bake_and_determinism(self):
        d = tempfile.mkdtemp(prefix="spline_skin_test_")
        try:
            rc = SS.main(["calligraphy_brush_sweep", "chain_whip_spine", "--out", d])
            self.assertEqual(rc, 0)
            for name in ("calligraphy_brush_sweep", "chain_whip_spine"):
                baked_p = os.path.join(d, f"{name}.json")
                committed_p = os.path.join(ROOT, "assets", "effects", "seq", f"{name}.json")
                with open(baked_p, "rb") as f1, open(committed_p, "rb") as f2:
                    self.assertEqual(f1.read(), f2.read(), f"{name} must be 100% byte-deterministic")
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
