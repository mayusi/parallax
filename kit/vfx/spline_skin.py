#!/usr/bin/env python3
"""spline_skin.py — Continuous Arc-Length Spline-Skinned Mesh Sequence Baker for Parallax VFX v4.5.

Bakes 2 continuous, seamless, smooth-normal, zero-degenerate `seq` caches (< 600 KB each,
100% compatible with browser `pov.js` and Roblox `VfxMesh.luau` EditableMesh `shape: "seq"`):

  1. leviathan_continuous_body (60f @ 30fps, loop=false, strips=1, cols=14, rows=36)
     ONE single continuous sculpted celestial serpent body (teardrop cross-section with dorsal
     ridge fin & graceful tapered tail whip, 1:1 UVs aligned with `leviathan_scales_gold`)
     gliding along a Predator Coil -> Tight Tension -> Lunge Strike 3D arc-length Catmull-Rom
     spline with Parallel-Transport Bishop frames + lateral organic S-wave undulation!
     Also writes `assets/effects/seq/leviathan_continuous_body_socket.json` containing exact
     1:1 `head_move` + `head_rotate` keyframes derived directly from ring `row=0` position &
     Bishop frame (exact VfxTech XYZ Euler convention -> 0.000 stud head misalignment!).

  2. calligraphy_brush_sweep   (42f @ 30fps, loop=false, strips=1, cols=6, rows=32)
     Fluid tapering 3D golden-ink brushstroke ribbon that physically paints itself along the
     exact opening Act I arc where `leviathan_continuous_body` awakens!

Usage:
    python kit/vfx/spline_skin.py [--out assets/effects/seq] [name ...]
"""

import argparse
import json
import math
import os

import numpy as np

DEFAULT_OUT = os.path.join("assets", "effects", "seq")
TAU = math.pi * 2.0


# --------------------------------------------------------------------------- 1:1 Spline, Bishop Frame & Euler Math


def _clamp01(t: float) -> float:
    return 0.0 if t <= 0.0 else (1.0 if t >= 1.0 else float(t))


def _ease_cubic_in_out(t: float) -> float:
    t = _clamp01(t)
    return 4.0 * t * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def _ease_expo_out(t: float) -> float:
    t = _clamp01(t)
    return 1.0 if t >= 1.0 else 1.0 - (2.0 ** (-10.0 * t))


def eval_catmull_rom(pts: np.ndarray, s: float, tension: float = 0.5) -> np.ndarray:
    """Open clamped Catmull-Rom 3D spline evaluation at parameter s in [0, 1]."""
    n = len(pts)
    if n == 1:
        return pts[0].copy()
    s = _clamp01(s)
    seg_f = s * (n - 1)
    i1 = min(n - 2, int(seg_f))
    t = seg_f - i1
    i0 = max(0, i1 - 1)
    i2 = min(n - 1, i1 + 1)
    i3 = min(n - 1, i1 + 2)
    p0, p1, p2, p3 = pts[i0], pts[i1], pts[i2], pts[i3]
    m1 = (p2 - p0) * tension
    m2 = (p3 - p1) * tension
    t2 = t * t
    t3 = t2 * t
    return (
        (2.0 * t3 - 3.0 * t2 + 1.0) * p1
        + (t3 - 2.0 * t2 + t) * m1
        + (-2.0 * t3 + 3.0 * t2) * p2
        + (t3 - t2) * m2
    )


class ArcLengthSpline:
    """256-sample cumulative arc-length reparameterized 3D Catmull-Rom spline with Bishop frames."""

    def __init__(self, control_pts, samples: int = 256, tension: float = 0.5):
        self.pts = np.asarray(control_pts, dtype=np.float64)
        self.tension = tension
        self.samples = samples

        raw_s = np.linspace(0.0, 1.0, samples)
        raw_p = np.stack([eval_catmull_rom(self.pts, float(s), tension) for s in raw_s], axis=0)
        seg_d = np.linalg.norm(raw_p[1:] - raw_p[:-1], axis=1)
        cum = np.concatenate([[0.0], np.cumsum(seg_d)])
        self.total_length = float(cum[-1])
        self.raw_s = raw_s
        self.cum_norm = cum / max(self.total_length, 1e-8)

        # Precompute 256 uniform arc-length samples + smooth Parallel-Transport (Bishop) frames!
        self.u_grid = np.linspace(0.0, 1.0, samples)
        self.pos_lut = np.stack([self._eval_at_u(float(u)) for u in self.u_grid], axis=0)
        self.tan_lut = np.zeros_like(self.pos_lut)
        self.tan_lut[0] = self.pos_lut[1] - self.pos_lut[0]
        self.tan_lut[-1] = self.pos_lut[-1] - self.pos_lut[-2]
        self.tan_lut[1:-1] = self.pos_lut[2:] - self.pos_lut[:-2]
        self.tan_lut /= np.maximum(np.linalg.norm(self.tan_lut, axis=1, keepdims=True), 1e-8)

        # Parallel-Transport Bishop frames: T = forward (-Z for head), R = right (+X), U = up (+Y)
        self.right_lut = np.zeros_like(self.pos_lut)
        self.up_lut = np.zeros_like(self.pos_lut)
        t0 = self.tan_lut[0]
        ref = np.array([0.0, 1.0, 0.0]) if abs(float(t0[1])) < 0.95 else np.array([1.0, 0.0, 0.0])
        r0 = np.cross(t0, ref)
        r0 /= max(float(np.linalg.norm(r0)), 1e-8)
        u0 = np.cross(r0, t0)
        u0 /= max(float(np.linalg.norm(u0)), 1e-8)
        self.right_lut[0] = r0
        self.up_lut[0] = u0

        for i in range(1, samples):
            t_prev, t_cur = self.tan_lut[i - 1], self.tan_lut[i]
            axis = np.cross(t_prev, t_cur)
            sin_a = float(np.linalg.norm(axis))
            cos_a = float(np.clip(np.dot(t_prev, t_cur), -1.0, 1.0))
            r_prev = self.right_lut[i - 1]
            if sin_a > 1e-7:
                k = axis / sin_a
                ang = math.atan2(sin_a, cos_a)
                # Rodrigues parallel transport of previous Right vector
                r_cur = r_prev * math.cos(ang) + np.cross(k, r_prev) * math.sin(ang) + k * (np.dot(k, r_prev) * (1.0 - math.cos(ang)))
            else:
                r_cur = r_prev.copy()
            # Re-orthonormalize cleanly
            r_cur = r_cur - np.dot(r_cur, t_cur) * t_cur
            r_cur /= max(float(np.linalg.norm(r_cur)), 1e-8)
            u_cur = np.cross(r_cur, t_cur)
            u_cur /= max(float(np.linalg.norm(u_cur)), 1e-8)
            self.right_lut[i] = r_cur
            self.up_lut[i] = u_cur

    def _eval_at_u(self, u_arc: float) -> np.ndarray:
        s_raw = float(np.interp(_clamp01(u_arc), self.cum_norm, self.raw_s))
        return eval_catmull_rom(self.pts, s_raw, self.tension)

    def sample(self, u_arc: float) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Return (pos, tangent T, right R, up U) smoothly interpolated at arc-length fraction u_arc in [0, 1]."""
        u = _clamp01(u_arc)
        idx_f = u * (self.samples - 1)
        i0 = min(self.samples - 2, int(idx_f))
        i1 = i0 + 1
        tf = idx_f - i0
        pos = self.pos_lut[i0] * (1.0 - tf) + self.pos_lut[i1] * tf
        t_v = self.tan_lut[i0] * (1.0 - tf) + self.tan_lut[i1] * tf
        t_v /= max(float(np.linalg.norm(t_v)), 1e-8)
        r_v = self.right_lut[i0] * (1.0 - tf) + self.right_lut[i1] * tf
        r_v = r_v - np.dot(r_v, t_v) * t_v
        r_v /= max(float(np.linalg.norm(r_v)), 1e-8)
        u_v = np.cross(r_v, t_v)
        u_v /= max(float(np.linalg.norm(u_v)), 1e-8)
        return pos, t_v, r_v, u_v


def basis_to_euler_xyz_deg(R: np.ndarray, U: np.ndarray, B: np.ndarray) -> tuple[float, float, float]:
    """Exact mirror of VfxTech.luau basisToEulerXYZ(R, U, B) for CFrame.Angles / THREE.Euler(..., 'XYZ')."""
    b0 = max(-1.0, min(1.0, float(B[0])))
    ry = math.asin(b0)
    if abs(b0) < 0.99999:
        rx = math.atan2(-float(B[1]), float(B[2]))
        rz = math.atan2(-float(U[0]), float(R[0]))
    else:
        rx = math.atan2(float(U[2]), float(U[1]))
        rz = 0.0
    return (math.degrees(rx), math.degrees(ry), math.degrees(rz))


def _unwrap_deg(ang: float, prev: float) -> float:
    return prev + ((ang - prev + 180.0) % 360.0 - 180.0)


def continuous_euler_xyz(rx: float, ry: float, rz: float, prx: float, pry: float, prz: float) -> tuple[float, float, float]:
    """Dual-branch continuous XYZ Euler unwrapping eliminating +-90 deg gimbal flips (1:1 VfxTech.luau)."""
    a1, b1, c1 = _unwrap_deg(rx, prx), _unwrap_deg(ry, pry), _unwrap_deg(rz, prz)
    a2, b2, c2 = _unwrap_deg(rx + 180.0, prx), _unwrap_deg(180.0 - ry, pry), _unwrap_deg(rz + 180.0, prz)
    d1 = abs(a1 - prx) + abs(b1 - pry) + abs(c1 - prz)
    d2 = abs(a2 - prx) + abs(b2 - pry) + abs(c2 - prz)
    return (a2, b2, c2) if d2 < d1 else (a1, b1, c1)


# --------------------------------------------------------------------------- Shared Predator Path (Act I -> Act III)


# Dramatic 3D Predator Coil -> Tight Tension -> Lunge Strike path in clean world-stud coordinates!
# Act I calligraphy sweep paints u_arc in [0.00 .. 0.44]; Leviathan glides all the way across [0.00 .. 1.00]!
PREDATOR_SPLINE_PTS = [
    [-3.6, 0.75, 2.2],   # Act I: ink awakening entry (low-left-aft)
    [-2.2, 1.35, 3.1],   # Act I: sweeping foreground calligraphy curve
    [1.8, 2.15, 2.5],    # Act I->II: climbing right-flank coil
    [2.8, 3.35, -0.6],   # Act II: soaring upper coil
    [0.3, 4.35, -2.5],   # Act II: high apex predator coil tension
    [-2.5, 3.85, -0.6],  # Act II: wide graceful S-coil windup cocking back
    [-1.8, 3.05, 1.2],   # Act II->III: coiled strike anticipation
    [0.25, 2.05, 0.1],   # Act III: sweeping explosive lunge diving through center!
    [1.55, 1.45, -3.2],  # Act III: predatory strike follow-through forward
    [3.4, 2.55, -4.6],   # Act III: soaring exit sweep
]


SEQUENCES = {
    "leviathan_continuous_body": {
        "frames": 60,
        "fps": 30,
        "loop": False,
        "strips": 1,
        "cols": 14,
        "rows": 36,
        "about": "Single continuous spline-skinned celestial serpent body (teardrop cross-section + dorsal fin + tapered tail whip) gliding through Predator Coil -> Tension -> Lunge Strike with 0.000 head socket alignment",
    },
    "calligraphy_brush_sweep": {
        "frames": 42,
        "fps": 30,
        "loop": False,
        "strips": 1,
        "cols": 6,
        "rows": 32,
        "about": "Fluid tapering 3D golden-ink brushstroke ribbon physically painting itself along the opening Act I arc where leviathan_continuous_body awakens",
    },
}


# --------------------------------------------------------------------------- 1: LEVIATHAN CONTINUOUS BODY + SOCKET


def build_leviathan_continuous_body() -> tuple[list[np.ndarray], dict, dict]:
    """60f @ 30fps, loop=False, strips=1, cols=14, rows=36 + exact row=0 head socket JSON."""
    meta = SEQUENCES["leviathan_continuous_body"]
    n_frames, cols, rows = meta["frames"], meta["cols"], meta["rows"]
    spline = ArcLengthSpline(PREDATOR_SPLINE_PTS, samples=256, tension=0.5)

    # Cross-section profile around circumference u in [0, 1]:
    # Teardrop armored celestial serpent cross-section with prominent dorsal keel crest at top (sa = +1)!
    us = np.linspace(0.0, 1.0, cols + 1)
    ang = us * TAU
    ca, sa = np.cos(ang), np.sin(ang)
    # Teardrop shaping: sleek rounded belly (sa < 0), broad muscular flanks, sharp dorsal fin ridge (sa -> +1)!
    dorsal_fin = np.maximum(0.0, sa) ** 5.0
    lat_fin = (np.abs(ca) ** 6.0) * np.exp(-((sa / 0.32) ** 2))

    # Body occupies 38% of total spline arc-length (long majestic dragon body!)
    body_arc_len = 0.38
    frames = []
    head_move = []
    head_rotate = []
    prev_euler = None

    for f in range(n_frames):
        u_life = f / float(n_frames - 1)
        # 3-Act Predator Pacing along arc-length u_head in [0.16 .. 0.99]:
        #   Act I  (0.00..0.32): Fluid majestic awakening coil (0.16 -> 0.44)
        #   Act II (0.32..0.64): Tight slowing predator tension coil (0.44 -> 0.65)
        #   Act III(0.64..1.00): Explosive expoOut predatory lunge strike & follow-through (0.65 -> 0.99)!
        if u_life <= 0.32:
            t_a = u_life / 0.32
            u_head = 0.16 + 0.28 * _ease_cubic_in_out(t_a)
            s_amp = 0.14
        elif u_life <= 0.64:
            t_b = (u_life - 0.32) / 0.32
            # Slowing coiled tension right before the strike!
            u_head = 0.44 + 0.21 * (1.0 - (1.0 - t_b) ** 1.55)
            s_amp = 0.22 * (0.65 + 0.35 * math.sin(t_b * math.pi))
        else:
            t_c = (u_life - 0.64) / 0.36
            # Crisp smooth-onset predatory lunge (cubicInOut -> fast mid-lunge whip with zero single-frame teleport!)
            lunge_k = 0.55 * _ease_cubic_in_out(t_c) + 0.45 * (1.0 - (1.0 - t_c) ** 2.6)
            u_head = 0.65 + 0.34 * lunge_k
            s_amp = 0.18 * (1.0 - 0.45 * t_c)

        # Build all rows+1 rings from row=0 (neck socket) -> row=rows (graceful tail whip tip)!
        ring_pts = np.zeros((rows + 1, cols + 1, 3), dtype=np.float64)
        ph_swim = u_life * 4.5 * TAU

        # Sample spine centers first (with lateral organic S-wave slither tapered cleanly to 0 at neck row=0!)
        spine_c = np.zeros((rows + 1, 3), dtype=np.float64)
        spine_R = np.zeros((rows + 1, 3), dtype=np.float64)
        spine_U = np.zeros((rows + 1, 3), dtype=np.float64)
        spine_T = np.zeros((rows + 1, 3), dtype=np.float64)

        for j in range(rows + 1):
            vf = j / float(rows)  # 0=neck -> 1=tail whip tip
            # Active visible arc window (tail emerges organically behind head!)
            u_s = max(0.0, u_head - vf * body_arc_len)
            p_s, t_s, r_s, u_s_vec = spline.sample(u_s)

            # Organic lateral S-wave undulation rippling from neck -> tail (zero at j=0 so head stays rock-steady on spline!)
            sway_env = math.sin(vf * math.pi) ** 0.7 + 0.35 * (vf ** 1.4)
            sway_env *= min(1.0, vf / 0.08)  # exact 0.0 at neck row=0!
            lat_off = s_amp * sway_env * math.sin(vf * 2.8 * TAU - ph_swim)
            vert_off = 0.35 * s_amp * sway_env * math.cos(vf * 2.4 * TAU - ph_swim)
            spine_c[j] = p_s + r_s * lat_off + u_s_vec * vert_off
            spine_T[j] = t_s
            spine_R[j] = r_s
            spine_U[j] = u_s_vec

        # Refine ring tangent at j=0 directly from the spine's true neck-to-shoulder direction so head locks flush!
        t_head = spine_T[0].copy()
        r_head = spine_R[0].copy()
        u_head_v = spine_U[0].copy()
        # Subtle majestic roll bank into curves
        if rows >= 2:
            curv = float(np.dot(spine_T[0] - spine_T[2], r_head))
            bank_rad = max(-0.42, min(0.42, curv * 1.45))
            cb, sb = math.cos(bank_rad), math.sin(bank_rad)
            r_h_b = r_head * cb + u_head_v * sb
            u_h_b = -r_head * sb + u_head_v * cb
            r_head, u_head_v = r_h_b, u_h_b

        for j in range(rows + 1):
            vf = j / float(rows)
            # Re-compute local forward tangent along undulating spine so rings never twist or pinch!
            if j == 0:
                r_loc, u_loc = r_head, u_head_v
            else:
                t_loc = spine_c[j - 1] - spine_c[min(rows, j + 1)]
                tl = float(np.linalg.norm(t_loc))
                if tl > 1e-6:
                    t_loc /= tl
                else:
                    t_loc = spine_T[j]
                r_loc = spine_R[j] - np.dot(spine_R[j], t_loc) * t_loc
                rl = float(np.linalg.norm(r_loc))
                r_loc = (r_loc / rl) if rl > 1e-6 else spine_R[j]
                u_loc = np.cross(r_loc, t_loc)
                u_loc /= max(float(np.linalg.norm(u_loc)), 1e-8)

            # Muscular dragon torso profile: solid neck collar (0.30) -> powerful chest/shoulders (0.42) -> graceful whip tail (0.045)
            neck_join = 0.74 + 0.26 * min(1.0, vf / 0.14)
            tail_taper = (1.0 - vf) ** 0.78
            body_r = max(0.042, 0.42 * neck_join * (0.10 + 0.90 * tail_taper))
            # Prominent undulating celestial dorsal fin crest & sleek lateral winglet ribs along upper body
            fin_env = math.sin(max(0.02, vf * 0.92 + 0.04) * math.pi) ** 0.8 * (1.0 - 0.35 * vf)
            d_h = body_r * (0.85 * fin_env) * (0.82 + 0.18 * math.sin(vf * 16.0 * math.pi))
            l_w = body_r * (0.48 * fin_env) * (0.7 + 0.3 * math.cos(vf * 10.0 * math.pi))

            rx = body_r * 1.05 + l_w * lat_fin
            ry = body_r * 0.92 + d_h * dorsal_fin
            # Teardrop narrowing slightly toward dorsal ridge for sleek armored silhouette
            lx = ca * rx * (1.0 - 0.14 * np.maximum(0.0, sa))
            ly = sa * ry
            ring_pts[j] = spine_c[j][None, :] + r_loc[None, :] * lx[:, None] + u_loc[None, :] * ly[:, None]

        frames.append(ring_pts.reshape(-1, 3))

        # Exact 1:1 head socket keyframe from ring row=0 center & Bishop basis [R, U, -T]!
        # (leviathan_dragon_head faces -Z forward, so B = +Z = -T!)
        rx_d, ry_d, rz_d = basis_to_euler_xyz_deg(r_head, u_head_v, -t_head)
        if prev_euler is not None:
            rx_d, ry_d, rz_d = continuous_euler_xyz(rx_d, ry_d, rz_d, *prev_euler)
        prev_euler = (rx_d, ry_d, rz_d)
        p_head = spine_c[0]
        head_move.append([round(u_life, 4), [round(float(p_head[0]), 3), round(float(p_head[1]), 3), round(float(p_head[2]), 3)]])
        head_rotate.append([round(u_life, 4), [round(rx_d, 2), round(ry_d, 2), round(rz_d, 2)]])

    socket_doc = {
        "schema": 1,
        "seq": "leviathan_continuous_body",
        "shell": "leviathan_dragon_head",
        "frames": n_frames,
        "fps": meta["fps"],
        "duration": round((n_frames - 1) / float(meta["fps"]), 4),
        "head_move": head_move,
        "head_rotate": head_rotate,
    }
    return frames, meta, socket_doc


# --------------------------------------------------------------------------- 2: CALLIGRAPHY BRUSH SWEEP


def build_calligraphy_brush_sweep() -> tuple[list[np.ndarray], dict]:
    """42f @ 30fps, loop=False, strips=1, cols=6, rows=32 — fluid 3D brushstroke painting Act I awakening arc."""
    meta = SEQUENCES["calligraphy_brush_sweep"]
    n_frames, cols, rows = meta["frames"], meta["cols"], meta["rows"]
    spline = ArcLengthSpline(PREDATOR_SPLINE_PTS, samples=256, tension=0.5)

    # Ribbon width coordinate u in [0, 1] -> s_w in [-1, +1]
    us = np.linspace(0.0, 1.0, cols + 1)
    sw = (us - 0.5) * 2.0
    # Slight graceful calligraphic brush bow arch across width
    bow = 0.085 * (1.0 - sw * sw)

    frames = []
    for f in range(n_frames):
        u_t = f / float(n_frames - 1)
        # Brush head sweeps rapidly along the exact opening Act I arc (0.00 -> 0.54) while tail trails & tapers cleanly!
        s_head = 0.04 + 0.50 * _ease_expo_out(min(1.0, u_t / 0.78))
        # Tail follows smoothly after u_t > 0.35 so the painted ink stroke gracefully dissolves into the awakening dragon!
        s_tail = 0.00 + 0.36 * _ease_cubic_in_out(max(0.0, (u_t - 0.30) / 0.70))
        if s_head - s_tail < 0.04:
            s_tail = max(0.0, s_head - 0.04)

        ring_pts = np.zeros((rows + 1, cols + 1, 3), dtype=np.float64)
        for j in range(rows + 1):
            vf = j / float(rows)  # 0=tail end -> 1=leading brush tip
            u_arc = s_tail + vf * (s_head - s_tail)
            p_s, t_s, r_s, u_s = spline.sample(u_arc)

            # Expressive Japanese calligraphy brushstroke width profile:
            # Fine feathered tail (vf=0) -> lush broad painterly belly (vf~0.68) -> razor pointed brush tip (vf=1)
            stroke_w = (0.06 + 0.58 * (math.sin(vf * math.pi) ** 0.72) * (0.65 + 0.45 * vf))
            # Dissolve width smoothly down near end of Act I handoff
            fade_w = 1.0 - 0.55 * _ease_cubic_in_out(max(0.0, (u_t - 0.75) / 0.25))
            half_w = max(0.025, stroke_w * fade_w)

            # Graceful calligraphic wrist-twist rolling along the sweeping ink stroke!
            twist = 0.55 * math.sin(u_arc * 6.5 + 0.4) + 0.28 * vf
            ct, st = math.cos(twist), math.sin(twist)
            w_dir = r_s * ct + u_s * st
            n_dir = -r_s * st + u_s * ct

            ring_pts[j] = p_s[None, :] + w_dir[None, :] * (sw * half_w)[:, None] + n_dir[None, :] * (bow * half_w)[:, None]

        frames.append(ring_pts.reshape(-1, 3))

    return frames, meta


# --------------------------------------------------------------------------- Validation, Bake & CLI


def count_degenerate_quads(frame_pts: np.ndarray, cols: int, rows: int, strips: int = 1, eps: float = 1e-8) -> int:
    per = (cols + 1) * (rows + 1)
    degen = 0
    for s in range(strips):
        g = frame_pts[s * per : (s + 1) * per].reshape(rows + 1, cols + 1, 3)
        p00 = g[:-1, :-1]
        p10 = g[:-1, 1:]
        p11 = g[1:, 1:]
        p01 = g[1:, :-1]
        c1 = np.linalg.norm(np.cross(p10 - p00, p11 - p00), axis=-1)
        c2 = np.linalg.norm(np.cross(p11 - p00, p01 - p00), axis=-1)
        degen += int((c1 <= eps).sum() + (c2 <= eps).sum())
    return degen


def _write_json_atomic(path: str, doc: dict, compact: bool = True) -> float:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        if compact:
            json.dump(doc, fh, separators=(",", ":"))
        else:
            json.dump(doc, fh, indent=2)
            fh.write("\n")
    os.replace(tmp, path)
    return os.path.getsize(path) / 1024.0


def bake(names=None, out_dir=DEFAULT_OUT):
    targets = list(names) if names else list(SEQUENCES.keys())
    unknown = [n for n in targets if n not in SEQUENCES]
    if unknown:
        raise ValueError(f"Unknown spline_skin sequence(s): {unknown}")
    os.makedirs(out_dir, exist_ok=True)
    results = []

    for name in targets:
        socket_doc = None
        if name == "leviathan_continuous_body":
            frames, meta, socket_doc = build_leviathan_continuous_body()
            digits = 2  # 0.01 stud precision keeps 60f x 555v comfortably < 560 KB!
        else:
            frames, meta = build_calligraphy_brush_sweep()
            digits = 3

        cols, rows, strips = meta["cols"], meta["rows"], meta["strips"]
        n_verts = strips * (cols + 1) * (rows + 1)
        arr = np.stack(frames, axis=0)
        if not np.all(np.isfinite(arr)):
            raise ValueError(f"{name}: NaN/Inf vertices generated")

        flat = [[round(float(x), digits) for x in fr.reshape(-1)] for fr in frames]
        rounded = np.asarray(flat, dtype=np.float64).reshape(meta["frames"], n_verts, 3)
        degen = sum(count_degenerate_quads(rounded[f], cols, rows, strips) for f in range(meta["frames"]))
        if degen > 0:
            raise ValueError(f"{name}: {degen} degenerate zero-area tris found after rounding")

        step_move = float(np.mean([np.abs(frames[i + 1] - frames[i]).mean() for i in range(len(frames) - 1)]))
        doc = {
            "about": f"{meta['about']} (kit/vfx/spline_skin.py {name}, {meta['frames']}f @ {meta['fps']}fps)",
            "recipe": "spline_skin",
            "args": {
                "name": name,
                "frames": meta["frames"],
                "fps": meta["fps"],
                "loop": meta["loop"],
                "cols": cols,
                "rows": rows,
                "strips": strips,
            },
            "cols": cols,
            "rows": rows,
            "frames": flat,
        }
        out_path = os.path.join(out_dir, f"{name}.json")
        kb = _write_json_atomic(out_path, doc, compact=True)
        entry = {
            "name": name,
            "file": out_path.replace("\\", "/"),
            "frames": meta["frames"],
            "fps": meta["fps"],
            "loop": meta["loop"],
            "strips": strips,
            "cols": cols,
            "rows": rows,
            "verts": n_verts,
            "degenerate_tris": degen,
            "mean_step": round(step_move, 4),
            "kb": round(kb, 1),
        }
        if socket_doc is not None:
            sock_path = os.path.join(out_dir, f"{name}_socket.json")
            sock_kb = _write_json_atomic(sock_path, socket_doc, compact=False)
            entry["socket_file"] = sock_path.replace("\\", "/")
            entry["socket_kb"] = round(sock_kb, 1)
        results.append(entry)

    return {
        "schema": 1,
        "status": "pass",
        "summary": f"spline_skin: baked {len(results)} continuous spline-skinned sequence(s) (0 degenerate tris)",
        "next_action": "Visually inspect multi-frame shaded previews with locked head socket via read_file",
        "sequences": results,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Bake continuous arc-length spline-skinned Parallax VFX sequences")
    ap.add_argument("names", nargs="*", help="Optional subset of sequence names to bake")
    ap.add_argument("--out", default=DEFAULT_OUT, help="Output directory (default: assets/effects/seq)")
    args = ap.parse_args(argv)
    report = bake(names=args.names or None, out_dir=args.out)
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
