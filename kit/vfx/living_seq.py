#!/usr/bin/env python3
"""living_seq.py — Living Vertex-Deforming Mesh Sequence Baker for Parallax VFX v3.3.

Bakes 5 smooth, zero-NaN, zero-degenerate multi-frame vertex-animation `seq` caches into
`assets/effects/seq/<name>.json` (100% compatible with both browser `pov.js` and Roblox
`VfxMesh.luau` EditableMesh `shape: "seq"` playback):

  1. kintsugi_shards_mend    (45f @ 30fps, loop=false, strips=10, cols=6, rows=4)
     Classical ovoid porcelain vessel starts whole, fractures radially into 10 tumbling shards,
     pulls back in brief anticipation, then snaps magnetically back together (`backOut`)!
  2. butterfly_wing_flap     (36f @ 30fps, loop=true,  strips=1,  cols=26, rows=16)
     Sculpted swallowtail butterfly with exact 1:1 planar symmetric UVs matching
     `butterfly_filigree_opal`, hinging around x=0 from +48 deg upstroke to -30 deg downstroke
     with aerodynamic wingtip phase-lag flex and counter-phase lift bob!
  3. ferrofluid_spikes_surge (48f @ 30fps, loop=false, strips=1,  cols=36, rows=14)
     Mirror-flat liquid mercury pool -> capillary ripples -> 13 sharp Rosensweig magnetic cone
     spikes erupting (`backOut`) -> travelling harmonic oscillation -> smooth flat collapse!
  4. jelly_bell_swim         (42f @ 30fps, loop=true,  strips=1,  cols=36, rows=16)
     16-lobe deep-sea jellyfish bell flaring wide then sending a travelling peristaltic
     contraction wave down the bell + phase-lagged whipping 8-lobe ruffled oral skirt!
  5. aurora_curtain_billow   (48f @ 30fps, loop=true,  strips=1,  cols=36, rows=12)
     Tall multi-pleated S-curved polar aurora ribbon billowing in multi-harmonic traveling
     polar-wind waves (1:1 UV aligned with `aurora_shimmer_curtain`)!

Usage:
    python kit/vfx/living_seq.py [--out assets/effects/seq] [name ...]
"""

import argparse
import json
import math
import os
import sys

import numpy as np

DEFAULT_OUT = os.path.join("assets", "effects", "seq")
TAU = math.pi * 2.0


# --------------------------------------------------------------------------- 1:1 Easing Helpers


def _clamp01(t: float) -> float:
    return 0.0 if t <= 0.0 else (1.0 if t >= 1.0 else float(t))


def ease_cubic_in_out(t: float) -> float:
    t = _clamp01(t)
    return 4.0 * t * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def ease_expo_out(t: float) -> float:
    t = _clamp01(t)
    return 1.0 if t >= 1.0 else 1.0 - (2.0 ** (-10.0 * t))


def ease_back_out(t: float, c1: float = 1.70158) -> float:
    t = _clamp01(t)
    c3 = c1 + 1.0
    u = t - 1.0
    return 1.0 + c3 * (u ** 3) + c1 * (u ** 2)


def ease_smooth(t: float) -> float:
    t = _clamp01(t)
    return t * t * (3.0 - 2.0 * t)


def _rot_vec(pts: np.ndarray, ax: tuple[float, float, float], angle: float) -> np.ndarray:
    """Rodrigues rotation of Nx3 points around unit axis `ax` by `angle` radians."""
    if abs(angle) < 1e-8:
        return pts
    kx, ky, kz = ax
    kn = math.sqrt(kx * kx + ky * ky + kz * kz)
    if kn < 1e-8:
        return pts
    k = np.array([kx / kn, ky / kn, kz / kn], dtype=np.float64)
    c, s = math.cos(angle), math.sin(angle)
    cross = np.cross(k[None, :], pts)
    dot = np.sum(pts * k[None, :], axis=-1, keepdims=True)
    return pts * c + cross * s + k[None, :] * (dot * (1.0 - c))


# --------------------------------------------------------------------------- Metadata Table


SEQUENCES = {
    "kintsugi_shards_mend": {
        "frames": 45,
        "fps": 30,
        "loop": False,
        "strips": 10,
        "cols": 6,
        "rows": 4,
        "about": "Classical porcelain ovoid vessel (10 curved ceramic shards) fracturing radially outward, suspending with anticipation, then magnetically snapping back together (backOut lock)",
    },
    "butterfly_wing_flap": {
        "frames": 36,
        "fps": 30,
        "loop": True,
        "strips": 1,
        "cols": 26,
        "rows": 16,
        "about": "Sculpted swallowtail butterfly (1:1 planar UVs matching butterfly_filigree_opal) hinging around x=0 from +48 deg upstroke to -30 deg downstroke with aerodynamic wingtip phase-lag flex",
    },
    "ferrofluid_spikes_surge": {
        "frames": 48,
        "fps": 30,
        "loop": False,
        "strips": 1,
        "cols": 36,
        "rows": 14,
        "about": "Flat liquid mercury pool -> capillary ripples -> 13 sharp Rosensweig magnetic cone spikes erupting (backOut overshoot) -> travelling harmonic oscillation -> smooth flat liquid collapse",
    },
    "jelly_bell_swim": {
        "frames": 42,
        "fps": 30,
        "loop": True,
        "strips": 1,
        "cols": 36,
        "rows": 16,
        "about": "16-lobe deep-sea jellyfish bell flaring wide then sending a travelling peristaltic contraction wave down the bell + phase-lagged whipping 8-lobe ruffled oral skirt",
    },
    "aurora_curtain_billow": {
        "frames": 48,
        "fps": 30,
        "loop": True,
        "strips": 1,
        "cols": 36,
        "rows": 12,
        "about": "Tall multi-pleated S-curved polar aurora ribbon billowing in multi-harmonic traveling polar-wind waves (1:1 aligned with aurora_shimmer_curtain)",
    },
}


# --------------------------------------------------------------------------- 1: KINTSUGI SHARDS MEND


def build_kintsugi_shards_mend() -> tuple[list[np.ndarray], dict]:
    """45f @ 30fps, loop=False, strips=10, cols=6, rows=4."""
    meta = SEQUENCES["kintsugi_shards_mend"]
    n_frames, cols, rows = meta["frames"], meta["cols"], meta["rows"]

    def vase_r(vn: float) -> float:
        # Classical Song/Ming ovoid porcelain silhouette (unit height y = 0..1.16)
        if vn < 0.12:
            t = vn / 0.12
            return 0.21 + 0.03 * math.sin(t * math.pi * 0.5)
        if vn < 0.72:
            t = (vn - 0.12) / 0.60
            return 0.24 + 0.22 * (max(0.0, math.sin(t * math.pi * 0.88)) ** 0.85)
        t = (vn - 0.72) / 0.28
        return 0.28 - 0.105 * math.sin(t * math.pi * 0.78) + 0.06 * (t ** 2.2)

    # 10 seamless interlocking shards across 3 tiers:
    # (a0_deg, a1_deg, v0, v1, dr_max, dy_max, rot_deg, axis_xyz, seed)
    shard_specs = (
        # Lower tier (3 shards)
        (0.0, 120.0, 0.02, 0.35, 0.34, 0.05, 28.0, (0.4, 0.2, 0.9), 11),
        (120.0, 240.0, 0.02, 0.35, 0.38, 0.06, -32.0, (-0.8, 0.3, 0.5), 17),
        (240.0, 360.0, 0.02, 0.35, 0.35, 0.04, 26.0, (0.5, -0.2, -0.8), 23),
        # Mid belly hero tier (4 shards — widest explosion halo)
        (0.0, 90.0, 0.35, 0.72, 0.52, 0.14, 46.0, (-0.5, 0.6, 0.6), 29),
        (90.0, 180.0, 0.35, 0.72, 0.48, 0.18, -42.0, (0.7, 0.4, -0.5), 37),
        (180.0, 270.0, 0.35, 0.72, 0.54, 0.12, 48.0, (0.4, -0.5, 0.7), 41),
        (270.0, 360.0, 0.35, 0.72, 0.49, 0.16, -44.0, (-0.6, -0.4, -0.6), 47),
        # Upper shoulder & flared neck tier (3 shards)
        (0.0, 120.0, 0.72, 0.99, 0.40, 0.28, 38.0, (0.6, 0.5, -0.5), 53),
        (120.0, 240.0, 0.72, 0.99, 0.44, 0.32, -36.0, (-0.5, 0.6, 0.6), 59),
        (240.0, 360.0, 0.72, 0.99, 0.41, 0.26, 34.0, (0.3, -0.7, 0.6), 67),
    )

    h_tot = 1.16
    us = np.linspace(0.0, 1.0, cols + 1)
    vs = np.linspace(0.0, 1.0, rows + 1)
    ug, vg = np.meshgrid(us, vs)  # (rows+1, cols+1)

    # Precompute each shard's intact rest geometry + centroid + outward radial direction
    rest_shards = []
    for a0_d, a1_d, v0, v1, dr_m, dy_m, rot_d, ax, sd in shard_specs:
        a0, a1 = math.radians(a0_d), math.radians(a1_d)
        # Organic kintsugi wave shared continuously across touching edges via deterministic boundary harmonics
        ang = a0 + (a1 - a0) * ug + 0.032 * np.sin(vg * math.pi * 2.0 + a0) * (1.0 - ug) + 0.032 * np.sin(vg * math.pi * 2.0 + a1) * ug
        vn = np.clip(v0 + (v1 - v0) * vg, 0.0, 1.0)
        rr = np.vectorize(vase_r)(vn)
        pts = np.stack([np.cos(ang) * rr, vn * h_tot, np.sin(ang) * rr], axis=-1).reshape(-1, 3)
        centroid = pts.mean(axis=0)
        a_mid = 0.5 * (a0 + a1)
        r_dir = np.array([math.cos(a_mid), 0.0, math.sin(a_mid)], dtype=np.float64)
        rest_shards.append((pts, centroid, r_dir, dr_m, dy_m, math.radians(rot_d), ax, sd))

    frames = []
    for f in range(n_frames):
        # 4-Beat living choreography:
        #   f 0..5:   Intact vessel with subtle pre-fracture internal tremor
        #   f 6..22:  Explosive outward radial shatter (expoOut -> weightless float)
        #   f 23..26: Brief outward anticipation pull (+10%) before magnetic recall
        #   f 27..35: Magnetic snap-back reassembly (backOut lock-in!)
        #   f 36..44: Seamless mended vessel settling gently
        if f <= 5:
            trem = (f / 5.0) ** 2 * 0.018
            disp_k = trem * (1.0 if (f % 2 == 0) else 0.4)
            rot_k = disp_k * 0.4
            hover_phase = 0.0
        elif f <= 22:
            u_t = (f - 5) / 17.0
            disp_k = ease_expo_out(u_t)
            rot_k = ease_cubic_in_out(u_t)
            hover_phase = u_t
        elif f <= 26:
            u_t = (f - 22) / 4.0
            # Anticipation swell outward by +10% right before snapping home!
            disp_k = 1.0 + 0.11 * math.sin(u_t * math.pi * 0.5)
            rot_k = 1.0 + 0.09 * math.sin(u_t * math.pi * 0.5)
            hover_phase = 1.0 + u_t * 0.5
        elif f <= 35:
            u_t = (f - 26) / 9.0
            # Crisp magnetic backOut snap-back to 0.0 (slight inward compression then clean lock!)
            snap = ease_back_out(u_t, c1=1.45)
            disp_k = max(0.0, 1.11 * (1.0 - snap))
            rot_k = max(0.0, 1.09 * (1.0 - snap))
            hover_phase = 1.5 * (1.0 - u_t)
        else:
            u_t = (f - 35) / 9.0
            # Tiny damped settling pulse right at the locked seams
            disp_k = 0.012 * math.exp(-u_t * 4.0) * abs(math.cos(u_t * math.pi * 2.0))
            rot_k = 0.0
            hover_phase = 0.0

        strip_arrs = []
        for idx, (pts, centroid, r_dir, dr_m, dy_m, rot_m, ax, sd) in enumerate(rest_shards):
            local = pts - centroid[None, :]
            # Weightless micro-drift bob while suspended in mid-air
            bob = 0.025 * math.sin(hover_phase * math.pi * 2.0 + sd * 0.4) * min(1.0, disp_k)
            ang = rot_m * rot_k + 0.08 * math.sin(hover_phase * 3.1 + idx) * min(1.0, rot_k)
            rotated = _rot_vec(local, ax, ang)
            shift = r_dir * (dr_m * disp_k) + np.array([0.0, dy_m * disp_k + bob, 0.0])
            strip_arrs.append(rotated + centroid[None, :] + shift[None, :])

        frames.append(np.concatenate(strip_arrs, axis=0))

    return frames, meta


# --------------------------------------------------------------------------- 2: BUTTERFLY WING FLAP


def build_butterfly_wing_flap() -> tuple[list[np.ndarray], dict]:
    """36f @ 30fps, loop=True, strips=1, cols=26, rows=16 (exact 1:1 planar UVs matching butterfly_filigree_opal)."""
    meta = SEQUENCES["butterfly_wing_flap"]
    n_frames, cols, rows = meta["frames"], meta["cols"], meta["rows"]

    # Exact symmetric planar grid aligned 1:1 with butterfly_filigree_opal.png:
    #   u = i / cols in [0, 1] -> x_flat in [-0.74, +0.74] (exact center thorax hinge at i=13, u=0.5!)
    #   v = j / rows in [0, 1] -> z_flat = (0.5 - v) * 1.155 (v=1 front/head -Z, v=0 rear/swallowtail +Z)
    us = np.linspace(0.0, 1.0, cols + 1)
    vs = np.linspace(0.0, 1.0, rows + 1)
    ug, vg = np.meshgrid(us, vs)  # (rows+1, cols+1)

    x_flat = (ug - 0.5) * 1.48
    z_flat = (0.5 - vg) * 1.155
    ax = np.abs(x_flat)
    side = np.sign(x_flat)
    span_half = 0.74
    r_span = np.clip((ax - 0.032) / (span_half - 0.032), 0.0, 1.0)

    # Sculpted subtle 3D thorax/abdomen crown ridge along the center hinge (|x_flat| < 0.05)
    body_z_env = np.clip(1.0 - ((z_flat - 0.03) / 0.28) ** 2, 0.0, 1.0)
    body_ridge = 0.036 * np.exp(-((ax / 0.038) ** 2)) * body_z_env

    # Chord phase lag: rear swallowtail tips (vg near 0) flex slightly behind rigid leading-edge costa (vg near 1)!
    chord_lag = (1.0 - vg) * 0.24

    frames = []
    for f in range(n_frames):
        # Exact periodic loop phase in [0, 2*pi)
        ph = (f / float(n_frames)) * TAU

        # Biological swallowtail wingbeat: +48 deg high upstroke -> -30 deg strong downstroke!
        # Radial wingtip phase-lag (-0.54 rad at outer tip) + trailing-edge chord aero flex!
        local_ph = ph - 0.54 * (r_span ** 1.35) - chord_lag * (r_span ** 1.1)
        deg_flap = 9.0 + 38.0 * np.cos(local_ph) + 4.5 * np.sin(2.0 * local_ph)
        # Smooth hinge transition across thorax body width so center spine stays crisp & unbroken
        hinge_w = np.clip((ax - 0.020) / 0.045, 0.0, 1.0)
        hinge_w = hinge_w * hinge_w * (3.0 - 2.0 * hinge_w)
        rad_flap = np.radians(deg_flap) * hinge_w

        # Natural aerodynamic wing camber arch during downstroke!
        down_vel = np.sin(local_ph)  # positive during downward power stroke
        camber = 0.042 * np.sin(r_span * math.pi) * np.sin(vg * math.pi) * (0.4 + 0.6 * down_vel) * hinge_w

        # Counter-phase vertical lift bob of the entire butterfly body (Newtonian lift on downstroke!)
        body_bob = -0.058 * math.cos(ph - 0.35)

        # Hinge each half around x = ±0.022 thorax shoulder socket
        shoulder = 0.022
        arm = np.maximum(0.0, ax - shoulder)
        x_3d = side * (np.minimum(ax, shoulder) + arm * np.cos(rad_flap))
        y_3d = arm * np.sin(rad_flap) + camber + body_ridge + body_bob
        # Subtle forward wing sweep during downstroke power phase
        z_3d = z_flat - 0.032 * np.sin(local_ph) * (r_span ** 1.4)

        pts = np.stack([x_3d, y_3d, z_3d], axis=-1).reshape(-1, 3)
        frames.append(pts)

    return frames, meta


# --------------------------------------------------------------------------- 3: FERROFLUID SPIKES SURGE


def build_ferrofluid_spikes_surge() -> tuple[list[np.ndarray], dict]:
    """48f @ 30fps, loop=False, strips=1, cols=36, rows=14."""
    meta = SEQUENCES["ferrofluid_spikes_surge"]
    n_frames, cols, rows = meta["frames"], meta["cols"], meta["rows"]

    us = np.linspace(0.0, 1.0, cols + 1)
    vs = np.linspace(0.0, 1.0, rows + 1)
    ug, vg = np.meshgrid(us, vs)  # (rows+1, cols+1)

    ang = ug * TAU
    r_max = 0.74
    # Non-degenerate tiny pole radius (survives 3-decimal JSON rounding cleanly with zero collapsed pole tris!)
    rr = 0.016 + (r_max - 0.016) * (vg ** 1.08)
    x0 = np.cos(ang) * rr
    z0 = np.sin(ang) * rr

    edge_t = np.maximum(0.0, 1.0 - (rr / r_max) ** 2.4)
    base_dome = 0.055 * (edge_t ** 0.52)
    rim_env = edge_t ** 0.36

    # 13 magnetic Rosensweig instability spikes (center + 5 inner ring + 7 outer ring)
    spikes = [(0.0, 0.0, 0.72, 0.145, 0.0, 0)]
    for i in range(5):
        a = i * (TAU / 5.0) + 0.20
        spikes.append((math.cos(a) * 0.275, math.sin(a) * 0.275, 0.50 + 0.04 * math.sin(i * 2.1), 0.115, a, 1))
    for i in range(7):
        a = i * (TAU / 7.0) + 0.52
        spikes.append((math.cos(a) * 0.485, math.sin(a) * 0.485, 0.32 + 0.04 * math.cos(i * 1.9), 0.098, a, 2))

    # Precompute smooth hyperbolic concave-fillet basis for every Rosensweig spike!
    spike_bases = []
    for sx, sz, sh, sig, s_ang, tier in spikes:
        d = np.sqrt((x0 - sx) ** 2 + (z0 - sz) ** 2)
        shape = sh * np.exp(-((d / sig) ** 1.32)) * rim_env
        spike_bases.append((shape, s_ang, tier))

    frames = []
    for f in range(n_frames):
        # 5-Beat living magnetic fluid choreography:
        #   f 0..6:   Mirror-smooth flat liquid mercury pool (subtle surface tension hum)
        #   f 7..11:  Concentric capillary pre-instability ripples
        #   f 12..24: Violent Rosensweig cone eruption (backOut overshoot!)
        #   f 25..38: Travelling harmonic magnetic oscillation around the 13 spikes
        #   f 39..47: Smooth liquid collapse back into flat mercury pool
        if f <= 6:
            cap_amp = 0.008 * (f / 6.0)
            spike_amp = 0.0
            osc_t = 0.0
            pool_scale = 1.0
        elif f <= 11:
            u_t = (f - 6) / 5.0
            cap_amp = 0.036 * math.sin(u_t * math.pi * 0.85)
            spike_amp = 0.06 * (u_t ** 2)
            osc_t = 0.0
            pool_scale = 1.0 - 0.04 * u_t
        elif f <= 24:
            u_t = (f - 11) / 13.0
            cap_amp = 0.022 * (1.0 - u_t)
            # Crisp backOut elastic magnetic overshoot!
            spike_amp = 0.06 + 0.94 * ease_back_out(u_t, c1=1.40)
            osc_t = u_t * 0.5
            # Slight radial liquid contraction as volume rises into towering spikes (volume conservation feel!)
            pool_scale = 0.96 - 0.06 * min(1.0, spike_amp)
        elif f <= 38:
            u_t = (f - 24) / 14.0
            cap_amp = 0.012
            spike_amp = 1.0
            osc_t = 0.5 + u_t * 2.5
            pool_scale = 0.90 + 0.015 * math.sin(osc_t * TAU)
        else:
            u_t = (f - 38) / 9.0
            col = ease_cubic_in_out(u_t)
            spike_amp = 1.0 - col
            cap_amp = 0.024 * math.sin(u_t * math.pi)
            osc_t = 3.0 + u_t * 0.6
            pool_scale = 0.90 + 0.10 * col

        # Concentric capillary liquid wave
        cap_wave = cap_amp * np.cos(rr * 26.0 - f * 0.72) * edge_t

        # Sum 13 Rosensweig spikes with travelling azimuthal magnetic wave during peak hold!
        y_spikes = np.zeros_like(rr)
        for shape, s_ang, tier in spike_bases:
            if tier == 0:
                mod = 1.0 + 0.14 * math.sin(osc_t * TAU * 1.0)
            elif tier == 1:
                mod = 1.0 + 0.22 * math.sin(osc_t * TAU * 1.2 - s_ang * 2.0)
            else:
                mod = 1.0 + 0.26 * math.cos(osc_t * TAU * 1.4 + s_ang * 2.0)
            # Outer rings erupt a hair after center spire for cascading magnetic surge!
            tier_gain = max(0.0, spike_amp * (1.0 if tier == 0 else (0.96 if tier == 1 else 0.92)))
            y_spikes += shape * tier_gain * (1.0 if f < 22 else mod)

        y = np.maximum(0.0, base_dome * (1.0 + 0.45 * min(1.0, spike_amp)) + y_spikes + cap_wave)
        pts = np.stack([x0 * pool_scale, y, z0 * pool_scale], axis=-1).reshape(-1, 3)
        frames.append(pts)

    return frames, meta


# --------------------------------------------------------------------------- 4: JELLY BELL SWIM


def build_jelly_bell_swim() -> tuple[list[np.ndarray], dict]:
    """42f @ 30fps, loop=True, strips=1, cols=36, rows=16."""
    meta = SEQUENCES["jelly_bell_swim"]
    n_frames, cols, rows = meta["frames"], meta["cols"], meta["rows"]

    us = np.linspace(0.0, 1.0, cols + 1)
    vs = np.linspace(0.0, 1.0, rows + 1)
    ug, vg = np.meshgrid(us, vs)  # (rows+1, cols+1)
    ang = ug * TAU

    # Split meridional coordinate v:
    #   v in [0.00..0.62]: 16-lobe translucent scalloped jellyfish bell dome!
    #   v in [0.62..1.00]: cascading 8-lobe ruffled trailing oral-arm skirt curtain!
    bell_v = np.clip(vg / 0.62, 0.0, 1.0)
    skirt_v = np.clip((vg - 0.62) / 0.38, 0.0, 1.0)
    is_skirt = (vg > 0.62).astype(np.float64)

    frames = []
    for f in range(n_frames):
        ph = (f / float(n_frames)) * TAU

        # Swimming propulsion vertical glide (surges upward right as the bell margin squeezes inward!)
        swim_y = 0.13 * math.sin(ph - 1.15)

        # Travelling peristaltic wave propagating down the bell (crown -> margin -> trailing skirt!)
        wave_bell = np.cos(ph - bell_v * 2.55)
        # Intake anticipation flare (+20%) vs jet propulsion squeeze (-22%) strongest near bell margin (bell_v -> 1)!
        pulse_r = 1.0 + 0.22 * (bell_v ** 1.35) * wave_bell
        pulse_y = 1.0 - 0.12 * np.cos(ph)

        # 1. Scalloped 16-lobe dome bell geometry
        theta = 0.05 + bell_v * (math.pi * 0.60)
        base_r = 0.56 * np.sin(theta) * (1.0 - 0.08 * np.maximum(0.0, (bell_v - 0.80) / 0.20) ** 2)
        scallop = (bell_v ** 1.8) * 0.036 * np.cos(16.0 * ang) + np.sin(bell_v * math.pi) * 0.014 * np.cos(8.0 * ang)
        r_bell = np.maximum(0.016, (base_r + scallop) * pulse_r)
        y_bell = (0.14 + 0.48 * np.cos(theta) + (bell_v ** 2.0) * 0.025 * np.cos(16.0 * ang)) * pulse_y

        # 2. Phase-lagged whipping 8-lobe ruffled translucent oral-arm skirt trailing cleanly from the bell margin!
        margin_r = r_bell  # at bell_v == 1.0, exact seamless attachment to margin!
        margin_y = y_bell
        whip_ph = ph - 2.55 - skirt_v * 3.45
        # 8 distinct frilled oral-arm lobes cascading downward & undulating in travelling water drag waves
        oral_lobe = 0.72 + 0.28 * np.cos(8.0 * ang + skirt_v * 1.4 * np.sin(whip_ph))
        r_skirt = np.maximum(
            0.06,
            margin_r * (1.0 - 0.42 * skirt_v) * oral_lobe + 0.085 * skirt_v * np.sin(whip_ph + 0.4 * np.cos(4.0 * ang)),
        )
        # Trailing tentacles stretch slightly during jet thrust & billow upward slightly during intake!
        y_skirt = margin_y - skirt_v * (0.72 + 0.08 * np.cos(whip_ph)) + 0.035 * np.sin(8.0 * ang) * skirt_v

        rr = np.where(is_skirt > 0.5, r_skirt, r_bell)
        yy = np.where(is_skirt > 0.5, y_skirt, y_bell) + swim_y

        # Subtle graceful helical drift sway on lower skirt tips
        sway_a = ang + 0.14 * (skirt_v ** 1.4) * np.sin(ph - 2.2 * skirt_v)
        pts = np.stack([np.cos(sway_a) * rr, yy, np.sin(sway_a) * rr], axis=-1).reshape(-1, 3)
        frames.append(pts)

    return frames, meta


# --------------------------------------------------------------------------- 5: AURORA CURTAIN BILLOW


def build_aurora_curtain_billow() -> tuple[list[np.ndarray], dict]:
    """48f @ 30fps, loop=True, strips=1, cols=36, rows=12 (1:1 UV aligned with aurora_shimmer_curtain)."""
    meta = SEQUENCES["aurora_curtain_billow"]
    n_frames, cols, rows = meta["frames"], meta["cols"], meta["rows"]

    us = np.linspace(0.0, 1.0, cols + 1)
    vs = np.linspace(0.0, 1.0, rows + 1)
    ug, vg = np.meshgrid(us, vs)  # (rows+1, cols+1): u along ribbon, v bottom->top
    s = (ug - 0.5) * 2.0  # -1..1

    frames = []
    for f in range(n_frames):
        ph = (f / float(n_frames)) * TAU

        # Multi-harmonic traveling polar-wind S-pleat waves gliding smoothly along the ribbon!
        # Upper altitudes (vg -> 1) lag in phase and billow more dramatically in the solar wind!
        lag = vg * 0.95
        pleat1 = np.sin(ug * 2.0 * TAU - ph - lag)
        pleat2 = np.cos(ug * 3.0 * TAU + ph - lag * 1.2)
        pleat3 = np.sin(ug * 5.0 * TAU - 2.0 * ph - lag * 0.8)

        # Serpentine soaring ribbon path across X/Z with dramatic living drapery pleats
        x = (
            s * 0.78
            + 0.14 * pleat1 * (0.55 + 0.45 * vg)
            + 0.07 * pleat2 * (0.4 + 0.6 * vg)
        )
        z = (
            0.28 * pleat1
            + 0.16 * pleat2
            + 0.065 * pleat3 * (0.35 + 0.65 * vg)
            + 0.14 * (vg ** 1.5) * np.sin(ug * TAU + ph)
        )

        # Undulating luminous emerald lower hem (vg=0) rising into soaring polar rays (vg=1)
        y_bot = 0.08 + 0.095 * np.sin(ug * 2.0 * TAU - ph) + 0.045 * np.cos(ug * 3.0 * TAU + ph)
        h_local = 1.08 + 0.16 * np.sin(ug * math.pi) + 0.09 * np.sin(ug * 2.0 * TAU - ph + 0.8)
        y = y_bot + vg * h_local

        pts = np.stack([x, y, z], axis=-1).reshape(-1, 3)
        frames.append(pts)

    return frames, meta


# --------------------------------------------------------------------------- Validation, Bake & CLI


BUILDERS = {
    "kintsugi_shards_mend": build_kintsugi_shards_mend,
    "butterfly_wing_flap": build_butterfly_wing_flap,
    "ferrofluid_spikes_surge": build_ferrofluid_spikes_surge,
    "jelly_bell_swim": build_jelly_bell_swim,
    "aurora_curtain_billow": build_aurora_curtain_billow,
}


def count_degenerate_quads(frame_pts: np.ndarray, cols: int, rows: int, strips: int, eps: float = 1e-8) -> int:
    """Count zero-area triangles across all strips in one frame."""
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


def bake(names=None, out_dir=DEFAULT_OUT):
    targets = list(names) if names else list(SEQUENCES.keys())
    unknown = [n for n in targets if n not in BUILDERS]
    if unknown:
        raise ValueError(f"Unknown living_seq name(s): {unknown}")
    os.makedirs(out_dir, exist_ok=True)
    results = []
    for name in targets:
        frames, meta = BUILDERS[name]()
        cols, rows, strips = meta["cols"], meta["rows"], meta["strips"]
        n_verts = strips * (cols + 1) * (rows + 1)
        arr = np.stack(frames, axis=0)  # (F, V, 3)
        if not np.all(np.isfinite(arr)):
            raise ValueError(f"{name}: NaN/Inf vertices generated")
        flat = [[round(float(x), 3) for x in fr.reshape(-1)] for fr in frames]
        rounded_pts = np.asarray(flat, dtype=np.float64).reshape(meta["frames"], n_verts, 3)
        degen = sum(count_degenerate_quads(rounded_pts[f], cols, rows, strips) for f in range(meta["frames"]))
        if degen > 0:
            raise ValueError(f"{name}: {degen} degenerate zero-area triangles found after rounding")

        step_move = float(np.mean([np.abs(frames[i + 1] - frames[i]).mean() for i in range(len(frames) - 1)]))
        wrap_move = float(np.abs(frames[0] - frames[-1]).mean())

        doc = {
            "about": f"{meta['about']} (kit/vfx/living_seq.py {name}, {meta['frames']}f @ {meta['fps']}fps)",
            "recipe": "living_seq",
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
        if strips > 1:
            doc["strips"] = strips

        out_path = os.path.join(out_dir, f"{name}.json")
        tmp_path = out_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(doc, fh, separators=(",", ":"))
        os.replace(tmp_path, out_path)
        kb = os.path.getsize(out_path) / 1024.0
        results.append(
            {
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
                "wrap_step": round(wrap_move, 4),
                "kb": round(kb, 1),
            }
        )
    return {
        "schema": 1,
        "status": "pass",
        "summary": f"living_seq: baked {len(results)} vertex-deforming mesh sequence(s) (0 degenerate tris)",
        "next_action": "Visually inspect multi-frame shaded previews via read_file",
        "sequences": results,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Bake 5 living vertex-deforming Parallax VFX mesh sequences")
    ap.add_argument("names", nargs="*", help="Optional subset of sequence names to bake")
    ap.add_argument("--out", default=DEFAULT_OUT, help="Output directory (default: assets/effects/seq)")
    args = ap.parse_args(argv)
    report = bake(names=args.names or None, out_dir=args.out)
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
