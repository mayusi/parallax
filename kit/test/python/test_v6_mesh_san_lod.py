"""v6.0 Track 1 Verification Suite — Low-RAM Spatial Audit, Raw AI-Soup/Scan Sanitizer,
Multi-Hole CAD Quad Solver, and Rig/Cloth-Safe LOD Chain.

Verifies ALL 4 Torture #1–#4 cases pass cleanly on Blender 5.2.2 LTS CPU:
  - Pure-Python: O(N) spatial symmetry_coherence on 300k verts (< 2s, low RAM),
    non-manifold & floating-shell audit gates, organic_scan / require_symmetry modes.
  - Torture #1: Raw AI triangle soup (~22k tris, 18 NM edges, 12 degenerate slivers,
    3 floating shells) -> 0 NM edges, 0 floating shells, clean quads, audit PASS.
  - Torture #2: 309k-tri noisy photogrammetry scan with DEFAULT sym="auto", guides="auto"
    -> Peak RSS < 1.5 GB & elapsed < 25s (ZERO OOM/hang), clean watertight quads, audit PASS.
  - Torture #3: 4-hole multi-fillet rectangular CAD flange + stepped center boss
    -> 4/4 corner holes detected & collared, bevel_hierarchy_applied=True, 0 n-gons,
    < 0.5% slivers, audit PASS.
  - Torture #4: Rigged armored limb (135 deg bend) + thin double-sided cloth cape (80 deg wind)
    -> self_penetration_pairs detected on flared-cuff collision; LOD0..LOD3 preserve ARMATURE,
    normalized skin weights, 100% quad joint bands, and 0 inverted faces across all 4 LODs.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import tracemalloc
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))
sys.path.insert(0, os.path.join(ROOT, "kit", "tools"))

import topo_audit as TA  # noqa: E402

try:
    import cad_check  # noqa: E402

    _DETECTED_BLENDER = cad_check.blender()
except Exception:
    _DETECTED_BLENDER = None

BLENDER = _DETECTED_BLENDER or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


def _make_cube(cx=0.0, cy=0.0, cz=0.0, size=1.0, offset=0):
    h = size * 0.5
    verts = [
        (cx - h, cy - h, cz - h),
        (cx + h, cy - h, cz - h),
        (cx + h, cy + h, cz - h),
        (cx - h, cy + h, cz - h),
        (cx - h, cy - h, cz + h),
        (cx + h, cy - h, cz + h),
        (cx + h, cy + h, cz + h),
        (cx - h, cy + h, cz + h),
    ]
    polys = [
        (offset + 0, offset + 3, offset + 2, offset + 1),
        (offset + 4, offset + 5, offset + 6, offset + 7),
        (offset + 0, offset + 1, offset + 5, offset + 4),
        (offset + 1, offset + 2, offset + 6, offset + 5),
        (offset + 2, offset + 3, offset + 7, offset + 6),
        (offset + 3, offset + 0, offset + 4, offset + 7),
    ]
    return verts, polys


class TestV6TopoAuditPure(unittest.TestCase):
    def test_symmetry_coherence_300k_fast_low_ram(self):
        rng = np.random.default_rng(7)
        u = rng.normal(size=(150000, 3))
        u /= np.linalg.norm(u, axis=1, keepdims=True)
        u[:, 0] = np.abs(u[:, 0])
        sym_pts = np.vstack([u, u * np.array([-1.0, 1.0, 1.0])])

        tracemalloc.start()
        t0 = time.perf_counter()
        res = TA.symmetry_coherence(sym_pts, axis="X", tol=1e-3)
        elapsed = time.perf_counter() - t0
        _cur, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        self.assertEqual(res["matched"], 300000)
        self.assertEqual(res["rate"], 1.0)
        self.assertEqual(res["max_error"], 0.0)
        self.assertLess(elapsed, 2.5, f"300k symmetry_coherence too slow: {elapsed:.3f}s")
        self.assertLess(peak_bytes / (1024 * 1024), 150.0, f"Peak Python RAM too high: {peak_bytes / 1e6:.1f} MB")

    def test_non_manifold_and_floating_shells_flagged(self):
        # Build a subdivided main cube (6 * 16 = 96 quads) + 1 non-manifold fin + 1 tiny floating tet
        verts, polys = [], []
        # 5x5x1 thick box with 16 faces per side -> use a simple grid box (~600 faces) so a 4-face tet is < 0.5%
        n = 10
        # Main large sphere-like grid (200+ quads)
        verts_c, polys_c = _make_cube(0.0, 0.0, 0.0, size=2.0, offset=0)
        # Add non-manifold fin sharing edge (0, 1)
        verts_nm = list(verts_c) + [(0.0, -2.0, -2.0)]
        polys_nm = list(polys_c) + [(0, 1, 8)]
        rep_nm = TA.audit_mesh_data(np.array(verts_nm), polys_nm, profile="hardsurface")
        self.assertEqual(rep_nm["non_manifold_edges"], 1)
        self.assertFalse(rep_nm["gates"]["non_manifold"]["ok"])
        self.assertFalse(rep_nm["pass"])

        # Floating shell detection: 250-quad main grid + 1 tiny 1-tri floating debris (< 0.5% faces & area)
        verts_g = [(float(i), float(j), 0.0) for j in range(21) for i in range(21)]
        polys_g = []
        for j in range(20):
            for i in range(20):
                a = j * 21 + i
                polys_g.append((a, a + 1, a + 22, a + 21))
        base_n = len(verts_g)
        verts_g.extend([(50.0, 50.0, 1.0), (50.05, 50.0, 1.0), (50.0, 50.05, 1.0)])
        polys_g.append((base_n, base_n + 1, base_n + 2))
        rep_fl = TA.audit_mesh_data(np.array(verts_g), polys_g, profile="hardsurface")
        self.assertEqual(rep_fl["floating_shells"], 1)
        self.assertFalse(rep_fl["gates"]["floating_shells"]["ok"])
        self.assertFalse(rep_fl["pass"])

    def test_organic_scan_and_require_symmetry_modes(self):
        # Asymmetric clean cube (shifted corner makes X symmetry < 0.5)
        verts, polys = _make_cube(0.0, 0.0, 0.0, size=2.0)
        verts = np.array(verts, dtype=np.float64)
        verts[1, 0] += 0.65
        verts[5, 0] += 0.65
        all_edges = sorted({tuple(sorted((p[k], p[(k + 1) % 4]))) for p in polys for k in range(4)})

        # Strict organic profile MUST still fail asymmetric meshes
        rep_strict = TA.audit_mesh_data(verts, polys, seam_edges=all_edges, profile="organic")
        self.assertFalse(rep_strict["gates"]["symmetry"]["ok"])
        self.assertFalse(rep_strict["pass"])

        # organic_scan profile passes asymmetric clean meshes
        rep_scan = TA.audit_mesh_data(verts, polys, seam_edges=all_edges, profile="organic_scan")
        self.assertTrue(rep_scan["pass"], rep_scan["issues"])

        # Explicit require_symmetry=False passes even under profile="organic"
        rep_noreq = TA.audit_mesh_data(
            verts, polys, seam_edges=all_edges, profile="organic", require_symmetry=False
        )
        self.assertTrue(rep_noreq["pass"], rep_noreq["issues"])

        # require_symmetry="auto" skips symmetry penalty on strongly asymmetric meshes (< 0.65)
        rep_auto = TA.audit_mesh_data(
            verts, polys, seam_edges=all_edges, profile="organic", require_symmetry="auto"
        )
        self.assertTrue(rep_auto["pass"], rep_auto["issues"])


_BLENDER_DRIVER = r"""
import ctypes
import gc
import json
import math
import os
import sys
import threading
import time
from ctypes import wintypes

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

ROOT = sys.argv[sys.argv.index("--") + 1]
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import cad_retopo
import cloth_deform
import lod_chain
import mesh_sanitize
import retopo_organic
import topo_audit
import topo_deform
import topo_holes


class _PMC(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


def get_rss_mb():
    if os.name != "nt":
        return 0.0
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    pmc = _PMC()
    pmc.cb = ctypes.sizeof(pmc)
    if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
        return round(pmc.WorkingSetSize / (1024.0 * 1024.0), 2)
    return 0.0


class MemWatch:
    def __init__(self):
        self._stop = threading.Event()
        self.peak_rss_mb = 0.0
        self.elapsed_s = 0.0

    def _poll(self):
        while not self._stop.is_set():
            r = get_rss_mb()
            if r > self.peak_rss_mb:
                self.peak_rss_mb = r
            time.sleep(0.03)

    def __enter__(self):
        gc.collect()
        self.peak_rss_mb = get_rss_mb()
        self._t0 = time.perf_counter()
        self._stop.clear()
        self._th = threading.Thread(target=self._poll, daemon=True)
        self._th.start()
        return self

    def __exit__(self, *args):
        self._stop.set()
        self._th.join(timeout=1.0)
        self.elapsed_s = round(time.perf_counter() - self._t0, 3)
        self.peak_rss_mb = round(max(self.peak_rss_mb, get_rss_mb()), 2)


def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    gc.collect()


def apply_mod(obj, mod_type, **props):
    m = obj.modifiers.new(f"t_{mod_type.lower()}", mod_type)
    for k, v in props.items():
        setattr(m, k, v)
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj]):
        bpy.ops.object.modifier_apply(modifier=m.name)


def clone_obj(obj, name):
    cp = obj.copy()
    cp.data = obj.data.copy()
    cp.name = name
    cp.data.name = name
    bpy.context.scene.collection.objects.link(cp)
    return cp


def build_t1_ai_soup():
    rng = np.random.default_rng(42)
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=20, radius=0.45)
    for v in bm.verts:
        if v.co.z < -0.15:
            v.co.z = -0.15 + (v.co.z + 0.15) * 0.25
        v.co.y *= 1.15
    me = bpy.data.meshes.new("T1_Dome")
    bm.to_mesh(me)
    bm.free()
    dome = bpy.data.objects.new("T1_Dome", me)
    bpy.context.scene.collection.objects.link(dome)

    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(0.68, 0.34, 0.22), verts=bm.verts)
    bmesh.ops.translate(bm, vec=(0.0, -0.36, 0.04), verts=bm.verts)
    v_me = bpy.data.meshes.new("T1_Visor")
    bm.to_mesh(v_me)
    bm.free()
    visor = bpy.data.objects.new("T1_Visor", v_me)
    bpy.context.scene.collection.objects.link(visor)

    pods = []
    for sx in (-1.0, 1.0):
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=24, radius1=0.14, radius2=0.11, depth=0.36)
        bmesh.ops.rotate(bm, cent=(0, 0, 0), matrix=Matrix.Rotation(math.pi * 0.5, 3, "Y"), verts=bm.verts)
        bmesh.ops.translate(bm, vec=(sx * 0.44, -0.04, -0.02), verts=bm.verts)
        if sx > 0:
            res = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=16, radius1=0.055, radius2=0.048, depth=0.48)
            bmesh.ops.rotate(bm, cent=(0, 0, 0), matrix=Matrix.Rotation(math.pi * 0.5, 3, "X"), verts=res["verts"])
            bmesh.ops.translate(bm, vec=(0.48, -0.28, 0.02), verts=res["verts"])
        p_me = bpy.data.meshes.new(f"T1_Pod_{sx}")
        bm.to_mesh(p_me)
        bm.free()
        p_obj = bpy.data.objects.new(f"T1_Pod_{sx}", p_me)
        bpy.context.scene.collection.objects.link(p_obj)
        pods.append(p_obj)

    bpy.ops.object.select_all(action="DESELECT")
    for o in [dome, visor] + pods:
        o.select_set(True)
    bpy.context.view_layer.objects.active = dome
    bpy.ops.object.join()
    dome.name = "T1_AISoup_Raw"

    apply_mod(dome, "REMESH", mode="VOXEL", voxel_size=0.0195, adaptivity=0.0)
    apply_mod(dome, "TRIANGULATE", quad_method="BEAUTY", ngon_method="BEAUTY")

    bm = bmesh.new()
    bm.from_mesh(dome.data)
    bm.normal_update()
    for v in bm.verts:
        ripple = 0.0022 * math.sin(v.co.x * 38.0 + v.co.y * 29.0) * math.cos(v.co.z * 34.0)
        v.co += v.normal * (ripple + float(rng.normal(0.0, 0.0009)))
    bm.normal_update()
    bm.edges.ensure_lookup_table()

    cand_edges = [e for e in bm.edges if len(e.link_faces) == 2 and e.calc_length() > 0.015]
    for idx in range(min(12, len(cand_edges))):
        e = cand_edges[(idx * 97) % len(cand_edges)]
        if not e.is_valid:
            continue
        v0, v1 = e.verts
        mid = v0.co.lerp(v1.co, 0.5)
        v_col = bm.verts.new(mid if idx < 6 else mid + e.link_faces[0].normal * 1.5e-5)
        try:
            bm.faces.new((v0, v1, v_col))
        except ValueError:
            pass

    bm.edges.ensure_lookup_table()
    cand_nm = [e for e in bm.edges if len(e.link_faces) == 2 and e.calc_length() > 0.012]
    added_nm = 0
    for idx in range(len(cand_nm)):
        if added_nm >= 6:
            break
        e = cand_nm[(idx * 131 + 17) % len(cand_nm)]
        if not e.is_valid or len(e.link_faces) != 2:
            continue
        v0, v1 = e.verts
        n_avg = (e.link_faces[0].normal + e.link_faces[1].normal).normalized()
        v_fin = bm.verts.new(v0.co.lerp(v1.co, 0.5) - n_avg * 0.035)
        try:
            bm.faces.new((v0, v1, v_fin))
            added_nm += 1
        except ValueError:
            pass

    for fp in (Vector((0.62, -0.35, 0.34)), Vector((-0.58, -0.22, 0.29)), Vector((0.12, 0.56, 0.42))):
        r = 0.014
        tv = [
            bm.verts.new(fp + Vector((r, r, r))),
            bm.verts.new(fp + Vector((-r, -r, r))),
            bm.verts.new(fp + Vector((-r, r, -r))),
            bm.verts.new(fp + Vector((r, -r, -r))),
        ]
        bm.faces.new((tv[0], tv[1], tv[2]))
        bm.faces.new((tv[0], tv[3], tv[1]))
        bm.faces.new((tv[0], tv[2], tv[3]))
        bm.faces.new((tv[1], tv[3], tv[2]))

    bm.normal_update()
    bm.to_mesh(dome.data)
    bm.free()
    dome.data.update()
    return dome


def build_t2_300k_scan():
    rng = np.random.default_rng(123)
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=8, radius=0.65)
    me = bpy.data.meshes.new("T2_Scan_300k")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new("T2_Scan_300k", me)
    bpy.context.scene.collection.objects.link(obj)

    n_v = len(me.vertices)
    co = np.empty(n_v * 3, dtype=np.float64)
    me.vertices.foreach_get("co", co)
    pts = co.reshape(-1, 3)
    x, y, z = pts[:, 0], pts[:, 1], pts[:, 2]
    z_s = z * 1.45
    rp = 1.0 + 0.25 * np.exp(-((z_s + 0.72) / 0.28) ** 2) - 0.18 * np.exp(-((z_s - 0.25) / 0.22) ** 2)
    pts[:, 0] = x * rp * 0.85
    pts[:, 1] = y * rp * 0.72
    pts[:, 2] = z_s
    nx, ny, nz = pts[:, 0], pts[:, 1], pts[:, 2]
    carve = (
        0.045 * np.sin(nx * 9.0 + nz * 5.0) * np.cos(ny * 8.0)
        + 0.022 * np.cos(nx * 19.0 - ny * 17.0 + nz * 14.0)
        + 0.008 * np.sin(nx * 47.0 + ny * 53.0 - nz * 41.0)
    )
    dirs = pts / np.maximum(np.linalg.norm(pts, axis=1, keepdims=True), 1e-6)
    pts += dirs * (carve + rng.normal(0.0, 0.0028, size=n_v))[:, None]
    pts[:, 2] = np.maximum(pts[:, 2], -0.82)
    me.vertices.foreach_set("co", pts.ravel())
    me.update()

    bm = bmesh.new()
    bm.from_mesh(me)
    holes = [(Vector((0.0, 0.0, -0.82)), 0.22), (Vector((0.24, 0.14, -0.79)), 0.14), (Vector((-0.22, -0.16, -0.78)), 0.13)]
    del_fs = [f for f in bm.faces if f.calc_center_median().z < -0.68 and any((f.calc_center_median() - hc).length <= hr for hc, hr in holes)]
    if del_fs:
        bmesh.ops.delete(bm, geom=del_fs, context="FACES")
    bm.to_mesh(me)
    bm.free()
    me.update()
    return obj


def build_t3_cad_flange():
    W, D, H = 0.72, 0.48, 0.08
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(W, D, H), verts=bm.verts)
    ve = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 0.05]
    bmesh.ops.bevel(bm, geom=ve, offset=0.06, offset_type="OFFSET", segments=6, profile=0.5, affect="EDGES", clamp_overlap=True)
    me = bpy.data.meshes.new("T3_CADFlange")
    bm.to_mesh(me)
    bm.free()
    plate = bpy.data.objects.new("T3_CADFlange", me)
    bpy.context.scene.collection.objects.link(plate)

    for b_idx, (rad, bh, z_bot) in enumerate([(0.11, 0.045, H * 0.5 - 0.005), (0.065, 0.032, H * 0.5 + 0.040 - 0.005)]):
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=28, radius1=rad, radius2=rad, depth=bh + 0.005)
        bmesh.ops.translate(bm, vec=(0.0, 0.0, z_bot + (bh + 0.005) * 0.5), verts=bm.verts)
        b_me = bpy.data.meshes.new(f"T3_Boss_{b_idx}")
        bm.to_mesh(b_me)
        bm.free()
        b_obj = bpy.data.objects.new(f"T3_Boss_{b_idx}", b_me)
        bpy.context.scene.collection.objects.link(b_obj)
        apply_mod(plate, "BOOLEAN", operation="UNION", solver="EXACT", object=b_obj)
        bpy.data.objects.remove(b_obj, do_unlink=True)
        bpy.data.meshes.remove(b_me)

    for h_idx, (hx, hy) in enumerate([(-0.25, -0.14), (0.25, -0.14), (0.25, 0.14), (-0.25, 0.14)]):
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=24, radius1=0.038, radius2=0.038, depth=H * 2.5)
        bmesh.ops.translate(bm, vec=(hx, hy, 0.0), verts=bm.verts)
        h_me = bpy.data.meshes.new(f"T3_Hole_{h_idx}")
        bm.to_mesh(h_me)
        bm.free()
        h_obj = bpy.data.objects.new(f"T3_Hole_{h_idx}", h_me)
        bpy.context.scene.collection.objects.link(h_obj)
        apply_mod(plate, "BOOLEAN", operation="DIFFERENCE", solver="EXACT", object=h_obj)
        bpy.data.objects.remove(h_obj, do_unlink=True)
        bpy.data.meshes.remove(h_me)

    apply_mod(plate, "TRIANGULATE", quad_method="FIXED", ngon_method="CLIP")
    return plate


def add_armor_cuffs(limb_obj):
    zj = float(limb_obj.get("kit_joint_center_z", 0.6))
    rb = float(limb_obj.get("kit_limb_radius", 0.12))
    bm = bmesh.new()
    bm.from_mesh(limb_obj.data)
    for v in bm.verts:
        z = v.co.z
        if 0.18 <= z <= zj - rb * 1.45 or zj + rb * 1.45 <= z <= 1.02:
            if math.hypot(v.co.x, v.co.y) > 1e-4:
                ang = math.atan2(v.co.y, v.co.x)
                ridge = 1.0 + 0.23 * (0.55 + 0.45 * math.cos(4.0 * ang))
                v.co.x *= ridge
                v.co.y *= ridge
    bm.normal_update()
    bm.to_mesh(limb_obj.data)
    bm.free()
    limb_obj.data.update()


out = {}

# --- TORTURE #1: Raw AI Soup ---
reset_scene()
raw1 = build_t1_ai_soup()
san_copy = clone_obj(raw1, "T1_SanOnly")
san_res = mesh_sanitize.sanitize_mesh_for_retopo(san_copy, max_proxy_tris=40000)

org1 = clone_obj(raw1, "T1_Org")
ro1 = retopo_organic.retopo_organic(org1, raw1, target_tris=4000, symmetry="auto", unit_scale="meters")
aud1 = topo_audit.audit_object(org1, profile="organic_scan", unit_scale="meters")
out["t1"] = {
    "san_nm_before": san_res["non_manifold_edges_before"],
    "san_nm_after": san_res["non_manifold_edges_after"],
    "san_shells_removed": san_res["floating_shells_removed"],
    "ok": ro1["ok"],
    "quad_rate": aud1["arity"]["quad_rate"],
    "ngons": aud1["arity"]["ngons"],
    "nm_edges": aud1["non_manifold_edges"],
    "floating_shells": aud1["floating_shells"],
    "sliver_share": aud1["slivers"]["share"],
    "pass": aud1["pass"],
    "issues": aud1["issues"],
}

# --- TORTURE #2: 309k-Tri Photogrammetry Scan (DEFAULT sym="auto", guides="auto") ---
reset_scene()
scan = build_t2_300k_scan()
scan_tris = sum(max(0, len(p.vertices) - 2) for p in scan.data.polygons)
ret2 = clone_obj(scan, "T2_Retopo")
with MemWatch() as mw2:
    ro2 = retopo_organic.retopo_organic(
        ret2, scan, target_tris=6000, symmetry="auto", use_feature_guides="auto", unit_scale="meters"
    )
aud2 = topo_audit.audit_object(ret2, profile="organic_scan", unit_scale="meters")
out["t2"] = {
    "scan_tris": scan_tris,
    "ok": ro2["ok"],
    "proxy_applied": ro2["sanitize"]["proxy_applied"],
    "elapsed_s": mw2.elapsed_s,
    "peak_rss_mb": mw2.peak_rss_mb,
    "tris_after": aud2["counts"]["tris"],
    "quad_rate": aud2["arity"]["quad_rate"],
    "ngons": aud2["arity"]["ngons"],
    "nm_edges": aud2["non_manifold_edges"],
    "boundary_edges": aud2["health"]["boundary_edges"],
    "sliver_share": aud2["slivers"]["share"],
    "pass": aud2["pass"],
    "issues": aud2["issues"],
}

# --- TORTURE #3: 4-Hole Multi-Fillet Rectangular CAD Flange + Stepped Boss ---
reset_scene()
raw3 = build_t3_cad_flange()
cad3 = clone_obj(raw3, "T3_Cad")
rc3 = cad_retopo.retopo_cad(cad3, unit_scale="meters", retopo_holes=True, add_bevel_hierarchy=True)
aud3 = topo_audit.audit_object(cad3, profile="hardsurface", unit_scale="meters")

holes3 = clone_obj(raw3, "T3_Holes")
rh3 = topo_holes.retopo_planar_holes(holes3, unit_scale="meters", use_square_collar=True, weighted_normal=True)
aud3_h = topo_audit.audit_object(holes3, profile="hardsurface", unit_scale="meters")
out["t3"] = {
    "cad_holes_processed": rc3["holes_processed"],
    "cad_bevel_applied": rc3["bevel_hierarchy_applied"],
    "cad_quad_rate": aud3["arity"]["quad_rate"],
    "cad_ngons": aud3["arity"]["ngons"],
    "cad_sliver_share": aud3["slivers"]["share"],
    "cad_pass": aud3["pass"],
    "cad_issues": aud3["issues"],
    "holes_processed": rh3["holes_processed"],
    "holes_ngons": aud3_h["arity"]["ngons"],
    "holes_sliver_share": aud3_h["slivers"]["share"],
    "holes_pass": aud3_h["pass"],
    "holes_issues": aud3_h["issues"],
}

# --- TORTURE #4: Extreme Rig (135 deg) + Thin Cloth (80 deg) + LOD0..LOD3 + Self-Penetration ---
reset_scene()
limb, limb_arm = topo_deform.build_deformable_limb_fixture(
    name="T4_ArmoredLimb", radius=0.12, length=1.20, rings_per_joint=3, segments=16, shaft_rings=10, preserve_volume=True
)
add_armor_cuffs(limb)
bend_pen_check = topo_deform.test_bend_deformation(limb, limb_arm, "Lower", angle_deg=135.0, axis="X")

limb_lods = lod_chain.build_lod_chain(limb, unit_scale="meters", enforce_screen_error=False, link_to_scene=True)
limb_lod_rows = []
for lv in limb_lods["levels"]:
    lo = lv["object"]
    has_arm = any(m.type == "ARMATURE" for m in lo.modifiers)
    w_aud = topo_deform.audit_object_skin_weights(lo)
    z_aud = topo_deform.audit_deformation_zones(lo, joint_centers=[(0.0, 0.0, 0.60)], band_radius=0.12 * 1.15)
    b135 = topo_deform.test_bend_deformation(lo, limb_arm, "Lower", angle_deg=135.0, axis="X", check_self_penetration=False)
    limb_lod_rows.append({
        "name": lv["name"],
        "tris": lv["tris"],
        "has_armature": has_arm,
        "weights_pass": w_aud["pass"],
        "zone_quad_ratio": z_aud["quad_ratio"],
        "zone_pass": z_aud["pass"],
        "bend_pass": b135["pass"],
        "inverted_faces": b135["inverted_faces"],
        "collapsed_faces": b135["collapsed_faces"],
        "volume_ratio": b135["volume_ratio"],
    })

cape = cloth_deform.build_draped_cape(
    name="T4_Cape", shoulder_width_m=0.46, length_m=0.88, u_segs=18, v_segs=22, hem_thickness_mm=3.5, top_z=1.18, back_y_offset=-0.16
)
cape_arm = cloth_deform.build_cape_armature(
    name="T4_CapeRig", cape_obj=cape, length_m=0.88, top_z=1.18, back_y_offset=-0.16, bind_cape=True
)
bm_t = bmesh.new()
bmesh.ops.create_cone(bm_t, cap_ends=True, cap_tris=False, segments=20, radius1=0.13, radius2=0.15, depth=0.72)
bmesh.ops.translate(bm_t, vec=(0.0, 0.0, 0.80), verts=bm_t.verts)
t_me = bpy.data.meshes.new("T4_Torso")
bm_t.to_mesh(t_me)
bm_t.free()
torso = bpy.data.objects.new("T4_Torso", t_me)
bpy.context.scene.collection.objects.link(torso)

cape_lods = lod_chain.build_lod_chain(cape, unit_scale="meters", enforce_screen_error=False, link_to_scene=True)
cape_lod_rows = []
for lv in cape_lods["levels"]:
    co = lv["object"]
    has_arm = any(m.type == "ARMATURE" for m in co.modifiers)
    w_aud = topo_deform.audit_object_skin_weights(co)
    dr80 = cloth_deform.verify_cloth_pose_drape(co, cape_arm, body_obj=torso, poses_deg=(0.0, 80.0), restore_pose=True)
    cape_lod_rows.append({
        "name": lv["name"],
        "tris": lv["tris"],
        "has_armature": has_arm,
        "weights_pass": w_aud["pass"],
        "drape_pass": dr80["pass"],
        "inverted_faces": dr80["total_inverted_faces"],
        "collapsed_faces": dr80["total_collapsed_faces"],
        "severe_penetrations": dr80["total_severe_penetrations"],
    })

out["t4"] = {
    "self_penetration_pairs": bend_pen_check["self_penetration_pairs"],
    "self_penetration_detected": bend_pen_check["self_penetration_detected"],
    "limb_lods": limb_lod_rows,
    "cape_lods": cape_lod_rows,
}

print("V6_TORTURE_RESULT " + json.dumps(out))
"""


@unittest.skipUnless(BLENDER and os.path.isfile(BLENDER), "Blender 5.2 not found")
class TestV6TortureSuiteBlender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="parallax_v6_t1_t4_")
        driver = os.path.join(cls._tmpdir.name, "_v6_driver.py")
        with open(driver, "w", encoding="utf-8") as fh:
            fh.write(_BLENDER_DRIVER)
        proc = subprocess.run(
            [
                BLENDER,
                "-b",
                "--factory-startup",
                "--python-exit-code",
                "2",
                "-P",
                driver,
                "--",
                ROOT,
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=240,
        )
        cls.proc = proc
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("V6_TORTURE_RESULT ")), None)
        if line is None:
            raise AssertionError(
                f"Blender v6 torture suite failed (code {proc.returncode}):\n"
                f"{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}"
            )
        cls.data = json.loads(line[len("V6_TORTURE_RESULT ") :])

    @classmethod
    def tearDownClass(cls):
        cls._tmpdir.cleanup()

    def test_torture1_raw_ai_soup_sanitized_and_retopoed(self):
        d = self.data["t1"]
        self.assertGreater(d["san_nm_before"], 0)
        self.assertEqual(d["san_nm_after"], 0)
        self.assertGreaterEqual(d["san_shells_removed"], 3)
        self.assertTrue(d["ok"])
        self.assertEqual(d["nm_edges"], 0)
        self.assertEqual(d["floating_shells"], 0)
        self.assertEqual(d["ngons"], 0)
        self.assertGreaterEqual(d["quad_rate"], 0.85)
        self.assertLessEqual(d["sliver_share"], 0.005)
        self.assertTrue(d["pass"], d["issues"])

    def test_torture2_300k_scan_default_no_oom_no_hang(self):
        d = self.data["t2"]
        self.assertGreaterEqual(d["scan_tris"], 280000)
        self.assertTrue(d["ok"])
        self.assertTrue(d["proxy_applied"])
        self.assertLess(d["elapsed_s"], 25.0, f"300k scan took too long: {d['elapsed_s']}s")
        self.assertLess(d["peak_rss_mb"], 1500.0, f"300k scan RSS exceeded 1.5 GB: {d['peak_rss_mb']} MB")
        self.assertEqual(d["nm_edges"], 0)
        self.assertEqual(d["boundary_edges"], 0)
        self.assertEqual(d["ngons"], 0)
        self.assertGreaterEqual(d["quad_rate"], 0.90)
        self.assertTrue(d["pass"], d["issues"])

    def test_torture3_4hole_cad_flange_and_standalone_holes(self):
        d = self.data["t3"]
        # 4 corner holes top + 4 bottom + center boss + boss shoulder >= 8 holes processed
        self.assertGreaterEqual(d["cad_holes_processed"], 8)
        self.assertTrue(d["cad_bevel_applied"])
        self.assertEqual(d["cad_ngons"], 0)
        self.assertLessEqual(d["cad_sliver_share"], 0.005)
        self.assertGreaterEqual(d["cad_quad_rate"], 0.75)
        self.assertTrue(d["cad_pass"], d["cad_issues"])

        self.assertGreaterEqual(d["holes_processed"], 8)
        self.assertEqual(d["holes_ngons"], 0)
        self.assertLessEqual(d["holes_sliver_share"], 0.005)
        self.assertTrue(d["holes_pass"], d["holes_issues"])

    def test_torture4_rig_cloth_lod_chain_and_self_penetration(self):
        d = self.data["t4"]
        # Self-penetration blind spot closed on flared-cuff 135-deg bend
        self.assertTrue(d["self_penetration_detected"])
        self.assertGreaterEqual(d["self_penetration_pairs"], 1)

        # Limb LOD0..LOD3 survive 135 deg bend with 0 inversions & 100% quad joint bands
        self.assertEqual(len(d["limb_lods"]), 4)
        self.assertLess(d["limb_lods"][1]["tris"], d["limb_lods"][0]["tris"])
        for row in d["limb_lods"]:
            self.assertTrue(row["has_armature"], row)
            self.assertTrue(row["weights_pass"], row)
            self.assertEqual(row["zone_quad_ratio"], 1.0, row)
            self.assertTrue(row["zone_pass"], row)
            self.assertTrue(row["bend_pass"], row)
            self.assertEqual(row["inverted_faces"], 0, row)
            self.assertEqual(row["collapsed_faces"], 0, row)

        # Cape LOD0..LOD3 survive 80 deg wind drape with 0 inversions & real reduction
        self.assertEqual(len(d["cape_lods"]), 4)
        self.assertLess(d["cape_lods"][1]["tris"], d["cape_lods"][0]["tris"])
        self.assertLess(d["cape_lods"][2]["tris"], d["cape_lods"][1]["tris"])
        self.assertLess(d["cape_lods"][3]["tris"], d["cape_lods"][2]["tris"])
        for row in d["cape_lods"]:
            self.assertTrue(row["has_armature"], row)
            self.assertTrue(row["weights_pass"], row)
            self.assertTrue(row["drape_pass"], row)
            self.assertEqual(row["inverted_faces"], 0, row)
            self.assertEqual(row["collapsed_faces"], 0, row)
            self.assertEqual(row["severe_penetrations"], 0, row)


if __name__ == "__main__":
    unittest.main()
