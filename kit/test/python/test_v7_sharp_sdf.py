"""Unit and headless Blender 5.2 tests for Parallax 3D v7.0 Pillar 1:
Narrow-Band QEF Dual Contouring, analytical chisel/flute SDF primitives,
zero-PIL analytical SDF-to-UV baking, and sculpt_planes RNM integration.
"""

from __future__ import annotations

from collections import Counter
import ctypes
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zlib

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
BLENDER_LIB = os.path.join(ROOT, "kit", "blender")
TOOLS_LIB = os.path.join(ROOT, "kit", "tools")

for _p in (BLENDER_LIB, TOOLS_LIB):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import sdf_sculpt as SDF  # noqa: E402

DEFAULT_BLENDER = r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"
try:
    import cad_check  # noqa: E402

    BLENDER = cad_check.blender() or DEFAULT_BLENDER
except Exception:
    BLENDER = DEFAULT_BLENDER


def _get_peak_rss_mb() -> float:
    """Cross-platform peak process RSS in MiB (Windows Win32 API / POSIX resource)."""
    if os.name == "nt":
        class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_uint32),
                ("PageFaultCount", ctypes.c_uint32),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        pmc = _PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(pmc)
        get_proc = ctypes.windll.kernel32.GetCurrentProcess
        get_proc.restype = ctypes.c_void_p
        get_mem = ctypes.windll.psapi.GetProcessMemoryInfo
        get_mem.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
        get_mem.restype = ctypes.c_int
        hproc = get_proc()
        if get_mem(hproc, ctypes.byref(pmc), pmc.cb):
            return float(pmc.PeakWorkingSetSize) / (1024.0 * 1024.0)
        return 0.0
    import resource  # noqa: PLC0415

    val = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    return val / (1024.0 * 1024.0) if sys.platform == "darwin" else val / 1024.0


def _edge_counts(quads: np.ndarray) -> Counter:
    ec: Counter = Counter()
    for f in quads:
        a, b, c, d = int(f[0]), int(f[1]), int(f[2]), int(f[3])
        for u, v in ((a, b), (b, c), (c, d), (d, a)):
            ec[(u, v) if u < v else (v, u)] += 1
    return ec


def _quad_dihedral_angles_deg(verts: np.ndarray, quads: np.ndarray) -> np.ndarray:
    """Compute dihedral angles in degrees across all interior edges shared by 2 quads."""
    p0 = verts[quads[:, 0]]
    p1 = verts[quads[:, 1]]
    p2 = verts[quads[:, 2]]
    p3 = verts[quads[:, 3]]
    fn = np.cross(p2 - p0, p3 - p1)
    fn_len = np.linalg.norm(fn, axis=1, keepdims=True)
    fn = fn / np.maximum(fn_len, 1e-12)

    edge_faces: dict[tuple[int, int], list[int]] = {}
    for fi, f in enumerate(quads):
        a, b, c, d = int(f[0]), int(f[1]), int(f[2]), int(f[3])
        for u, v in ((a, b), (b, c), (c, d), (d, a)):
            ek = (u, v) if u < v else (v, u)
            edge_faces.setdefault(ek, []).append(fi)

    dots = []
    for fids in edge_faces.values():
        if len(fids) == 2:
            d = float(np.clip(np.dot(fn[fids[0]], fn[fids[1]]), -1.0, 1.0))
            dots.append(d)
    if not dots:
        return np.zeros(0, dtype=np.float64)
    return np.degrees(np.arccos(np.asarray(dots, dtype=np.float64)))


def _read_png_zero_pil(path: str) -> np.ndarray:
    """Minimal pure-Python zero-PIL PNG reader (8-bit RGB/RGBA/Grayscale, filter 0) for tests."""
    with open(path, "rb") as fh:
        raw = fh.read()
    assert raw[:8] == b"\x89PNG\r\n\x1a\n", f"Invalid PNG signature in {path}"
    pos = 8
    w = h = color_type = 0
    idat_parts = []
    while pos < len(raw):
        length = struct.unpack(">I", raw[pos : pos + 4])[0]
        tag = raw[pos + 4 : pos + 8]
        chunk = raw[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            w, h, bit_depth, color_type, _, _, _ = struct.unpack(">IIBBBBB", chunk)
            assert bit_depth == 8
        elif tag == b"IDAT":
            idat_parts.append(chunk)
        elif tag == b"IEND":
            break
    ch = {0: 1, 2: 3, 6: 4}[color_type]
    buf = zlib.decompress(b"".join(idat_parts))
    arr = np.frombuffer(buf, dtype=np.uint8).reshape(h, 1 + w * ch)[:, 1:]
    if ch == 1:
        return arr.reshape(h, w)
    return arr.reshape(h, w, ch)


class TestV7SharpSdfPure(unittest.TestCase):
    """Pure-NumPy tests for narrow-band QEF Dual Contouring and analytical primitives."""

    def test_qef_sharp_box_256_watertight_speed_ram_and_dihedral(self):
        bmin = np.array([-1.0, -1.0, -1.0], dtype=np.float64)
        bmax = np.array([1.0, 1.0, 1.0], dtype=np.float64)

        def sharp_box(p: np.ndarray) -> np.ndarray:
            return SDF.sdf_rounded_box(p, (0.0, 0.0, 0.0), (0.613, 0.587, 0.541), radius=0.0)

        t0 = time.perf_counter()
        verts, quads = SDF.extract_dual_contouring_narrowband(
            sharp_box,
            bmin,
            bmax,
            coarse_res=64,
            refine_factor=4,
            iso=0.0,
            qef_reg=1e-3,
            project_iters=1,
        )
        elapsed = time.perf_counter() - t0
        peak_rss_mb = _get_peak_rss_mb()

        print(
            f"\n[v7_sharp_box_256] verts={len(verts)} quads={len(quads)} "
            f"elapsed={elapsed:.3f}s peak_rss={peak_rss_mb:.1f}MB"
        )

        self.assertLess(elapsed, 6.0, f"Effective 256^3 QEF Dual Contouring too slow: {elapsed:.3f}s")
        self.assertLess(peak_rss_mb, 500.0, f"Peak RSS exceeded 500 MB budget: {peak_rss_mb:.1f} MB")
        self.assertGreater(len(verts), 10000)
        self.assertEqual(quads.shape[1], 4)

        # 100% watertight 2-manifold quads (0 boundary, 0 non-manifold edges)
        ec = _edge_counts(quads)
        non_manifold = [e for e, c in ec.items() if c != 2]
        self.assertEqual(len(non_manifold), 0, f"Found {len(non_manifold)} non-manifold/boundary edges")

        # Outward normals: positive signed volume matching exact box volume 8 * 0.613 * 0.587 * 0.541
        p0 = verts[quads[:, 0]]
        p1 = verts[quads[:, 1]]
        p2 = verts[quads[:, 2]]
        p3 = verts[quads[:, 3]]
        vol = (
            np.sum(np.einsum("ij,ij->i", p0, np.cross(p1, p2)))
            + np.sum(np.einsum("ij,ij->i", p0, np.cross(p2, p3)))
        ) / 6.0
        expected_vol = 8.0 * 0.613 * 0.587 * 0.541
        self.assertAlmostEqual(float(vol), expected_vol, delta=0.02)

        # Crisp sharp dihedral preservation (>= 85 deg on cube edges!)
        dihedrals = _quad_dihedral_angles_deg(verts, quads)
        sharp_edges = dihedrals[dihedrals >= 45.0]
        self.assertGreater(len(sharp_edges), 500, "Expected sharp box edges to be preserved")
        p95_sharp = float(np.percentile(sharp_edges, 95))
        median_sharp = float(np.median(sharp_edges))
        max_sharp = float(np.max(sharp_edges))
        print(
            f"[v7_sharp_box_256] sharp_edges={len(sharp_edges)} "
            f"median={median_sharp:.2f}deg p95={p95_sharp:.2f}deg max={max_sharp:.2f}deg"
        )
        self.assertGreaterEqual(median_sharp, 85.0, f"Median sharp dihedral rounded below 85 deg: {median_sharp:.2f}")
        self.assertGreaterEqual(p95_sharp, 88.0, f"P95 sharp dihedral rounded below 88 deg: {p95_sharp:.2f}")

    def test_qef_rotated_sharp_crest_beats_surface_nets(self):
        """Verify QEF preserves >= 85 deg sharp dihedrals even on a rotated non-axis-aligned crest."""
        bmin = np.array([-0.6, -0.6, -0.6], dtype=np.float64)
        bmax = np.array([0.6, 0.6, 0.6], dtype=np.float64)

        # Rotate box by 28 deg around Z and 17 deg around X so NO face aligns with voxel axes
        cz, sz = math.cos(math.radians(28.0)), math.sin(math.radians(28.0))
        cx, sx = math.cos(math.radians(17.0)), math.sin(math.radians(17.0))
        rz = np.array([[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]], dtype=np.float32)
        rx = np.array([[1.0, 0.0, 0.0], [0.0, cx, -sx], [0.0, sx, cx]], dtype=np.float32)
        rot_t = (rz @ rx).T

        def rotated_crest(p: np.ndarray) -> np.ndarray:
            pr = p @ rot_t
            return SDF.sdf_rounded_box(pr, (0.0, 0.0, 0.0), (0.34, 0.28, 0.24), radius=0.0)

        verts_dc, quads_dc = SDF.extract_dual_contouring_narrowband(
            rotated_crest,
            bmin,
            bmax,
            coarse_res=24,
            refine_factor=4,
            iso=0.0,
            qef_reg=1e-3,
            project_iters=1,
        )
        ec = _edge_counts(quads_dc)
        self.assertTrue(all(c == 2 for c in ec.values()), "Rotated QEF mesh must be strictly 2-manifold")

        # Compare against Surface Nets on identical 96^3 effective resolution
        field_sn = SDF.evaluate_sdf_grid(rotated_crest, bmin, bmax, res=97)
        verts_sn, quads_sn = SDF.extract_surface_nets_numpy(field_sn, bmin, bmax, iso=0.0, smooth_iters=0, project_iters=1)

        dih_dc = _quad_dihedral_angles_deg(verts_dc, quads_dc)
        dih_sn = _quad_dihedral_angles_deg(verts_sn, quads_sn)
        dc_p95 = float(np.percentile(dih_dc[dih_dc >= 40.0], 95))
        sn_p95 = float(np.percentile(dih_sn[dih_sn >= 40.0], 95))
        print(f"\n[v7_rotated_crest] DC_p95={dc_p95:.2f}deg vs SN_p95={sn_p95:.2f}deg")

        self.assertGreaterEqual(dc_p95, 85.0, f"Rotated crest QEF dihedral too soft: {dc_p95:.2f}deg")
        self.assertGreater(dc_p95, sn_p95 + 15.0, "QEF Dual Contouring must be substantially sharper than Surface Nets")

    def test_chisel_noise_and_flute_ridge_determinism_and_finite_gradients(self):
        rng = np.random.default_rng(123)
        pts = rng.uniform(-0.3, 0.3, size=(2000, 3)).astype(np.float32)
        # Include exact on-axis and endpoint edge cases for flute_ridge
        special = np.array(
            [
                [0.0, 0.0, 0.0],
                [0.0, 0.0, 0.15],
                [0.0, 0.0, 0.30],
                [0.05, 0.0, 0.15],
                [0.0, 0.05, 0.15],
            ],
            dtype=np.float32,
        )
        pts_all = np.vstack([pts, special])

        # 1. sdf_chisel_noise determinism, bounds, seed sensitivity, and finite gradients
        c1 = SDF.sdf_chisel_noise(pts_all, freq=18.0, amp=0.0012, seed=42)
        c2 = SDF.sdf_chisel_noise(pts_all, freq=18.0, amp=0.0012, seed=42)
        c3 = SDF.sdf_chisel_noise(pts_all, freq=18.0, amp=0.0012, seed=99)
        c0 = SDF.sdf_chisel_noise(pts_all, freq=18.0, amp=0.0, seed=42)

        self.assertEqual(c1.shape, (len(pts_all),))
        self.assertEqual(c1.dtype, np.float32)
        np.testing.assert_array_equal(c1, c2)
        self.assertGreater(float(np.max(np.abs(c1 - c3))), 1e-4)
        self.assertTrue(np.all(c0 == 0.0))
        self.assertTrue(np.all(np.isfinite(c1)))
        self.assertLessEqual(float(np.max(np.abs(c1))), 0.001201)
        self.assertGreater(float(np.std(c1)), 1e-4)

        g_chisel = SDF._eval_sdf_grad_central(
            lambda q: SDF.sdf_chisel_noise(q, freq=18.0, amp=0.0012, seed=42),
            pts_all,
            eps=1e-4,
        )
        self.assertTrue(np.all(np.isfinite(g_chisel)))
        self.assertGreater(float(np.mean(np.linalg.norm(g_chisel, axis=1))), 1e-3)

        # 2. sdf_flute_ridge determinism, periodicity, and finite gradients everywhere (even r=0)
        f1 = SDF.sdf_flute_ridge(pts_all, (0.0, 0.0, 0.0), (0.0, 0.0, 0.30), radius=0.05, n_flutes=8, depth=0.0025)
        f2 = SDF.sdf_flute_ridge(pts_all, (0.0, 0.0, 0.0), (0.0, 0.0, 0.30), radius=0.05, n_flutes=8, depth=0.0025)
        self.assertEqual(f1.shape, (len(pts_all),))
        self.assertEqual(f1.dtype, np.float32)
        np.testing.assert_array_equal(f1, f2)
        self.assertTrue(np.all(np.isfinite(f1)))

        # Verify 8-flute periodicity around mid-height ring r = 0.05
        thetas = np.linspace(0.0, 2.0 * math.pi, 320, endpoint=False)
        ring_pts = np.column_stack([0.05 * np.cos(thetas), 0.05 * np.sin(thetas), np.full_like(thetas, 0.15)]).astype(np.float32)
        ring_d = SDF.sdf_flute_ridge(ring_pts, (0.0, 0.0, 0.0), (0.0, 0.0, 0.30), radius=0.05, n_flutes=8, depth=0.0025)
        self.assertGreater(float(ring_d.max() - ring_d.min()), 0.0020)
        # Count local troughs (peaks in SDF value = carved flutes) -> should be 8
        fft_mag = np.abs(np.fft.rfft(ring_d - ring_d.mean()))
        dom_freq = int(np.argmax(fft_mag[1:]) + 1)
        self.assertEqual(dom_freq, 8, f"Expected dominant harmonic 8 for n_flutes=8, got {dom_freq}")

        g_flute = SDF._eval_sdf_grad_central(
            lambda q: SDF.sdf_flute_ridge(q, (0.0, 0.0, 0.0), (0.0, 0.0, 0.30), radius=0.05, n_flutes=8, depth=0.0025),
            pts_all,
            eps=1e-4,
        )
        self.assertTrue(np.all(np.isfinite(g_flute)))


class TestV7SharpSdfBlender(unittest.TestCase):
    """Live Blender 5.2 integration tests for Dual Contouring, analytical UV baking, and sculpt_planes."""

    @unittest.skipUnless(os.path.isfile(BLENDER), "Blender 5.2 executable not available")
    def test_dual_contouring_and_analytical_uv_bake_in_blender(self):
        with tempfile.TemporaryDirectory(prefix="v7_sharp_sdf_") as tmp_dir:
            script = f"""
import json, os, sys, time
sys.path.insert(0, r"{BLENDER_LIB}")
import bpy, bmesh
import numpy as np
import sdf_sculpt as SDF
import sculpt_planes as SP
import topo_audit as TA
import bake_cage as BC

bpy.ops.wm.read_factory_settings(use_empty=True)

# Symmetric sculpted fluted urn/crest SDF combining sdf_flute_ridge + sdf_ellipsoid + sdf_chisel_noise
def pillar_sdf(p):
    ps = SDF.sym_x(p)
    d_col = SDF.sdf_flute_ridge(ps, (0.0, 0.0, 0.03), (0.0, 0.0, 0.23), radius=0.055, n_flutes=8, depth=0.0035)
    d_body = SDF.sdf_ellipsoid(ps, (0.0, 0.0, 0.13), (0.068, 0.062, 0.115))
    return SDF.smin(d_col, d_body, 0.018) + SDF.sdf_chisel_noise(ps, freq=18.0, amp=0.0008, seed=42)

bmin = np.array([-0.11, -0.11, -0.02], dtype=np.float64)
bmax = np.array([ 0.11,  0.11,  0.28], dtype=np.float64)

# 1. Dual Contouring Blender object + topo_audit PASS
t_dc0 = time.perf_counter()
dc_obj = SDF.sdf_to_blender_object(
    "FlutedCrest_DC",
    pillar_sdf,
    bmin,
    bmax,
    method="dual_contouring",
    coarse_res=24,
    refine_factor=4,
)
t_dc = time.perf_counter() - t_dc0
audit_dc = TA.audit_object(dc_obj, profile="organic", axis="X", unit_scale="meters")

# 2. Low-poly clean quad target mesh wrapping the same volume for analytical SDF UV baking
bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=0.064, depth=0.24, location=(0.0, 0.0, 0.13))
low_obj = bpy.context.active_object
low_obj.name = "FlutedCrest_Low"
bm = bmesh.new()
bm.from_mesh(low_obj.data)
bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])
bm.to_mesh(low_obj.data)
bm.free()
low_obj.data.update()
BC.unwrap_and_pack(low_obj, tex=1024, angle_deg=35.0, mirror_stack=False)

out_dir = r"{tmp_dir}"
bake_res = SDF.bake_sdf_to_low_uv(
    pillar_sdf,
    low_obj,
    out_dir,
    res=1024,
    chisel_amp_mm=0.35,
    prefix="sdf_bake",
)

# 3. sculpt_planes.bake_sculpt_micro_detail with sdf_fn (RNM compositing)
micro_dir = os.path.join(out_dir, "micro")
micro_res = SP.bake_sculpt_micro_detail(
    high_obj=None,
    low_obj=low_obj,
    out_dir=micro_dir,
    name="micro_sdf",
    tex=512,
    material_kind="stone",
    micro_strength=0.45,
    unit_scale="meters",
    sdf_fn=pillar_sdf,
    chisel_amp_mm=0.35,
)

payload = {{
    "dc_elapsed_s": round(t_dc, 3),
    "dc_verts": len(dc_obj.data.vertices),
    "dc_faces": len(dc_obj.data.polygons),
    "dc_audit_passed": bool(audit_dc["pass"]),
    "dc_audit_failures": list(audit_dc.get("issues", [])),
    "dc_ngons": int(audit_dc["arity"]["ngons"]),
    "dc_quad_rate": float(audit_dc["arity"]["quad_rate"]),
    "dc_non_manifold": int(audit_dc["non_manifold_edges"]),
    "dc_floating_shells": int(audit_dc["floating_shells"]),
    "dc_sharp_seam_sync": float(audit_dc["sharp_seam"]["sync_rate"]),
    "dc_symmetry": float(audit_dc["symmetry"]["rate"]),
    "bake": bake_res,
    "micro_bake_mode": micro_res["bake_mode"],
    "micro_applied": bool(micro_res["micro_applied"]),
    "micro_paths": micro_res["paths"],
}}
print("V7_SDF_BLENDER_JSON " + json.dumps(payload))
"""
            proc = subprocess.run(
                [BLENDER, "--background", "--factory-startup", "--python-exit-code", "2", "--python-expr", script],
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"Blender v7 SDF test failed:\n{proc.stderr}\n{proc.stdout}")
            line = next((l for l in proc.stdout.splitlines() if l.startswith("V7_SDF_BLENDER_JSON ")), None)
            self.assertIsNotNone(line, f"Missing V7_SDF_BLENDER_JSON in output:\n{proc.stdout}")
            data = json.loads(line.split("V7_SDF_BLENDER_JSON ", 1)[1])

            print(
                f"\n[v7_blender] dc_verts={data['dc_verts']} dc_t={data['dc_elapsed_s']}s "
                f"audit_pass={data['dc_audit_passed']} bake_t={data['bake']['elapsed_s']}s "
                f"nrm_var={data['bake']['validation']['normal']['variance']}"
            )

            # 1. Dual Contouring Blender object + topo_audit PASS
            self.assertTrue(
                data["dc_audit_passed"],
                f"Dual Contouring mesh failed topo_audit: failures={data['dc_audit_failures']}",
            )
            self.assertEqual(data["dc_ngons"], 0)
            self.assertEqual(data["dc_non_manifold"], 0)
            self.assertEqual(data["dc_floating_shells"], 0)
            self.assertGreaterEqual(data["dc_quad_rate"], 0.99)
            self.assertGreaterEqual(data["dc_sharp_seam_sync"], 0.99)
            self.assertGreaterEqual(data["dc_symmetry"], 0.99)

            # 2. Analytical SDF UV bake speed (< 3s) & non-flat valid PNG outputs
            bake = data["bake"]
            self.assertLess(bake["elapsed_s"], 3.0, f"1024x1024 analytical SDF UV bake exceeded 3s: {bake['elapsed_s']}s")
            self.assertTrue(bake["validation"]["normal"]["ok"], f"Normal bake validation failed: {bake['validation']}")
            self.assertTrue(bake["validation"]["curvature"]["ok"], f"Curvature bake failed: {bake['validation']}")
            self.assertTrue(bake["validation"]["cavity"]["ok"], f"Cavity bake failed: {bake['validation']}")

            for key in ("normal", "curvature", "cavity"):
                p = bake["paths"][key]
                self.assertTrue(os.path.isfile(p), f"Missing baked PNG for {key}: {p}")
                arr = _read_png_zero_pil(p)
                self.assertEqual(arr.shape, (1024, 1024, 3))
                self.assertGreater(float(arr.astype(np.float32).std()), 2.0, f"Baked {key} PNG is flat!")

            # Verify tangent normal Z channel dominates (outward +Z tangent space)
            nrm_arr = _read_png_zero_pil(bake["paths"]["normal"]).astype(np.float32) / 255.0
            self.assertGreater(float(nrm_arr[..., 2].mean()), 0.75)

            # 3. sculpt_planes RNM analytical SDF integration
            self.assertEqual(data["micro_bake_mode"], "analytical_sdf")
            self.assertTrue(data["micro_applied"])
            micro_nrm_path = data["micro_paths"]["normal"]
            self.assertTrue(os.path.isfile(micro_nrm_path))
            micro_nrm = _read_png_zero_pil(micro_nrm_path)
            self.assertEqual(micro_nrm.shape, (512, 512, 3))
            self.assertGreater(float(micro_nrm.astype(np.float32).std()), 2.0)


if __name__ == "__main__":
    unittest.main()
