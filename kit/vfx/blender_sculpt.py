#!/usr/bin/env python3
"""blender_sculpt.py — Blender 5.2 Headless Procedural Sculpt & Bevel Pipeline for Parallax VFX v5.0.

Uses Blender 5.2 (`C:\\Program Files\\Blender Foundation\\Blender 5.2\\blender.exe --background --python`)
when available (with a 100% deterministic pure-Python fallback via `--no-blender` or when Blender
is absent) to sculpt, bevel, UV-unwrap, validate (`0` degenerate tris), and export 8 museum-grade
hero VFX shells into `build/vfxshells/` and atomically register them in `assets/effects/_shells.json`:

  1. chain_link_forged       — heavy beveled 3D forged iron oval link with central stud bar
  2. leviathan_head_v2       — sculpted celestial dragon head (-Z forward) with fierce jaws, brow, twin branched antlers & cheek fins
  3. cathedral_rose_3d       — true 3D extruded Gothic stone rose window with radial mullions, trefoil arches & recessed glass pane
  4. dimensional_rift_jaws_a — jagged towering vertical torn-space obsidian rift jaws
  5. dimensional_rift_jaws_b — wide diagonal slashing spatial-fracture rift with stepped shear plates
  6. dimensional_rift_jaws_c — crescent-curved swirling obsidian vortex rift jaws
  7. sakuga_smear_arc_heavy  — thick concave sculpted 3D sword-smear crescent (clean U-along-arc, V-across-width UVs)
  8. sakuga_petal_shard      — curved, twisted, bisected obsidian-lacquer petal shard

Usage:
    python kit/vfx/blender_sculpt.py [--out build/vfxshells] [--registry assets/effects/_shells.json]
                                     [--no-blender] [names ...]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import shell_library as SL  # noqa: E402

TAU = math.pi * 2.0
DEFAULT_OUT = os.path.join("build", "vfxshells")
DEFAULT_REGISTRY = os.path.join("assets", "effects", "_shells.json")


def _clamp01(x: float) -> float:
    return 0.0 if x <= 0.0 else (1.0 if x >= 1.0 else float(x))


# =========================================================================== 8 HERO SHELL BUILDERS


def _build_chain_link_forged() -> SL.ShellGeo:
    """1) Heavy beveled 3D forged iron oval link aligned along Z with central stud bar & chamfered highlight bevels."""
    g = SL.ShellGeo()
    straight_half = 0.34
    r_arc = 0.28
    bar_r = 0.105

    def stadium_frame(u: float):
        s_len = 2.0 * straight_half
        a_len = math.pi * r_arc
        perim = 2.0 * s_len + 2.0 * a_len
        d = (u % 1.0) * perim
        if d < s_len:
            f = d / s_len
            return (r_arc, 0.0, -straight_half + f * s_len), (1.0, 0.0, 0.0)
        d -= s_len
        if d < a_len:
            ang = (d / a_len) * math.pi
            return (math.cos(ang) * r_arc, 0.0, straight_half + math.sin(ang) * r_arc), (math.cos(ang), 0.0, math.sin(ang))
        d -= a_len
        if d < s_len:
            f = d / s_len
            return (-r_arc, 0.0, straight_half - f * s_len), (-1.0, 0.0, 0.0)
        d -= s_len
        ang = math.pi + (d / a_len) * math.pi
        return (math.cos(ang) * r_arc, 0.0, -straight_half + math.sin(ang) * r_arc), (math.cos(ang), 0.0, math.sin(ang))

    # Octagonal chamfered iron cross-section catching crisp studio specular bevel highlights!
    ch_angles = [i * (TAU / 8.0) + math.pi / 8.0 for i in range(8)]

    def link_pos(u: float, v: float):
        (cx, cy, cz), (nx, ny, nz) = stadium_frame(u)
        idx_f = (v % 1.0) * 8.0
        i0 = int(idx_f) % 8
        i1 = (i0 + 1) % 8
        tf = idx_f - int(idx_f)
        a0, a1 = ch_angles[i0], ch_angles[i1]
        c0, s0 = math.cos(a0), math.sin(a0)
        c1, s1 = math.cos(a1), math.sin(a1)
        ca = c0 * (1.0 - tf) + c1 * tf
        sa = s0 * (1.0 - tf) + s1 * tf
        # Subtle forged weld collar reinforcement near central waist z=0
        swell = 1.0 + 0.16 * math.exp(-((cz / 0.14) ** 2))
        r_loc = bar_r * swell
        return (cx + nx * ca * r_loc, cy + sa * r_loc * 1.08, cz + nz * ca * r_loc)

    g.add_grid(44, 8, link_pos)

    # Heavy forged central hourglass stud bar clamping the two straight rails at z = 0
    def stud_pos(u: float, v: float):
        ang = u * TAU + math.pi / 8.0
        xx = -r_arc + v * (2.0 * r_arc)
        rad = 0.088 * (1.22 - 0.28 * math.sin(v * math.pi) + 0.24 * math.exp(-(((v - 0.5) / 0.14) ** 2)))
        return (xx, math.sin(ang) * rad, math.cos(ang) * rad)

    g.add_grid(8, 10, stud_pos)
    return g


def _build_leviathan_head_v2() -> SL.ShellGeo:
    """2) Sculpted celestial dragon head facing -Z forward with fierce jaws, brow ridge, twin branched antlers & flared cheek fins."""
    g = SL.ShellGeo()

    # 1. Fierce armored upper cranium & elongated ridged snout (-Z forward: z +0.62 -> -1.48)
    def upper_pos(u: float, v: float):
        ang = (u - 0.5) * TAU
        ca, sa = math.cos(ang), math.sin(ang)
        zz = 0.62 - v * 2.10
        w_base = 0.46 * (max(0.02, math.sin((0.04 + 0.92 * v) * math.pi)) ** 0.52)
        w_base *= 1.0 - 0.64 * (v ** 3.6) + 0.15 * math.exp(-(((v - 0.85) / 0.09) ** 2))
        h_base = 0.36 * (max(0.02, math.sin((0.03 + 0.94 * v) * math.pi)) ** 0.56)
        h_base *= 1.0 - 0.54 * (v ** 3.0)
        # Sculpted furious brow ridge + recessed orbital socket + proud nasal horn crest!
        brow = 0.115 * math.exp(-(((v - 0.36) / 0.12) ** 2)) * max(0.0, math.sin(abs(ang) * 1.45)) * (1.0 if ca > -0.15 else 0.0)
        socket = -0.055 * math.exp(-(((v - 0.44) / 0.07) ** 2)) * math.exp(-(((abs(ang) - 1.15) / 0.32) ** 2))
        nasal_crest = 0.095 * (max(0.0, ca) ** 4.0) * (0.55 + 0.55 * math.exp(-(((v - 0.86) / 0.12) ** 2)))
        xx = sa * max(0.03, w_base + socket)
        yy = (ca * h_base + brow + nasal_crest) if ca >= 0.0 else (ca * h_base * 0.26)
        yy += 0.14 + 0.08 * math.sin(v * math.pi * 1.15) - 0.05 * (v ** 2.0)
        return (xx, yy, zz)

    g.add_grid(28, 18, upper_pos)

    # 2. Fierce hinged open lower jaw with chin spur keel (-Z forward, pitched ~24 deg open!)
    def lower_pos(u: float, v: float):
        ang = (u - 0.5) * TAU
        ca, sa = math.cos(ang), math.sin(ang)
        zz = 0.30 - v * 1.54
        w_j = 0.36 * (1.0 - 0.72 * (v ** 1.55)) * (0.35 + 0.65 * (max(0.04, math.sin((0.06 + 0.90 * v) * math.pi)) ** 0.4))
        h_j = 0.16 * (1.0 - 0.52 * (v ** 1.7))
        chin_spur = 0.08 * (max(0.0, -ca) ** 4.0) * math.exp(-(((v - 0.72) / 0.16) ** 2))
        xx = sa * max(0.025, w_j)
        yy_l = (ca * h_j * 0.24) if ca > 0.0 else (ca * h_j - chin_spur)
        yy = -0.07 - 0.48 * (v ** 1.14) + yy_l
        return (xx, yy, zz)

    g.add_grid(20, 14, lower_pos)

    def add_tube(pts_fn, rad_fn, cols=10, rows=12):
        def t_pos(u: float, v: float):
            ang = u * TAU
            p = pts_fn(v)
            p1 = pts_fn(min(1.0, v + 0.015))
            p0 = pts_fn(max(0.0, v - 0.015))
            tx, ty, tz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
            tl = max(math.sqrt(tx * tx + ty * ty + tz * tz), 1e-6)
            tx, ty, tz = tx / tl, ty / tl, tz / tl
            up = (0.0, 1.0, 0.0) if abs(ty) < 0.9 else (1.0, 0.0, 0.0)
            bx = ty * up[2] - tz * up[1]
            by = tz * up[0] - tx * up[2]
            bz = tx * up[1] - ty * up[0]
            bl = max(math.sqrt(bx * bx + by * by + bz * bz), 1e-6)
            bx, by, bz = bx / bl, by / bl, bz / bl
            nx, ny, nz = by * tz - bz * ty, bz * tx - bx * tz, bx * ty - by * tx
            r = max(0.012, rad_fn(v))
            ca, sa = math.cos(ang) * r, math.sin(ang) * r
            return (p[0] + bx * ca + nx * sa, p[1] + by * ca + ny * sa, p[2] + bz * ca + nz * sa)

        g.add_grid(cols, rows, t_pos)

    for side in (-1.0, 1.0):
        # Sweeping royal celestial stag antlers + 2 sharp branching tines per side!
        def main_antler(v: float, _s=side):
            return (
                _s * (0.22 + 0.68 * (v ** 1.12) + 0.14 * math.sin(v * math.pi * 1.5)),
                0.38 + 0.96 * (v ** 0.82) + 0.16 * math.sin(v * math.pi),
                0.18 + 1.52 * (v ** 1.06),
            )

        add_tube(main_antler, lambda v: 0.092 * ((1.0 - 0.85 * v) ** 0.88), cols=10, rows=12)

        pf1 = main_antler(0.38)
        add_tube(lambda v, _s=side, _p=pf1: (_p[0] + _s * 0.24 * v, _p[1] + 0.50 * (v ** 0.85), _p[2] + 0.18 * v), lambda v: 0.048 * (1.0 - 0.80 * v), cols=8, rows=6)
        pf2 = main_antler(0.68)
        add_tube(lambda v, _s=side, _p=pf2: (_p[0] + _s * 0.30 * v, _p[1] + 0.38 * (v ** 0.85), _p[2] + 0.34 * v), lambda v: 0.036 * (1.0 - 0.80 * v), cols=6, rows=5)

        # Dual flared armored cheek fins (upper & lower swept razor fan blades!)
        for fy_off, f_ang in ((0.06, 0.22), (-0.14, -0.12)):
            def cheek_fin(u: float, v: float, _s=side, _fy=fy_off, _fa=f_ang):
                x = _s * (0.36 + 0.46 * (v ** 0.92))
                y = _fy + (u - 0.5) * (0.32 * (1.0 - 0.68 * v) + 0.05) + _fa * v
                z = 0.06 + 0.98 * v + (u - 0.5) * 0.14
                return (x, y, z)

            g.add_grid(4, 6, cheek_fin)

        # 6 sculpted fangs (upper + lower jaw)
        for fz, fy, fdir, flen in ((-0.98, 0.04, -1.0, 0.25), (-0.70, 0.02, -1.0, 0.18), (-0.90, -0.37, 1.0, 0.20)):
            fx = side * 0.18
            rf = 0.038
            tip = (fx, fy + fdir * flen, fz)
            b_ring = [(fx + rf, fy, fz), (fx, fy, fz + rf), (fx - rf, fy, fz), (fx, fy, fz - rf)]
            for fi in range(4):
                fj = (fi + 1) % 4
                g.add_tri(b_ring[fi], b_ring[fj], tip, (0.2, 0.0), (0.8, 0.0), (0.5, 1.0))

    # Swept 3-blade imperial dorsal mane crest
    for m_ox, m_h, m_l in ((0.0, 0.72, 1.32), (-0.18, 0.50, 1.05), (0.18, 0.50, 1.05)):
        def mane(u: float, v: float, _ox=m_ox, _mh=m_h, _ml=m_l):
            env = max(0.02, math.sin((0.02 + 0.96 * v) * math.pi)) ** 0.62
            x = _ox * (1.0 + 0.65 * u) + 0.05 * math.sin(v * 5.0 + _ox * 5.0) * u
            y = 0.38 + u * _mh * env + 0.12 * (v ** 1.5) * u
            z = -0.10 + v * _ml + u * 0.32 * (v ** 0.85)
            return (x, y, z)

        g.add_grid(4, 10, mane)

    return g


def _build_cathedral_rose_3d() -> SL.ShellGeo:
    """3) True 3D extruded Gothic stone rose window with radial mullions, beveled trefoil arches, outer molding & recessed glass pane."""
    g = SL.ShellGeo()

    def uv_xy(x: float, y: float):
        return (_clamp01(0.5 + x / 3.06), _clamp01(0.5 + y / 3.06))

    def add_molded_ring(r_in: float, r_out: float, hz: float, segs: int):
        # Stepped Gothic stone cornice profile (8 bevel stops catching architectural rim light!)
        dr = r_out - r_in
        prof = (
            (r_in, -hz * 0.55),
            (r_in + dr * 0.18, -hz),
            (r_out - dr * 0.18, -hz),
            (r_out, -hz * 0.35),
            (r_out, hz * 0.35),
            (r_out - dr * 0.18, hz),
            (r_in + dr * 0.18, hz),
            (r_in, hz * 0.55),
        )
        n_p = len(prof)
        for i in range(segs):
            a0, a1 = (i / segs) * TAU, ((i + 1) / segs) * TAU
            c0, s0, c1, s1 = math.cos(a0), math.sin(a0), math.cos(a1), math.sin(a1)
            for p_i in range(n_p):
                p_j = (p_i + 1) % n_p
                rp0, zp0 = prof[p_i]
                rp1, zp1 = prof[p_j]
                q00 = (c0 * rp0, s0 * rp0, zp0)
                q10 = (c1 * rp0, s1 * rp0, zp0)
                q11 = (c1 * rp1, s1 * rp1, zp1)
                q01 = (c0 * rp1, s0 * rp1, zp1)
                g.add_tri(q00, q10, q11, uv_xy(q00[0], q00[1]), uv_xy(q10[0], q10[1]), uv_xy(q11[0], q11[1]))
                g.add_tri(q00, q11, q01, uv_xy(q00[0], q00[1]), uv_xy(q11[0], q11[1]), uv_xy(q01[0], q01[1]))

    def add_mullion(x0: float, y0: float, x1: float, y1: float, hw: float, hz: float):
        dx, dy = x1 - x0, y1 - y0
        ln = math.hypot(dx, dy)
        if ln < 1e-4:
            return
        tx, ty = -dy / ln, dx / ln
        offs = ((tx * hw, ty * hw, 0.0), (0.0, 0.0, hz), (-tx * hw, -ty * hw, 0.0), (0.0, 0.0, -hz))
        for k in range(4):
            kn = (k + 1) % 4
            ox0, oy0, oz0 = offs[k]
            ox1, oy1, oz1 = offs[kn]
            a, b = (x0 + ox0, y0 + oy0, oz0), (x1 + ox0, y1 + oy0, oz0)
            c, d = (x1 + ox1, y1 + oy1, oz1), (x0 + ox1, y0 + oy1, oz1)
            g.add_tri(a, b, c, uv_xy(a[0], a[1]), uv_xy(b[0], b[1]), uv_xy(c[0], c[1]))
            g.add_tri(a, c, d, uv_xy(a[0], a[1]), uv_xy(c[0], c[1]), uv_xy(d[0], d[1]))

    # Deep extruded Gothic stone outer cornice, middle tracery ring & inner oculus bezel
    add_molded_ring(1.33, 1.52, 0.145, 48)
    add_molded_ring(0.85, 0.94, 0.095, 48)
    add_molded_ring(0.32, 0.41, 0.110, 32)

    # 12 radial stone mullions + 12 pointed Gothic trefoil arch cusps in the outer gallery!
    n_spokes = 12
    for i in range(n_spokes):
        a0 = i * (TAU / n_spokes)
        a1 = (i + 1) * (TAU / n_spokes)
        am = 0.5 * (a0 + a1)
        ca, sa = math.cos(a0), math.sin(a0)
        add_mullion(ca * 0.36, sa * 0.36, ca * 1.40, sa * 1.40, 0.042, 0.105)
        # Beveled pointed Gothic trefoil arch (left shoulder -> trefoil cusp -> pointed apex -> right cusp -> right shoulder)
        p_l = (math.cos(a0) * 0.90, math.sin(a0) * 0.90)
        p_lc = (math.cos(a0 * 0.72 + a1 * 0.28) * 1.18, math.sin(a0 * 0.72 + a1 * 0.28) * 1.18)
        p_ap = (math.cos(am) * 1.36, math.sin(am) * 1.36)
        p_rc = (math.cos(a0 * 0.28 + a1 * 0.72) * 1.18, math.sin(a0 * 0.28 + a1 * 0.72) * 1.18)
        p_r = (math.cos(a1) * 0.90, math.sin(a1) * 0.90)
        add_mullion(p_l[0], p_l[1], p_lc[0], p_lc[1], 0.028, 0.078)
        add_mullion(p_lc[0], p_lc[1], p_ap[0], p_ap[1], 0.028, 0.078)
        add_mullion(p_ap[0], p_ap[1], p_rc[0], p_rc[1], 0.028, 0.078)
        add_mullion(p_rc[0], p_rc[1], p_r[0], p_r[1], 0.028, 0.078)

    # Recessed stained-glass pane disc (aligned 1:1 with cathedral_stained_rose UVs!)
    def pane_pos(u: float, v: float):
        ang = u * TAU
        rr = 0.025 + 1.34 * v
        return (math.cos(ang) * rr, math.sin(ang) * rr, 0.0)

    g.add_grid(48, 8, pane_pos, uv_fn=lambda u, v: uv_xy(*pane_pos(u, v)[:2]))
    return g


def _build_rift_jaws_variant(variant: str) -> SL.ShellGeo:
    """4/5/6) Three genuinely distinct asymmetric jagged torn-space obsidian rift silhouettes (a, b, c)."""
    g = SL.ShellGeo()

    def add_faceted_shard(center, dims, angles_xyz, asym_seed: int):
        cx, cy, cz = center
        hx, hy, hz = dims
        rx, ry, rz = angles_xyz
        # Jagged 5-point razor obsidian fang / shear plate extruded with beveled ridge spine!
        pts_2d = []
        base_a = (0.0, 1.15, 2.45, 3.65, 5.05)
        for i, ba in enumerate(base_a):
            a = ba + (SL._hash(i, asym_seed) - 0.5) * 0.36
            r = 0.62 + SL._hash(i + 12, asym_seed) * 0.55
            pts_2d.append((math.cos(a) * hx * r, math.sin(a) * hy * r))

        def xf(lx, ly, lz):
            p = SL._rot_xyz((lx, ly, lz), rx, ry, rz)
            return (cx + p[0], cy + p[1], cz + p[2])

        front = [xf(px, py, hz) for px, py in pts_2d]
        back = [xf(px, py, -hz) for px, py in pts_2d]
        cf = xf(0.0, 0.0, hz * 1.45)
        cb = xf(0.0, 0.0, -hz * 1.45)
        puv = [(_clamp01(0.5 + px / (2.4 * hx)), _clamp01(0.5 + py / (2.4 * hy))) for px, py in pts_2d]
        nv = len(pts_2d)
        for i in range(nv):
            j = (i + 1) % nv
            g.add_tri(cf, front[i], front[j], (0.5, 0.5), puv[i], puv[j])
            g.add_tri(cb, back[j], back[i], (0.5, 0.5), puv[j], puv[i])
            u0, u1 = i / nv, (i + 1) / nv
            g.add_tri(front[i], back[i], back[j], (u0, 0.0), (u0, 1.0), (u1, 1.0))
            g.add_tri(front[i], back[j], front[j], (u0, 0.0), (u1, 1.0), (u1, 0.0))

    if variant == "a":
        # Variant A: Towering vertical lightning-crack obsidian portal jaws framing a hollow vertical rift!
        specs = (
            (-0.72, 1.18, 0.08, 0.32, 0.62, 0.11, 0.12, 0.25, -0.32, 101),
            (0.68, 1.28, -0.10, 0.30, 0.58, 0.10, -0.10, -0.22, 0.28, 107),
            (-0.88, 0.32, -0.06, 0.36, 0.68, 0.12, 0.08, 0.30, -0.14, 113),
            (0.84, 0.22, 0.12, 0.34, 0.64, 0.11, -0.06, -0.28, 0.16, 127),
            (-0.74, -0.68, 0.10, 0.32, 0.60, 0.11, -0.14, 0.24, 0.22, 131),
            (0.76, -0.78, -0.08, 0.35, 0.62, 0.12, 0.12, -0.26, -0.20, 137),
            (-0.22, 1.62, 0.04, 0.26, 0.44, 0.09, 0.18, 0.10, -0.45, 139),
            (0.28, -1.52, -0.06, 0.28, 0.48, 0.09, -0.16, -0.12, 0.42, 149),
            (-0.48, 0.78, 0.22, 0.18, 0.34, 0.07, 0.22, 0.40, -0.52, 151),
            (0.52, -0.26, -0.20, 0.20, 0.36, 0.07, -0.20, -0.38, 0.48, 157),
        )
    elif variant == "b":
        # Variant B: Wide diagonal slashing spatial-fracture rift with stepped crystalline shear plates!
        specs = (
            (-1.28, 0.72, 0.14, 0.58, 0.24, 0.09, 0.10, 0.18, 0.48, 201),
            (-0.42, 0.88, -0.12, 0.64, 0.26, 0.10, -0.08, -0.14, 0.36, 207),
            (0.58, 0.48, 0.16, 0.62, 0.24, 0.09, 0.14, 0.22, 0.52, 213),
            (1.36, -0.18, -0.10, 0.54, 0.22, 0.08, -0.12, -0.20, 0.44, 227),
            (-1.12, -0.24, -0.16, 0.56, 0.24, 0.09, -0.10, 0.26, 0.42, 231),
            (-0.18, -0.78, 0.12, 0.66, 0.25, 0.10, 0.08, -0.18, 0.38, 237),
            (0.84, -0.92, -0.14, 0.58, 0.22, 0.09, -0.14, 0.16, 0.50, 239),
            (0.18, 0.22, 0.28, 0.34, 0.16, 0.06, 0.20, -0.32, 0.62, 249),
            (-0.56, -0.12, -0.26, 0.36, 0.16, 0.06, -0.22, 0.34, 0.58, 251),
        )
    else:
        # Variant C: Crescent-curved swirling obsidian vortex rift jaws cupping a hollow spiral center!
        specs = []
        for i in range(10):
            ang = -0.35 + (i / 9.0) * (math.pi * 1.65)
            rad = 0.92 + 0.22 * math.sin(i * 1.7)
            cx = math.cos(ang) * rad
            cy = math.sin(ang) * rad * 1.12
            cz = 0.24 * math.sin(ang * 2.0 + 0.5)
            hx = 0.28 + 0.10 * math.sin(i * 1.3)
            hy = 0.48 + 0.12 * math.cos(i * 1.9)
            specs.append((cx, cy, cz, hx, hy, 0.09, 0.25 * math.cos(ang), 0.32 * math.sin(ang), ang + 0.65, 301 + i * 7))

    for cx, cy, cz, hx, hy, hz, rx, ry, rz, sd in specs:
        add_faceted_shard((cx, cy, cz), (hx, hy, hz), (rx, ry, rz), sd)
    return g


def _build_sakuga_smear_arc_heavy() -> SL.ShellGeo:
    """7) Thick concave sculpted 3D sword-smear crescent with razor outer bevel & clean U-along-arc V-across-width UVs."""
    g = SL.ShellGeo()
    span = math.radians(218.0)

    # 6-row cross-section across width v in [0, 1]:
    # v=0 inner feathered trail -> concave hollow scoop -> thick mid ridge -> razor outer cutting bevel at v=1!
    def smear_pos(u: float, v: float):
        # u in [0, 1] runs tail -> blade belly -> razor leading slash tip!
        ang = (u - 0.5) * span
        # Skewed anime slash taper: narrow whipping tail (u=0), wide heavy smear belly (u=0.68), razor tip (u=1)!
        w_skew = (u / 0.68 * 0.5) if u < 0.68 else (0.5 + (u - 0.68) / 0.32 * 0.5)
        taper = max(0.04, math.sin(w_skew * math.pi) ** 0.62)
        r_outer = 1.68
        width = 0.78 * taper
        r_inner = r_outer - width
        rr = r_inner + width * v

        # Concave sculpted 3D blade-smear cross-section: thick raised ridge at v=0.72, hollow concave scoop inside, razor outer bevel!
        thick_prof = math.sin(v * math.pi) ** 0.85 * (0.45 + 0.55 * v)
        concave = -0.10 * math.sin(min(1.0, v / 0.68) * math.pi) * taper
        height = (0.22 * thick_prof * taper) + concave
        # Subtle dramatic anime slash twist along arc
        tw = math.radians(14.0) * (u - 0.5)
        ct, st = math.cos(tw), math.sin(tw)
        r_off = (v - 0.5) * width
        r_t = r_outer - 0.5 * width + r_off * ct - height * st
        y_t = r_off * st + height * ct
        return (math.sin(ang) * r_t, y_t, -math.cos(ang) * r_t)

    g.add_grid(52, 8, smear_pos)
    return g


def _build_sakuga_petal_shard() -> SL.ShellGeo:
    """8) Curved, twisted, bisected obsidian-lacquer petal shard (for swarm.shell sakuga petals)."""
    g = SL.ShellGeo()

    def petal_pos(u: float, v: float):
        # v: base stem (0) -> bisected notched sakura petal tip (1); u: left edge (0) -> right edge (1)
        s = (u - 0.5) * 2.0  # -1..1
        # Classic sakura petal outline with crisp V-shaped bisected notch right at the tip (v > 0.72, |s| small)!
        w_env = max(0.04, math.sin(max(0.03, v * 0.94 + 0.03) * math.pi) ** 0.68) * (0.72 + 0.45 * v)
        notch = 0.24 * math.exp(-((s / 0.26) ** 2)) * (v ** 3.2)
        zz = -0.58 + (v - notch) * 1.24
        xx = s * 0.44 * w_env

        # Graceful concave cup arch + organic aerodynamic S-twist along length!
        cup = 0.14 * (1.0 - s * s) * math.sin(v * math.pi)
        curl = -0.18 * (v ** 2.1)
        twist = 0.48 * (v - 0.35)
        ct, st = math.cos(twist), math.sin(twist)
        rx = xx * ct - (cup + curl) * st
        ry = xx * st + (cup + curl) * ct
        return (rx, ry, zz)

    g.add_grid(12, 14, petal_pos)
    return g


SCULPT_SPECS: dict[str, dict[str, Any]] = {
    "chain_link_forged": {"builder": _build_chain_link_forged, "pivot": "center", "uvScrollAxis": "none", "bevel": 0.014},
    "leviathan_head_v2": {"builder": _build_leviathan_head_v2, "pivot": "center", "uvScrollAxis": "none", "bevel": 0.0},
    "cathedral_rose_3d": {"builder": _build_cathedral_rose_3d, "pivot": "center", "uvScrollAxis": "none", "bevel": 0.008},
    "dimensional_rift_jaws_a": {"builder": lambda: _build_rift_jaws_variant("a"), "pivot": "center", "uvScrollAxis": "v", "bevel": 0.012},
    "dimensional_rift_jaws_b": {"builder": lambda: _build_rift_jaws_variant("b"), "pivot": "center", "uvScrollAxis": "v", "bevel": 0.012},
    "dimensional_rift_jaws_c": {"builder": lambda: _build_rift_jaws_variant("c"), "pivot": "center", "uvScrollAxis": "v", "bevel": 0.012},
    "sakuga_smear_arc_heavy": {"builder": _build_sakuga_smear_arc_heavy, "pivot": "center", "uvScrollAxis": "u", "bevel": 0.0},
    "sakuga_petal_shard": {"builder": _build_sakuga_petal_shard, "pivot": "center", "uvScrollAxis": "none", "bevel": 0.0},
}


# =========================================================================== BLENDER 5.2 EXPORT BRIDGE


_BLENDER_BATCH_SCRIPT = r'''
import json, math, os, sys
import bpy, bmesh

argv = sys.argv
cfg_path = argv[argv.index("--") + 1]
with open(cfg_path, encoding="utf-8") as fh:
    jobs = json.load(fh)

for job in jobs:
    name = job["name"]
    obj_in = job["obj_in"]
    obj_out = job["obj_out"]
    glb_out = job["glb_out"]
    fbx_out = job["fbx_out"]
    bevel_w = float(job.get("bevel", 0.0))

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.obj_import(filepath=obj_in, forward_axis="NEGATIVE_Z", up_axis="Y")
    objs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    if not objs:
        raise RuntimeError(f"Blender failed to import {obj_in}")
    ob = objs[0]
    ob.name = name
    bpy.context.view_layer.objects.active = ob
    ob.select_set(True)

    # Clean topology, optional subtle studio bevel on hard-edged architectural meshes, triangulate & purge degenerates!
    me = ob.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.dissolve_degenerate(bm, dist=1e-4, edges=bm.edges[:])
    if bevel_w > 0.0 and len(bm.edges) < 12000:
        sharp_edges = [e for e in bm.edges if len(e.link_faces) == 2 and e.calc_face_angle(0.0) > math.radians(38.0)]
        if sharp_edges and len(sharp_edges) < 1800:
            bmesh.ops.bevel(bm, geom=sharp_edges, offset=bevel_w, segments=1, affect="EDGES", clamp_overlap=True)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bmesh.ops.dissolve_degenerate(bm, dist=1e-4, edges=bm.edges[:])
    bm.to_mesh(me)
    bm.free()

    # Clamp UVs strictly to [0, 1] and enable smooth shading + double-sided material for GLB/FBX
    if me.uv_layers:
        uv_layer = me.uv_layers.active.data
        for loop in uv_layer:
            loop.uv.x = max(0.0, min(1.0, float(loop.uv.x)))
            loop.uv.y = max(0.0, min(1.0, float(loop.uv.y)))
    for poly in me.polygons:
        poly.use_smooth = (bevel_w == 0.0)

    mat = bpy.data.materials.new(name=f"{name}_mat")
    mat.use_nodes = True
    mat.use_backface_culling = False
    if me.materials:
        me.materials[0] = mat
    else:
        me.materials.append(mat)

    os.makedirs(os.path.dirname(obj_out) or ".", exist_ok=True)
    bpy.ops.wm.obj_export(
        filepath=obj_out,
        export_selected_objects=True,
        export_uv=True,
        export_normals=True,
        export_materials=False,
        export_triangulated_mesh=True,
        forward_axis="NEGATIVE_Z",
        up_axis="Y",
    )
    bpy.ops.export_scene.gltf(
        filepath=glb_out,
        export_format="GLB",
        use_selection=True,
        export_texcoords=True,
        export_normals=True,
    )
    bpy.ops.export_scene.fbx(
        filepath=fbx_out,
        use_selection=True,
        mesh_smooth_type="FACE",
        axis_forward="-Z",
        axis_up="Y",
    )
print("BLENDER_SCULPT_OK:", len(jobs))
'''


def _parse_obj_metrics(obj_path: str) -> tuple[int, int, list[float], int]:
    """Return (verts, tris, native_bounds, degenerate_tris) from an .obj file."""
    verts = []
    tris = 0
    with open(obj_path, encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("v "):
                parts = line.split()
                verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif line.startswith("f "):
                tris += 1
    xs = [p[0] for p in verts] or [0.0]
    ys = [p[1] for p in verts] or [0.0]
    zs = [p[2] for p in verts] or [0.0]
    bounds = [
        round(max(max(xs) - min(xs), 0.05), 4),
        round(max(max(ys) - min(ys), 0.05), 4),
        round(max(max(zs) - min(zs), 0.05), 4),
    ]
    degen = SL.count_obj_degenerate_tris(obj_path)
    return len(verts), tris, bounds, degen


def _rel_posix(path: str) -> str:
    try:
        rel = os.path.relpath(path, os.getcwd())
        if not rel.startswith(".."):
            return rel.replace("\\", "/")
    except ValueError:
        pass
    return path.replace("\\", "/")


def sculpt_all(
    names=None,
    out_dir: str = DEFAULT_OUT,
    registry_path: str = DEFAULT_REGISTRY,
    use_blender: bool = True,
    blender_exe: str | None = None,
) -> dict[str, Any]:
    targets = list(names) if names else list(SCULPT_SPECS.keys())
    unknown = [n for n in targets if n not in SCULPT_SPECS]
    if unknown:
        return {"schema": 1, "status": "fail", "summary": f"unknown sculpt shell(s): {unknown}", "shells": []}

    os.makedirs(out_dir, exist_ok=True)
    exe = SL.find_blender(blender_exe) if use_blender else None
    backend = "blender" if exe else "python"

    geos = {name: SCULPT_SPECS[name]["builder"]() for name in targets}

    # Always write clean base OBJs first (either direct output for Python fallback, or input to Blender 5.2!)
    blender_ok = False
    if exe:
        with tempfile.TemporaryDirectory(prefix="blender_sculpt_") as tmp:
            jobs = []
            for name in targets:
                tmp_in = os.path.join(tmp, f"{name}_raw.obj")
                with open(tmp_in, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(geos[name].to_obj(name))
                jobs.append(
                    {
                        "name": name,
                        "obj_in": os.path.abspath(tmp_in),
                        "obj_out": os.path.abspath(os.path.join(out_dir, f"{name}.obj")),
                        "glb_out": os.path.abspath(os.path.join(out_dir, f"{name}.glb")),
                        "fbx_out": os.path.abspath(os.path.join(out_dir, f"{name}.fbx")),
                        "bevel": SCULPT_SPECS[name]["bevel"],
                    }
                )
            script_p = os.path.join(tmp, "run_sculpt.py")
            cfg_p = os.path.join(tmp, "jobs.json")
            with open(script_p, "w", encoding="utf-8") as fh:
                fh.write(_BLENDER_BATCH_SCRIPT)
            with open(cfg_p, "w", encoding="utf-8") as fh:
                json.dump(jobs, fh)
            proc = subprocess.run(
                [exe, "--background", "--python", script_p, "--", cfg_p],
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            if proc.returncode == 0 and "BLENDER_SCULPT_OK" in proc.stdout:
                blender_ok = True
            else:
                backend = "python_fallback"

    if not blender_ok:
        backend = "python"
        for name in targets:
            geo = geos[name]
            obj_p = os.path.join(out_dir, f"{name}.obj")
            glb_p = os.path.join(out_dir, f"{name}.glb")
            fbx_p = os.path.join(out_dir, f"{name}.fbx")
            with open(obj_p, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(geo.to_obj(name))
            SL.export_glb(geo, name, glb_p)
            with open(fbx_p, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(geo.to_fbx_ascii(name))

    # Load & atomically update assets/effects/_shells.json preserving all 56 existing canonical shells!
    reg_doc: dict[str, Any] = {"schema": 1, "shells": {}}
    if os.path.isfile(registry_path):
        with open(registry_path, encoding="utf-8") as fh:
            reg_doc = json.load(fh)
    reg_shells = reg_doc.setdefault("shells", {})

    results = []
    for name in targets:
        obj_p = os.path.join(out_dir, f"{name}.obj")
        glb_p = os.path.join(out_dir, f"{name}.glb")
        fbx_p = os.path.join(out_dir, f"{name}.fbx")
        verts, tris, native, degen = _parse_obj_metrics(obj_p)
        if degen > 0 or tris > 10000:
            # Fallback to exact clean ShellGeo if Blender bevel pushed tris > 10000 or introduced any degenerate tri
            geo = geos[name]
            with open(obj_p, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(geo.to_obj(name))
            SL.export_glb(geo, name, glb_p)
            verts, tris, native, degen = _parse_obj_metrics(obj_p)
        if degen > 0:
            raise ValueError(f"{name}: {degen} degenerate zero-area tris in {obj_p}")

        existing_id = ""
        if isinstance(reg_shells.get(name), dict):
            existing_id = str(reg_shells[name].get("assetId") or "")

        spec = SCULPT_SPECS[name]
        entry = {
            "name": name,
            "file": _rel_posix(obj_p),
            "assetId": existing_id,
            "tris": tris,
            "verts": verts,
            "native": native,
            "uvScrollAxis": spec["uvScrollAxis"],
            "doubleSided": True,
            "pivot": spec["pivot"],
            "obj": _rel_posix(obj_p),
            "glb": _rel_posix(glb_p),
            "fbx": _rel_posix(fbx_p),
            "sculptBackend": backend,
        }
        reg_shells[name] = entry
        results.append(entry)

    os.makedirs(os.path.dirname(registry_path) or ".", exist_ok=True)
    tmp_reg = registry_path + ".tmp"
    with open(tmp_reg, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(reg_doc, fh, indent=2)
        fh.write("\n")
    os.replace(tmp_reg, registry_path)

    return {
        "schema": 1,
        "status": "pass",
        "backend": backend,
        "summary": f"blender_sculpt: sculpted {len(results)} hero shell(s) via {backend} (registry={len(reg_shells)}, degenerate_tris=0)",
        "next_action": "Visually inspect shaded contact sheet via read_file",
        "shells": results,
        "registry_count": len(reg_shells),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Sculpt & export 8 v5.0 hero VFX shells via Blender 5.2 (with Python fallback)")
    ap.add_argument("names", nargs="*", help="Optional subset of hero shell names")
    ap.add_argument("--out", default=DEFAULT_OUT, help="Output directory (default: build/vfxshells)")
    ap.add_argument("--registry", default=DEFAULT_REGISTRY, help="Registry JSON path (default: assets/effects/_shells.json)")
    ap.add_argument("--no-blender", action="store_true", help="Force deterministic pure-Python fallback")
    ap.add_argument("--blender-exe", default=None, help="Explicit path to Blender executable")
    args = ap.parse_args(argv)
    rep = sculpt_all(
        names=args.names or None,
        out_dir=args.out,
        registry_path=args.registry,
        use_blender=not args.no_blender,
        blender_exe=args.blender_exe,
    )
    print(json.dumps(rep))
    return 0 if rep["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
