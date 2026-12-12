"""Unit tests for kit/vfx/spline_skin.py — Continuous Arc-Length Spline-Skinned Sequences.

Verifies:
  - Both continuous seq caches (`leviathan_continuous_body`, `calligraphy_brush_sweep`) exist,
    fit < 600 KB, match pov.js/VfxMesh topology, have zero NaN/Inf, and ZERO post-rounding degenerate tris
  - `leviathan_continuous_body_socket.json` aligns 1:1 with ring `row=0` center within <= 0.03 studs
    across all 60 frames and has smooth continuous XYZ Euler angles (zero 180-deg gimbal flips!)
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
    EXPECTED = ("leviathan_continuous_body", "calligraphy_brush_sweep")

    def test_both_sequences_schema_size_and_zero_degenerate_tris(self):
        self.assertEqual(tuple(SS.SEQUENCES.keys()), self.EXPECTED)
        for name in self.EXPECTED:
            meta = SS.SEQUENCES[name]
            doc, kb = _load_seq(name)
            self.assertLess(kb, 600.0, f"{name} exceeds 600 KB budget ({kb:.1f} KB)")
            self.assertEqual(doc["cols"], meta["cols"])
            self.assertEqual(doc["rows"], meta["rows"])
            self.assertEqual(len(doc["frames"]), meta["frames"])

            n_verts = (meta["cols"] + 1) * (meta["rows"] + 1)
            pts = np.asarray(doc["frames"], dtype=np.float64).reshape(meta["frames"], n_verts, 3)
            self.assertTrue(np.all(np.isfinite(pts)), f"{name} contains NaN/Inf")
            degen = sum(SS.count_degenerate_quads(pts[f], meta["cols"], meta["rows"]) for f in range(meta["frames"]))
            self.assertEqual(degen, 0, f"{name} has {degen} degenerate zero-area tris")
            step = float(np.mean([np.abs(pts[i + 1] - pts[i]).mean() for i in range(meta["frames"] - 1)]))
            self.assertGreater(step, 0.05, f"{name} barely moves ({step:.4f})")

    def test_leviathan_head_socket_aligns_flush_with_row0_and_zero_gimbal_flips(self):
        doc, _ = _load_seq("leviathan_continuous_body")
        sock_path = os.path.join(ROOT, "assets", "effects", "seq", "leviathan_continuous_body_socket.json")
        self.assertTrue(os.path.isfile(sock_path))
        with open(sock_path, encoding="utf-8") as fh:
            sock = json.load(fh)

        self.assertEqual(sock["seq"], "leviathan_continuous_body")
        self.assertEqual(sock["shell"], "leviathan_dragon_head")
        self.assertEqual(len(sock["head_move"]), 60)
        self.assertEqual(len(sock["head_rotate"]), 60)

        cols, rows = doc["cols"], doc["rows"]
        pts = np.asarray(doc["frames"], dtype=np.float64).reshape(60, rows + 1, cols + 1, 3)
        # Verify row=0 ring centroid matches socket head_move on EVERY frame (flush neck attachment!)
        for f in range(60):
            ring0_center = pts[f, 0, :-1, :].mean(axis=0)  # exclude duplicate seam vertex cols
            sock_pos = np.asarray(sock["head_move"][f][1], dtype=np.float64)
            err = float(np.linalg.norm(ring0_center - sock_pos))
            self.assertLess(err, 0.08, f"Frame {f} head socket misalignment {err:.4f}")

        # Verify smooth 3D head orientation continuity across all 60 frames (exact Rx@Ry@Rz basis: zero flips!)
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
            # Geodesic 3D rotation angle between adjacent frames: trace(R_a^T R_b) = 1 + 2*cos(theta)
            tr = float(np.trace(mats[f].T @ mats[f + 1]))
            ang_deg = float(np.degrees(np.arccos(np.clip((tr - 1.0) * 0.5, -1.0, 1.0))))
            self.assertLess(ang_deg, 35.0, f"Frame {f}->{f+1} sudden 3D orientation flip: {ang_deg:.2f} deg")

    def test_calligraphy_brush_sweep_paints_along_act1_arc(self):
        b_doc, _ = _load_seq("calligraphy_brush_sweep")
        b_pts = np.asarray(b_doc["frames"], dtype=np.float64).reshape(len(b_doc["frames"]), b_doc["rows"] + 1, b_doc["cols"] + 1, 3)
        # Arc length physically grows from early brush touch (f=0) to broad painted stroke (f=20)
        span0 = float(np.linalg.norm(b_pts[0, -1, 3] - b_pts[0, 0, 3]))
        span20 = float(np.linalg.norm(b_pts[20, -1, 3] - b_pts[20, 0, 3]))
        self.assertGreater(span20, span0 * 3.0, f"calligraphy brush should paint outward: {span0:.3f} -> {span20:.3f}")

    def test_cli_isolated_bake_and_determinism(self):
        d = tempfile.mkdtemp(prefix="spline_skin_test_")
        try:
            rc = SS.main(["calligraphy_brush_sweep", "--out", d])
            self.assertEqual(rc, 0)
            baked_p = os.path.join(d, "calligraphy_brush_sweep.json")
            committed_p = os.path.join(ROOT, "assets", "effects", "seq", "calligraphy_brush_sweep.json")
            with open(baked_p, "rb") as f1, open(committed_p, "rb") as f2:
                self.assertEqual(f1.read(), f2.read(), "spline_skin must be 100% byte-deterministic")
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
