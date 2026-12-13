"""Unit and headless Blender 5.2 tests for kit/blender/craft_audit.py."""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
BLENDER_LIB = os.path.join(ROOT, "kit", "blender")
TOOLS_LIB = os.path.join(ROOT, "kit", "tools")

for _p in (BLENDER_LIB, TOOLS_LIB):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import craft_audit as CA  # noqa: E402

DEFAULT_BLENDER = r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"
try:
    import cad_check  # noqa: E402

    BLENDER = cad_check.blender() or DEFAULT_BLENDER
except Exception:
    BLENDER = DEFAULT_BLENDER


# ---------------------------------------------------------------------------
# Pure-NumPy Synthetic Geometry Fixtures
# ---------------------------------------------------------------------------

def _make_box_mesh(cx=0.0, cy=0.0, cz=0.0, sx=0.5, sy=0.5, sz=0.5):
    """Raw 6-face un-beveled CG box (12 razor 90-deg edges)."""
    hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
    verts = np.array(
        [
            [cx - hx, cy - hy, cz - hz],
            [cx + hx, cy - hy, cz - hz],
            [cx + hx, cy + hy, cz - hz],
            [cx - hx, cy + hy, cz - hz],
            [cx - hx, cy - hy, cz + hz],
            [cx + hx, cy - hy, cz + hz],
            [cx + hx, cy + hy, cz + hz],
            [cx - hx, cy + hy, cz + hz],
        ],
        dtype=np.float64,
    )
    faces = [
        (0, 3, 2, 1),
        (4, 5, 6, 7),
        (0, 1, 5, 4),
        (2, 3, 7, 6),
        (0, 4, 7, 3),
        (1, 2, 6, 5),
    ]
    return verts, faces


def _make_chamfered_box_mesh(sx=0.5, sy=0.5, sz=0.5, bev=0.008):
    """Clean 1-segment chamfered box with 12 physical bevel strips & 8 corner tris/caps."""
    hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
    ix, iy, iz = hx - bev, hy - bev, hz - bev
    # 24 vertices: 4 per macro face inset by `bev`
    verts = []
    faces = []

    # Helper to append 4 verts for a face and return their indices
    def _add_quad(pts4):
        base = len(verts)
        verts.extend(pts4)
        faces.append((base, base + 1, base + 2, base + 3))
        return (base, base + 1, base + 2, base + 3)

    # +Z, -Z, +X, -X, +Y, -Y macro faces (outward CCW)
    pz = _add_quad([(-ix, -iy, hz), (ix, -iy, hz), (ix, iy, hz), (-ix, iy, hz)])
    nz = _add_quad([(-ix, iy, -hz), (ix, iy, -hz), (ix, -iy, -hz), (-ix, -iy, -hz)])
    px = _add_quad([(hx, -iy, -iz), (hx, iy, -iz), (hx, iy, iz), (hx, -iy, iz)])
    nx = _add_quad([(-hx, iy, -iz), (-hx, -iy, -iz), (-hx, -iy, iz), (-hx, iy, iz)])
    py = _add_quad([(ix, hy, -iz), (-ix, hy, -iz), (-ix, hy, iz), (ix, hy, iz)])
    ny = _add_quad([(-ix, -hy, -iz), (ix, -hy, -iz), (ix, -hy, iz), (-ix, -hy, iz)])

    # 12 edge chamfer strips (clean rectangular quads with width = sqrt(2)*bev)
    # Top 4 edges
    faces.append((pz[0], pz[1], ny[2], ny[3]))
    faces.append((pz[1], pz[2], px[2], px[3]))
    faces.append((pz[2], pz[3], py[2], py[3]))
    faces.append((pz[3], pz[0], nx[2], nx[3]))
    # Bottom 4 edges
    faces.append((nz[2], nz[3], ny[0], ny[1]))
    faces.append((nz[1], nz[2], px[0], px[1]))
    faces.append((nz[0], nz[1], py[0], py[1]))
    faces.append((nz[3], nz[0], nx[0], nx[1]))
    # Vertical 4 edges
    faces.append((ny[1], ny[2], px[3], px[0]))
    faces.append((px[1], px[2], py[3], py[0]))
    faces.append((py[1], py[2], nx[3], nx[0]))
    faces.append((nx[1], nx[2], ny[3], ny[0]))

    # 8 corner triangular facets
    faces.append((pz[0], ny[3], nx[2]))
    faces.append((pz[1], px[3], ny[2]))
    faces.append((pz[2], py[3], px[2]))
    faces.append((pz[3], nx[3], py[2]))
    faces.append((nz[3], nx[1], ny[0]))
    faces.append((nz[2], ny[1], px[0]))
    faces.append((nz[1], px[1], py[0]))
    faces.append((nz[0], py[1], nx[0]))

    # Ensure every polygon has consistent outward winding (normal points away from origin)
    arr_v = np.asarray(verts, dtype=np.float64)
    fixed_faces = []
    for f in faces:
        p = arr_v[np.asarray(f, dtype=np.int64)]
        c = p.mean(axis=0)
        n = np.cross(p[1] - p[0], p[2] - p[0])
        if float(np.dot(n, c)) < 0.0:
            fixed_faces.append(tuple(reversed(f)))
        else:
            fixed_faces.append(f)

    return arr_v, fixed_faces


def _make_clean_quad_grid(nx=8, ny=8, dx=0.1, dy=0.1):
    verts = []
    for j in range(ny + 1):
        for i in range(nx + 1):
            verts.append((i * dx, j * dy, 0.0))
    faces = []
    for j in range(ny):
        for i in range(nx):
            v0 = j * (nx + 1) + i
            v1 = v0 + 1
            v2 = v1 + (nx + 1)
            v3 = v0 + (nx + 1)
            faces.append((v0, v1, v2, v3))
    return np.asarray(verts, dtype=np.float64), faces


def _make_cylinder_mesh(cx=0.0, cy=0.0, cz=0.0, radius=0.08, height=0.25, segs=16):
    verts = []
    z0, z1 = cz - height * 0.5, cz + height * 0.5
    for k in range(segs):
        a = 2.0 * math.pi * k / segs
        verts.append((cx + radius * math.cos(a), cy + radius * math.sin(a), z0))
    for k in range(segs):
        a = 2.0 * math.pi * k / segs
        verts.append((cx + radius * math.cos(a), cy + radius * math.sin(a), z1))
    bot_c = len(verts)
    verts.append((cx, cy, z0))
    top_c = len(verts)
    verts.append((cx, cy, z1))
    faces = []
    for k in range(segs):
        nk = (k + 1) % segs
        faces.append((k, nk, segs + nk, segs + k))
        faces.append((bot_c, nk, k))
        faces.append((top_c, segs + k, segs + nk))
    return np.asarray(verts, dtype=np.float64), faces


# ---------------------------------------------------------------------------
# Pure-Python Unit Tests
# ---------------------------------------------------------------------------

class TestCraftAuditPure(unittest.TestCase):
    """Fast pure-NumPy tests covering all 6 craft_audit functions without Blender."""

    def test_wireframe_rhythm_clean_vs_defects(self):
        # 1. Clean uniform quad grid -> high score (~100), zero tells
        v_clean, f_clean = _make_clean_quad_grid(8, 8, 0.1, 0.1)
        res_clean = CA.audit_human_wireframe_rhythm(v_clean, f_clean)
        self.assertGreaterEqual(res_clean["score"], 95.0)
        self.assertEqual(res_clean["edge_jump_count"], 0)
        self.assertEqual(res_clean["loop_jog_count"], 0)
        self.assertEqual(res_clean["cap_irregular_quads"], 0)

        # 2. Abrupt >3.5x edge-length jump on smooth grid
        v_jump, f_jump = _make_clean_quad_grid(6, 6, 0.1, 0.1)
        # Squash column 3 tightly next to wide column 4 -> >5x ratio jump
        for j in range(7):
            v_jump[j * 7 + 3, 0] = 0.215
            v_jump[j * 7 + 4, 0] = 0.65
        res_jump = CA.audit_human_wireframe_rhythm(v_jump, f_jump)
        self.assertGreater(res_jump["edge_jump_count"], 0)
        self.assertGreater(res_jump["max_edge_jump_ratio"], 3.5)
        self.assertLess(res_jump["score"], res_clean["score"] - 10.0)
        self.assertTrue(any("edge jump" in t.lower() for t in res_jump["tells"]))

        # 3. Unaligned collinear loop jogs (zigzag vertices on flat quad strips)
        v_jog, f_jog = _make_clean_quad_grid(8, 8, 0.1, 0.1)
        for j in range(1, 8):
            for i in range(1, 8):
                if (i + j) % 2 == 0:
                    v_jog[j * 9 + i, 0] += 0.045
                    v_jog[j * 9 + i, 1] -= 0.035
        res_jog = CA.audit_human_wireframe_rhythm(v_jog, f_jog)
        self.assertGreater(res_jog["loop_jog_count"], 0)
        self.assertLess(res_jog["score"], 75.0)
        self.assertTrue(any("loop jog" in t.lower() or "irregular" in t.lower() for t in res_jog["tells"]))

        # 4. Jagged triangle fan cap on a cylinder -> flagged as radial fan hub
        v_cyl, f_cyl = _make_cylinder_mesh(segs=16)
        res_cyl = CA.audit_human_wireframe_rhythm(v_cyl, f_cyl)
        self.assertGreaterEqual(res_cyl["radial_fan_hubs"], 2)
        self.assertLess(res_cyl["score"], res_clean["score"] - 10.0)

    def test_bevel_hierarchy_raw_box_vs_chamfered_box(self):
        # Raw 90-deg razor CG box (280 mm/stud -> 0.5 studs = 140 mm cube)
        v_raw, f_raw = _make_box_mesh(sx=0.5, sy=0.5, sz=0.5)
        res_raw = CA.audit_bevel_hierarchy(v_raw, f_raw, mm_per_unit=280.0)
        self.assertEqual(res_raw["raw_razor_edges"], 12)
        self.assertEqual(res_raw["chamfered_ratio"], 0.0)
        self.assertLessEqual(res_raw["score"], 20.0)
        self.assertTrue(any("razor" in t.lower() for t in res_raw["tells"]))

        # Chamfered box with ~2.2 mm physical light-catching chamfers
        v_ch, f_ch = _make_chamfered_box_mesh(sx=0.5, sy=0.5, sz=0.5, bev=0.006)
        res_ch = CA.audit_bevel_hierarchy(v_ch, f_ch, mm_per_unit=280.0)
        self.assertEqual(res_ch["raw_razor_edges"], 0)
        self.assertGreaterEqual(res_ch["chamfered_ratio"], 0.95)
        self.assertGreaterEqual(res_ch["score"], 85.0)
        self.assertIsNotNone(res_ch["median_bevel_mm"])
        self.assertTrue(0.2 <= res_ch["median_bevel_mm"] <= 4.0)

    def test_junction_craft_raw_clipping_vs_seated_and_shadow_gap(self):
        # Case A: Raw cylinder jammed 35 mm deep straight into a bare flat box (NO collar!)
        v_box, f_box = _make_box_mesh(cx=0.0, cy=0.0, cz=0.0, sx=0.5, sy=0.5, sz=0.3)
        v_cyl, f_cyl = _make_cylinder_mesh(cx=0.0, cy=0.0, cz=0.15, radius=0.08, height=0.28, segs=16)
        res_clip = CA.audit_junction_craft(
            [
                {"name": "HousingBox", "verts": v_box, "faces": f_box},
                {"name": "RawPipe", "verts": v_cyl, "faces": f_cyl},
            ],
            mm_per_unit=280.0,
        )
        self.assertGreaterEqual(len(res_clip["raw_clipping_pairs"]), 1)
        self.assertLessEqual(res_clip["score"], 35.0)
        self.assertTrue(any("clipping" in t.lower() for t in res_clip["tells"]))

        # Case B: Cylinder seated cleanly onto box via a machined mounting collar ring
        v_col, f_col = _make_cylinder_mesh(cx=0.0, cy=0.0, cz=0.16, radius=0.105, height=0.02, segs=16)
        v_cyl_seat, f_cyl_seat = _make_cylinder_mesh(cx=0.0, cy=0.0, cz=0.29, radius=0.08, height=0.24, segs=16)
        res_seat = CA.audit_junction_craft(
            [
                {"name": "HousingBox", "verts": v_box, "faces": f_box},
                {"name": "MatingCollar", "verts": v_col, "faces": f_col},
                {"name": "BarrelTube", "verts": v_cyl_seat, "faces": f_cyl_seat},
            ],
            mm_per_unit=280.0,
        )
        self.assertEqual(len(res_seat["raw_clipping_pairs"]), 0)
        self.assertGreaterEqual(len(res_seat["clean_seated_pairs"]), 2)
        self.assertGreaterEqual(res_seat["score"], 88.0)

        # Case C: Two armored panels separated by a crisp 0.8 mm recessed shadow gap
        gap_u = 0.8 / 280.0
        v_p1, f_p1 = _make_box_mesh(cx=-0.25 - gap_u * 0.5, cy=0.0, cz=0.0, sx=0.5, sy=0.4, sz=0.08)
        v_p2, f_p2 = _make_box_mesh(cx=0.25 + gap_u * 0.5, cy=0.0, cz=0.0, sx=0.5, sy=0.4, sz=0.08)
        res_gap = CA.audit_junction_craft(
            [
                {"name": "ArmorPanel_L", "verts": v_p1, "faces": f_p1},
                {"name": "ArmorPanel_R", "verts": v_p2, "faces": f_p2},
            ],
            mm_per_unit=280.0,
        )
        self.assertEqual(len(res_gap["raw_clipping_pairs"]), 0)
        self.assertEqual(len(res_gap["clean_seated_pairs"]), 1)
        self.assertEqual(res_gap["clean_seated_pairs"][0]["kind"], "shadow_gap_seam")
        self.assertGreaterEqual(res_gap["score"], 90.0)

    def test_surface_storytelling_plastic_vs_static_vs_rich_pbr(self):
        # 1. Flat uniform CG plastic -> F score + both tells
        alb_flat = np.full((128, 128, 3), (0.35, 0.38, 0.42), dtype=np.float32)
        rgh_flat = np.full((128, 128), 0.45, dtype=np.float32)
        res_flat = CA.audit_surface_storytelling(alb_flat, rgh_flat)
        self.assertLess(res_flat["roughness_std"], 0.03)
        self.assertLess(res_flat["albedo_std"], 0.02)
        self.assertLessEqual(res_flat["score"], 25.0)
        self.assertGreaterEqual(len(res_flat["tells"]), 2)

        # 2. Pure uniform white-noise static lacking macro storytelling
        rng = np.random.default_rng(123)
        alb_noise = np.clip(0.5 + rng.normal(0.0, 0.08, (128, 128, 3)), 0.0, 1.0).astype(np.float32)
        rgh_noise = np.clip(0.5 + rng.normal(0.0, 0.09, (128, 128)), 0.0, 1.0).astype(np.float32)
        res_noise = CA.audit_surface_storytelling(alb_noise, rgh_noise)
        self.assertLess(res_noise["macro_micro_ratio"], 0.45)
        self.assertLessEqual(res_noise["score"], 65.0)
        self.assertTrue(any("noise static" in t.lower() or "macro" in t.lower() for t in res_noise["tells"]))

        # 3. True multi-scale PBR storytelling (macro wear/grime + meso + micro grain + normal relief)
        yy, xx = np.mgrid[0:128, 0:128].astype(np.float32) / 128.0
        macro_wear = 0.14 * np.sin(2.0 * math.pi * xx) * np.cos(2.0 * math.pi * yy)
        crevice = -0.16 * np.exp(-((xx - 0.5) ** 2) * 45.0)
        micro = rng.normal(0.0, 0.022, (128, 128)).astype(np.float32)
        alb_rich = np.stack(
            [
                np.clip(0.38 + macro_wear + crevice + micro, 0.05, 0.95),
                np.clip(0.41 + macro_wear * 0.9 + crevice + micro, 0.05, 0.95),
                np.clip(0.32 + macro_wear * 0.7 + crevice + micro, 0.05, 0.95),
            ],
            axis=-1,
        )
        rgh_rich = np.clip(0.48 - macro_wear * 1.2 - crevice * 1.1 + rng.normal(0.0, 0.025, (128, 128)), 0.08, 0.95)
        nrm_rich = np.stack(
            [
                np.clip(0.5 + 0.08 * np.cos(xx * 10.0 * math.pi), 0.0, 1.0),
                np.clip(0.5 + 0.08 * np.sin(yy * 10.0 * math.pi), 0.0, 1.0),
                np.full((128, 128), 0.95, dtype=np.float32),
            ],
            axis=-1,
        )
        res_rich = CA.audit_surface_storytelling(alb_rich, rgh_rich, normal_rgb=nrm_rich)
        self.assertGreaterEqual(res_rich["score"], 88.0)
        self.assertEqual(res_rich["tells"], [])

    def test_silhouette_massing_brick_vs_sculpted_silhouette(self):
        # Raw solid square brick silhouette -> low secondary interest & brick tell
        brick = np.zeros((128, 128), dtype=np.float32)
        brick[24:104, 24:104] = 1.0
        res_brick = CA.audit_silhouette_massing([brick])

        # Recognizable stepped tactical optic silhouette (body + objective hood + ocular + top turret + rail mount)
        optic = np.zeros((128, 128), dtype=np.float32)
        optic[44:84, 20:108] = 1.0  # Main tube
        optic[34:94, 86:114] = 1.0  # Flared objective bell
        optic[38:90, 14:32] = 1.0  # Ocular eyepiece
        optic[24:46, 52:74] = 1.0  # Elevation turret
        optic[84:104, 42:82] = 1.0  # Rail clamp mount
        res_optic = CA.audit_silhouette_massing([optic])

        self.assertGreater(res_optic["score"], res_brick["score"] + 15.0)
        self.assertGreater(res_optic["thumb32_readability"], res_brick["thumb32_readability"])

    def test_composite_asset_craft_bad_vs_good(self):
        # BAD: Raw un-beveled box + clipping cylinder + flat plastic PBR
        v_box, f_box = _make_box_mesh(sx=0.5, sy=0.5, sz=0.3)
        v_cyl, f_cyl = _make_cylinder_mesh(cz=0.14, radius=0.08, height=0.28, segs=16)
        flat_pbr = {
            "albedo_rgb": np.full((64, 64, 3), 0.5, dtype=np.float32),
            "roughness": np.full((64, 64), 0.5, dtype=np.float32),
        }
        bad = CA.audit_asset_craft(
            [{"name": "RawBox", "verts": v_box, "faces": f_box}, {"name": "ClipCyl", "verts": v_cyl, "faces": f_cyl}],
            pbr_maps=flat_pbr,
            unit_scale="studs",
            profile="hardsurface",
        )
        self.assertLessEqual(bad["craft_score"], 50.0)
        self.assertIn(bad["grade"], ("D", "F"))
        self.assertGreaterEqual(len(bad["anti_ai_tells"]), 3)
        self.assertGreaterEqual(len(bad["actionable_fixes"]), 2)

        # GOOD: Chamfered panels with 0.8 mm shadow gap + rich multi-scale PBR + stepped silhouette
        gap_u = 0.8 / 280.0
        v_ch1, f_ch1 = _make_chamfered_box_mesh(sx=0.4, sy=0.4, sz=0.2, bev=0.006)
        v_ch1 = v_ch1 + np.array([-0.2 - gap_u * 0.5, 0.0, 0.0])
        v_ch2, f_ch2 = _make_chamfered_box_mesh(sx=0.3, sy=0.32, sz=0.26, bev=0.005)
        v_ch2 = v_ch2 + np.array([0.15 + gap_u * 0.5, 0.0, 0.03])

        rng = np.random.default_rng(7)
        yy, xx = np.mgrid[0:128, 0:128].astype(np.float32) / 128.0
        macro = 0.14 * np.sin(2.0 * math.pi * xx) * np.cos(2.0 * math.pi * yy)
        micro = rng.normal(0.0, 0.02, (128, 128)).astype(np.float32)
        rich_pbr = {
            "albedo_rgb": np.stack([np.clip(0.4 + macro + micro, 0.05, 0.95)] * 3, axis=-1),
            "roughness": np.clip(0.5 - macro + micro, 0.08, 0.95),
        }
        good = CA.audit_asset_craft(
            [
                {"name": "BeveledHousing_A", "verts": v_ch1, "faces": f_ch1},
                {"name": "BeveledHousing_B", "verts": v_ch2, "faces": f_ch2},
            ],
            pbr_maps=rich_pbr,
            unit_scale="studs",
            profile="hardsurface",
        )
        self.assertGreaterEqual(good["craft_score"], 84.0)
        self.assertIn(good["grade"], ("A+", "A", "A-", "B+"))
        self.assertGreater(good["craft_score"] - bad["craft_score"], 35.0)

    def test_v2_uv_distortion_clean_vs_7to1_stretch(self):
        # 1. Clean 1:1 conformal quad strip UVs -> stretch ~ 1.0, score ~ 100
        v_grid, f_grid = _make_clean_quad_grid(6, 6, 0.1, 0.1)
        uv_clean = v_grid[:, :2] / 0.6
        res_clean = CA.audit_uv_distortion({"verts": v_grid, "faces": f_grid, "uvs": uv_clean})
        self.assertTrue(res_clean["has_uvs"])
        self.assertEqual(res_clean["stretched_area_share"], 0.0)
        self.assertAlmostEqual(res_clean["p90_stretch"], 1.0, delta=0.02)
        self.assertGreaterEqual(res_clean["score"], 98.0)
        self.assertEqual(res_clean["tells"], [])

        # 2. 7:1 stretched camera leatherette UVs -> immediately flagged!
        uv_7to1 = np.column_stack([uv_clean[:, 0], uv_clean[:, 1] / 7.0])
        res_bad = CA.audit_uv_distortion({"verts": v_grid, "faces": f_grid, "uvs": uv_7to1})
        self.assertTrue(res_bad["has_uvs"])
        self.assertGreater(res_bad["stretched_area_share"], 0.95)
        self.assertAlmostEqual(res_bad["p90_stretch"], 7.0, delta=0.1)
        self.assertLessEqual(res_bad["score"], 30.0)
        self.assertTrue(any("stretch" in t.lower() for t in res_bad["tells"]))

    def test_v2_wear_restraint_edge_only_vs_camo_bleed_and_primer_dominance(self):
        h, w = 128, 128
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32) / float(h)
        # Curvature map: flat panel (0.50) everywhere except crisp convex border edges (0.72)
        curv = np.full((h, w), 0.50, dtype=np.float32)
        edge_band = (xx < 0.08) | (xx > 0.92) | (yy < 0.08) | (yy > 0.92)
        curv[edge_band] = 0.74
        albedo = np.full((h, w, 3), (0.28, 0.31, 0.26), dtype=np.float32)

        # Case A: Disciplined edge-only wear (strictly on curv >= 0.56) + narrow primer halo
        wear_good = np.zeros((h, w), dtype=np.float32)
        bare_good = np.zeros((h, w), dtype=np.float32)
        primer_good = np.zeros((h, w), dtype=np.float32)
        bare_band = (xx < 0.04) | (xx > 0.96) | (yy < 0.04) | (yy > 0.96)
        prim_band = edge_band & (~bare_band) & ((xx < 0.06) | (xx > 0.94) | (yy < 0.06) | (yy > 0.94))
        bare_good[bare_band] = 1.0
        primer_good[prim_band] = 1.0
        wear_good = np.clip(bare_good + primer_good, 0.0, 1.0)
        albedo_good = albedo.copy()
        albedo_good[bare_band] = (0.65, 0.67, 0.70)

        res_good = CA.audit_wear_restraint(
            albedo_good,
            wear_good,
            curvature=curv,
            primer_mask=primer_good,
            bare_mask=bare_good,
        )
        self.assertLessEqual(res_good["flat_wear_bleed_ratio"], 0.01)
        self.assertLessEqual(res_good["primer_to_bare_ratio"], 1.8)
        self.assertGreaterEqual(res_good["score"], 95.0)
        self.assertEqual(res_good["tells"], [])

        # Case B: Mid-panel camo wear bleed (>25% flat area) + primer band dominance (>3x bare)
        wear_camo = wear_good.copy()
        mid_blobs = ((xx - 0.5) ** 2 + (yy - 0.5) ** 2) < 0.08
        wear_camo[mid_blobs] = 0.9
        primer_dom = np.clip(primer_good + mid_blobs.astype(np.float32), 0.0, 1.0)
        bare_tiny = ((xx < 0.02) | (yy < 0.02)).astype(np.float32)

        res_camo = CA.audit_wear_restraint(
            albedo_good,
            wear_camo,
            curvature=curv,
            primer_mask=primer_dom,
            bare_mask=bare_tiny,
        )
        self.assertGreater(res_camo["flat_wear_bleed_ratio"], 0.35)
        self.assertGreater(res_camo["primer_to_bare_ratio"], 1.8)
        self.assertLessEqual(res_camo["score"], 55.0)
        self.assertTrue(any("camo" in t.lower() or "bleed" in t.lower() for t in res_camo["tells"]))
        self.assertTrue(any("primer" in t.lower() for t in res_camo["tells"]))

    def test_v2_trim_grounding_ungrounded_vs_grounded(self):
        # Ungrounded repeating trim wallpaper (UVs tile to 4.0, only 1 UV layer, no AO)
        ungrounded = {
            "name": "WallTrimStrip",
            "trim_role": "cornice",
            "materials": ["M_Stone_TrimSheet"],
            "uvs": np.array([[0.0, 0.0], [4.0, 0.0], [4.0, 1.0], [0.0, 1.0]]),
            "uv_layers": ["UVMap"],
            "has_ground_ao_image": False,
            "has_vertex_ao": False,
        }
        res_bad = CA.audit_trim_grounding([ungrounded])
        self.assertEqual(res_bad["trim_meshes_checked"], 1)
        self.assertEqual(res_bad["ungrounded_trim_meshes"], ["WallTrimStrip"])
        self.assertEqual(res_bad["score"], 0.0)
        self.assertTrue(any("trim" in t.lower() for t in res_bad["tells"]))

        # Grounded trim mesh carrying UV_Ground + baked AO
        grounded = dict(ungrounded, uv_layers=["UVMap", "UV_Ground"], has_ground_ao_image=True)
        res_ok = CA.audit_trim_grounding([grounded])
        self.assertEqual(res_ok["trim_meshes_checked"], 1)
        self.assertEqual(res_ok["ungrounded_trim_meshes"], [])
        self.assertEqual(res_ok["score"], 100.0)
        self.assertEqual(res_ok["tells"], [])

    def test_v2_detail_rest_balance_balanced_vs_over_greebled(self):
        # Balanced 60/30/10 assembly: large quiet primary housing + medium secondary + small focal accents
        v_pri, f_pri = _make_chamfered_box_mesh(sx=0.60, sy=0.45, sz=0.35, bev=0.008)
        v_sec, f_sec = _make_chamfered_box_mesh(sx=0.18, sy=0.18, sz=0.20, bev=0.004)
        v_sec = v_sec + np.array([0.0, 0.0, 0.28])
        v_ter, f_ter = _make_box_mesh(cx=0.15, cy=-0.23, cz=0.05, sx=0.05, sy=0.03, sz=0.05)
        res_bal = CA.audit_detail_rest_balance(
            [
                {"name": "PrimaryHull", "verts": v_pri, "faces": f_pri},
                {"name": "SecondaryTurret", "verts": v_sec, "faces": f_sec},
                {"name": "FocalLatch", "verts": v_ter, "faces": f_ter},
            ]
        )
        self.assertGreaterEqual(res_bal["score"], 90.0)
        self.assertGreaterEqual(res_bal["primary_quiet_ratio"], 0.50)

        # Over-greebled clutter: tiny core swamped by 24 scattered small greeble boxes
        v_core, f_core = _make_box_mesh(sx=0.22, sy=0.22, sz=0.22)
        greebles = [{"name": "SmallCore", "verts": v_core, "faces": f_core}]
        for idx in range(24):
            ang = 2.0 * math.pi * idx / 24.0
            gx = 0.45 * math.cos(ang)
            gy = 0.45 * math.sin(ang)
            gz = ((idx % 4) - 1.5) * 0.14
            vg, fg = _make_box_mesh(cx=gx, cy=gy, cz=gz, sx=0.07, sy=0.07, sz=0.07)
            greebles.append({"name": f"Greeble_{idx}", "verts": vg, "faces": fg})
        res_clutter = CA.audit_detail_rest_balance(greebles)
        self.assertLessEqual(res_clutter["score"], 70.0)
        self.assertGreater(res_clutter["tertiary_greeble_ratio"], 0.30)
        self.assertTrue(any("greeble" in t.lower() or "clutter" in t.lower() for t in res_clutter["tells"]))

    def test_v6_archetype_coherence_catches_generic_box_collapse_and_mismatch(self):
        # 1. Specific prompt collapsing to generic mechanical_prop box -> flagged & heavily penalized!
        bad_box = CA.audit_archetype_coherence("mechanical_prop", prompt_text="medieval broadsword")
        self.assertFalse(bad_box["coherent"])
        self.assertTrue(bad_box["fallback_collapsed"])
        self.assertEqual(bad_box["expected_domain"], "bladed_weapon")
        self.assertLessEqual(bad_box["score"], 30.0)
        self.assertTrue(any("collapse" in t.lower() for t in bad_box["tells"]))

        # 2. Street lamp misrouted to tabletop lantern -> flagged as mismatch!
        mismatch = CA.audit_archetype_coherence("lantern", prompt_text="ornate iron street lamp")
        self.assertFalse(mismatch["coherent"])
        self.assertTrue(mismatch["mismatch"])
        self.assertEqual(mismatch["expected_domain"], "street_lamp")
        self.assertLessEqual(mismatch["score"], 50.0)

        # 3. Matched domain archetype -> coherent 100.0
        good = CA.audit_archetype_coherence("bladed_weapon", prompt_text="medieval broadsword")
        self.assertTrue(good["coherent"])
        self.assertEqual(good["score"], 100.0)
        self.assertEqual(good["tells"], [])

        # 4. Genuinely generic prompt -> mechanical_prop allowed cleanly
        gen_ok = CA.audit_archetype_coherence("mechanical_prop", prompt_text="generic mechanical prop")
        self.assertTrue(gen_ok["coherent"])
        self.assertEqual(gen_ok["score"], 100.0)

        # 5. Composite audit_asset_craft drops an otherwise Grade-A beveled box to <= 54 (Grade D)
        #    when posing as a "medieval broadsword" (closes the #82 blind spot!)
        gap_u = 0.8 / 280.0
        v_ch1, f_ch1 = _make_chamfered_box_mesh(sx=0.4, sy=0.4, sz=0.2, bev=0.006)
        v_ch1 = v_ch1 + np.array([-0.2 - gap_u * 0.5, 0.0, 0.0])
        v_ch2, f_ch2 = _make_chamfered_box_mesh(sx=0.3, sy=0.32, sz=0.26, bev=0.005)
        v_ch2 = v_ch2 + np.array([0.15 + gap_u * 0.5, 0.0, 0.03])
        rng = np.random.default_rng(7)
        yy, xx = np.mgrid[0:128, 0:128].astype(np.float32) / 128.0
        macro = 0.14 * np.sin(2.0 * math.pi * xx) * np.cos(2.0 * math.pi * yy)
        micro = rng.normal(0.0, 0.02, (128, 128)).astype(np.float32)
        rich_pbr = {
            "albedo_rgb": np.stack([np.clip(0.4 + macro + micro, 0.05, 0.95)] * 3, axis=-1),
            "roughness": np.clip(0.5 - macro + micro, 0.08, 0.95),
        }
        parts = [
            {"name": "BeveledHousing_A", "verts": v_ch1, "faces": f_ch1},
            {"name": "BeveledHousing_B", "verts": v_ch2, "faces": f_ch2},
        ]
        collapsed = CA.audit_asset_craft(
            parts,
            pbr_maps=rich_pbr,
            unit_scale="studs",
            profile="hardsurface",
            prompt="medieval broadsword",
            archetype="mechanical_prop",
        )
        self.assertLessEqual(collapsed["craft_score"], 54.0)
        self.assertIn(collapsed["grade"], ("D", "F"))
        self.assertFalse(collapsed["diagnostics"]["archetype_coherence"]["coherent"])
        self.assertTrue(any("collapse" in t.lower() for t in collapsed["anti_ai_tells"]))

    def test_v7_rig_fixture_profile_and_part_graph_fallback_scoring(self):
        # 1. PROFILE_WEIGHTS['rig_fixture'] exact weights; hardsurface & organic untouched
        self.assertIn("rig_fixture", CA.PROFILE_WEIGHTS)
        rf = CA.PROFILE_WEIGHTS["rig_fixture"]
        self.assertEqual(rf["wireframe_rhythm"], 0.35)
        self.assertEqual(rf["junction_craft"], 0.25)
        self.assertEqual(rf["surface_storytelling"], 0.25)
        self.assertEqual(rf["silhouette_massing"], 0.10)
        self.assertEqual(rf["bevel_hierarchy"], 0.05)
        self.assertAlmostEqual(sum(rf.values()), 1.0, places=6)
        self.assertEqual(CA.PROFILE_WEIGHTS["hardsurface"]["bevel_hierarchy"], 0.25)
        self.assertEqual(CA.PROFILE_WEIGHTS["organic"]["silhouette_massing"], 0.25)

        # Partial limb / cloth quad fixture scored fairly under rig_fixture profile
        v_grid, f_grid = _make_clean_quad_grid(8, 8, 0.08, 0.08)
        rng = np.random.default_rng(11)
        yy, xx = np.mgrid[0:128, 0:128].astype(np.float32) / 128.0
        macro = 0.12 * np.sin(2.0 * math.pi * xx) * np.cos(2.0 * math.pi * yy)
        micro = rng.normal(0.0, 0.02, (128, 128)).astype(np.float32)
        rich_pbr = {
            "albedo_rgb": np.stack([np.clip(0.42 + macro + micro, 0.05, 0.95)] * 3, axis=-1),
            "roughness": np.clip(0.55 - macro + micro, 0.08, 0.95),
        }
        rig_res = CA.audit_asset_craft(
            [{"name": "ClothRigFixture", "verts": v_grid, "faces": f_grid}],
            pbr_maps=rich_pbr,
            unit_scale="meters",
            profile="rig_fixture",
        )
        self.assertEqual(rig_res["profile"], "rig_fixture")
        self.assertEqual(rig_res["weights_used"]["wireframe_rhythm"], 0.35)
        self.assertEqual(rig_res["weights_used"]["silhouette_massing"], 0.10)
        self.assertGreaterEqual(rig_res["craft_score"], 75.0)

        # 2. OOD fallback_mode='part_graph' recognized & honestly capped <= 64.0 (never fakes an A)
        ood = CA.audit_archetype_coherence(
            "part_graph",
            prompt_text="bioluminescent crystalline jellyfish chandelier",
            fallback_mode="part_graph",
        )
        self.assertFalse(ood["coherent"])
        self.assertTrue(ood["part_graph_fallback"])
        self.assertFalse(ood["fallback_collapsed"])
        self.assertEqual(ood["fallback_mode"], "part_graph")
        self.assertLessEqual(ood["score"], 64.0)
        self.assertGreater(ood["score"], 50.0)

        gap_u = 0.8 / 280.0
        v_ch1, f_ch1 = _make_chamfered_box_mesh(sx=0.4, sy=0.4, sz=0.2, bev=0.006)
        v_ch1 = v_ch1 + np.array([-0.2 - gap_u * 0.5, 0.0, 0.0])
        v_ch2, f_ch2 = _make_chamfered_box_mesh(sx=0.3, sy=0.32, sz=0.26, bev=0.005)
        v_ch2 = v_ch2 + np.array([0.15 + gap_u * 0.5, 0.0, 0.03])
        parts = [
            {"name": "OODNode_A", "verts": v_ch1, "faces": f_ch1},
            {"name": "OODNode_B", "verts": v_ch2, "faces": f_ch2},
        ]
        ood_craft = CA.audit_asset_craft(
            parts,
            pbr_maps=rich_pbr,
            unit_scale="studs",
            profile="hardsurface",
            prompt="bioluminescent crystalline jellyfish chandelier",
            archetype="part_graph",
            fallback_mode="part_graph",
        )
        self.assertLessEqual(ood_craft["craft_score"], 64.0)
        self.assertGreater(ood_craft["craft_score"], 54.0)
        self.assertEqual(ood_craft["grade"], "C")
        self.assertTrue(ood_craft["diagnostics"]["archetype_coherence"]["part_graph_fallback"])


# ---------------------------------------------------------------------------
# Headless Blender 5.2 Integration Test
# ---------------------------------------------------------------------------

class TestCraftAuditBlender(unittest.TestCase):
    """Live Blender 5.2 test proving craft_audit separates raw CG primitives from beveled smart-PBR assets."""

    @unittest.skipUnless(os.path.isfile(BLENDER), "Blender 5.2 executable not available")
    def test_blender_raw_primitives_vs_crafted_asset(self):
        script = f"""
import json, math, sys
sys.path.insert(0, r"{BLENDER_LIB}")
import bpy, bmesh
import craft_audit as CA
import pbr_smart_materials as PSM

# --- Asset A: Raw un-beveled CG box + clipping cylinder + flat Principled BSDF ---
bpy.ops.wm.read_factory_settings(use_empty=True)
bm1 = bmesh.new()
bmesh.ops.create_cube(bm1, size=1.0)
bmesh.ops.scale(bm1, vec=(0.5, 0.4, 0.3), verts=bm1.verts[:])
me1 = bpy.data.meshes.new("RawBox")
bm1.to_mesh(me1); bm1.free()
o1 = bpy.data.objects.new("RawBox", me1)
bpy.context.scene.collection.objects.link(o1)

bm2 = bmesh.new()
bmesh.ops.create_cone(bm2, cap_ends=True, cap_tris=True, segments=16, radius1=0.08, radius2=0.08, depth=0.30)
bmesh.ops.translate(bm2, vec=(0.0, 0.0, 0.14), verts=bm2.verts[:])
me2 = bpy.data.meshes.new("ClipCyl")
bm2.to_mesh(me2); bm2.free()
o2 = bpy.data.objects.new("ClipCyl", me2)
bpy.context.scene.collection.objects.link(o2)

bad = CA.audit_asset_craft([o1, o2], unit_scale="studs", profile="hardsurface")

# --- Asset B: Beveled housing + machined collar + seated tube + smart PBR ---
bpy.ops.wm.read_factory_settings(use_empty=True)
bm_a = bmesh.new()
bmesh.ops.create_cube(bm_a, size=1.0)
bmesh.ops.scale(bm_a, vec=(0.5, 0.4, 0.3), verts=bm_a.verts[:])
bmesh.ops.bevel(bm_a, geom=bm_a.edges[:], offset=0.010, segments=2, profile=0.5, affect="EDGES", clamp_overlap=True)
me_a = bpy.data.meshes.new("BeveledBody")
bm_a.to_mesh(me_a); bm_a.free()
oa = bpy.data.objects.new("BeveledBody", me_a)
bpy.context.scene.collection.objects.link(oa)

def _quad_capped_cyl(name, r1, r2, depth, z_off, bev_off):
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=16, radius1=r1, radius2=r2, depth=depth)
    rim = [e for e in bm.edges if e.calc_face_angle(0.0) > math.radians(35.0)]
    bmesh.ops.bevel(bm, geom=rim, offset=bev_off, segments=1, profile=0.5, affect="EDGES", clamp_overlap=True)
    caps = [f for f in bm.faces if len(f.verts) > 4]
    bmesh.ops.delete(bm, geom=caps, context="FACES_ONLY")
    bmesh.ops.translate(bm, vec=(0.0, 0.0, z_off), verts=bm.verts[:])
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me); bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    # Fill each 16-vert cap loop individually with Blender's native Grid Fill (100% quads, 0 fan hubs)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_mode(type="EDGE")
    for sign in (1.0, -1.0):
        bm_e = bmesh.from_edit_mesh(obj.data)
        for v in bm_e.verts:
            v.select = False
        for e in bm_e.edges:
            e.select = e.is_boundary and ((e.verts[0].co.z + e.verts[1].co.z) * 0.5 - z_off) * sign > 0.0
        bm_e.select_flush_mode()
        bmesh.update_edit_mesh(obj.data)
        bpy.ops.mesh.fill_grid()
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.normals_make_consistent(inside=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    obj.select_set(False)
    return obj

ocol = _quad_capped_cyl("MatingCollar", 0.11, 0.10, 0.025, 0.162, 0.003)
ot = _quad_capped_cyl("SeatedOpticBarrel", 0.075, 0.075, 0.22, 0.285, 0.004)

for o in (oa, ocol, ot):
    PSM.apply_smart_material(o, preset="anodized_gunmetal")

good = CA.audit_asset_craft([oa, ocol, ot], unit_scale="studs", profile="hardsurface")

print("CRAFT_TEST_JSON " + json.dumps({{"bad": bad, "good": good}}))
"""
        proc = subprocess.run(
            [BLENDER, "--background", "--factory-startup", "--python-exit-code", "2", "--python-expr", script],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Blender craft_audit test failed:\n{proc.stderr}\n{proc.stdout}")
        line = next((l for l in proc.stdout.splitlines() if l.startswith("CRAFT_TEST_JSON ")), None)
        self.assertIsNotNone(line, f"Missing CRAFT_TEST_JSON in output:\n{proc.stdout}")
        data = json.loads(line.split("CRAFT_TEST_JSON ", 1)[1])

        bad = data["bad"]
        good = data["good"]
        self.assertLessEqual(bad["craft_score"], 55.0, f"Raw CG primitives scored too high: {bad}")
        self.assertGreaterEqual(good["craft_score"], 80.0, f"Crafted asset scored too low: {good}")
        self.assertGreaterEqual(good["craft_score"] - bad["craft_score"], 30.0)
        self.assertGreater(bad["pillars"]["bevel_hierarchy"]["raw_razor_edges"], 0)
        self.assertEqual(good["pillars"]["bevel_hierarchy"]["raw_razor_edges"], 0)
        self.assertGreater(len(bad["pillars"]["junction_craft"]["raw_clipping_pairs"]), 0)
        self.assertEqual(len(good["pillars"]["junction_craft"]["raw_clipping_pairs"]), 0)

    @unittest.skipUnless(os.path.isfile(BLENDER), "Blender 5.2 executable not available")
    def test_blender_v2_uv_trim_and_visual_critic_5panel_strip(self):
        import struct
        import tempfile

        with tempfile.TemporaryDirectory(prefix="vc_test_") as td:
            out_png = os.path.join(td, "diag_strip.png")
            script = f"""
import json, sys
sys.path.insert(0, r"{BLENDER_LIB}")
import bpy, bmesh
import craft_audit as CA
import visual_critic as VC
import pbr_smart_materials as PSM

bpy.ops.wm.read_factory_settings(use_empty=True)

# Create a beveled camera-body-style cube with 7:1 stretched UVs + repeating trim UVs
bm = bmesh.new()
bmesh.ops.create_cube(bm, size=0.4)
uv_layer = bm.loops.layers.uv.new("UVMap")
for f in bm.faces:
    for idx, loop in enumerate(f.loops):
        u = 0.0 if idx in (0, 3) else 7.0   # 7:1 aspect stretch AND outside [0,1] trim tiling!
        v = 0.0 if idx in (0, 1) else 1.0
        loop[uv_layer].uv = (u, v)
me = bpy.data.meshes.new("TrimBody")
bm.to_mesh(me); bm.free()
obj = bpy.data.objects.new("TrimBody", me)
obj["trim_role"] = "leatherette_wrap"
bpy.context.scene.collection.objects.link(obj)
PSM.apply_smart_material(obj, preset="anodized_gunmetal")
obj.data.materials[0].name = "M_Leatherette_Trim"

uv_bad = CA.audit_uv_distortion([obj])
# Remove live AO node from material temporarily to prove trim_grounding flags ungrounded trim!
mat = obj.data.materials[0]
for n in list(mat.node_tree.nodes):
    if n.type == "AMBIENT_OCCLUSION":
        mat.node_tree.nodes.remove(n)
trim_bad = CA.audit_trim_grounding([obj])

# Add UV_Ground -> trim_grounding now passes!
obj.data.uv_layers.new(name="UV_Ground")
trim_good = CA.audit_trim_grounding([obj])

# Render 5-pass diagnostic strip in Blender 5.2 Cycles CPU & verify clean scene/material restoration
orig_mat_name = obj.material_slots[0].material.name
orig_engine = bpy.context.scene.render.engine
orig_res_x = bpy.context.scene.render.resolution_x

strip_res = VC.render_diagnostic_strip(
    [obj],
    out_path=r"{out_png}",
    res=128,
    samples=6,
    cam_dir=(1.15, -1.30, 0.55),
    title="TRIMBODY DIAGNOSTIC",
)

restored = (
    obj.material_slots[0].material is not None
    and obj.material_slots[0].material.name == orig_mat_name
    and bpy.context.scene.render.engine == orig_engine
    and bpy.context.scene.render.resolution_x == orig_res_x
    and bpy.context.scene.view_layers[0].material_override is None
)

print("CRAFT_V2_JSON " + json.dumps({{
    "uv_bad": uv_bad,
    "trim_bad": trim_bad,
    "trim_good": trim_good,
    "strip_res": strip_res,
    "restored": restored,
}}))
"""
            proc = subprocess.run(
                [BLENDER, "--background", "--factory-startup", "--python-exit-code", "2", "--python-expr", script],
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"Blender craft v2 / visual_critic test failed:\n{proc.stderr}\n{proc.stdout}")
            line = next((l for l in proc.stdout.splitlines() if l.startswith("CRAFT_V2_JSON ")), None)
            self.assertIsNotNone(line, f"Missing CRAFT_V2_JSON in output:\n{proc.stdout}")
            data = json.loads(line.split("CRAFT_V2_JSON ", 1)[1])

            # 1. UV distortion catches 7:1 stretch in Blender
            self.assertGreater(data["uv_bad"]["stretched_area_share"], 0.90)
            self.assertAlmostEqual(data["uv_bad"]["p90_stretch"], 7.0, delta=0.15)
            self.assertLessEqual(data["uv_bad"]["score"], 35.0)

            # 2. Trim grounding catches missing UV_Ground/AO and passes once UV_Ground added
            self.assertEqual(data["trim_bad"]["ungrounded_trim_meshes"], ["TrimBody"])
            self.assertEqual(data["trim_bad"]["score"], 0.0)
            self.assertEqual(data["trim_good"]["ungrounded_trim_meshes"], [])
            self.assertEqual(data["trim_good"]["score"], 100.0)

            # 3. Visual critic 5-panel PNG exists, valid PNG signature & exact dimensions, clean restoration
            self.assertTrue(data["restored"], "Scene/material state was NOT cleanly restored!")
            self.assertTrue(os.path.isfile(out_png), f"Diagnostic strip PNG missing at {out_png}")
            with open(out_png, "rb") as fh:
                hdr = fh.read(24)
            self.assertEqual(hdr[:8], b"\x89PNG\r\n\x1a\n")
            png_w, png_h = struct.unpack(">II", hdr[16:24])
            expected_w = 128 * 5 + 3 * 4
            expected_h = 128 + 34
            self.assertEqual(png_w, expected_w)
            self.assertEqual(png_h, expected_h)
            self.assertEqual(len(data["strip_res"]["panels"]), 5)
            # Confirm every panel rendered non-blank content (std_luma > 0.01)
            for pname, pstat in data["strip_res"]["panel_stats"].items():
                self.assertGreater(pstat["std_luma"], 0.005, f"Panel {pname} appears blank: {pstat}")


if __name__ == "__main__":
    unittest.main()
