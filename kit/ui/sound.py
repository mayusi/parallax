"""sound.py — Procedural UI Foley Kit Synthesizer for Parallax UI v10 (Pillar F).

Synthesizes tactile, material-authentic 44.1 kHz 16-bit WAV (+ OGG via ffmpeg) UI foley banks
purely in numpy/scipy (zero external sample packs required) across 7 material profiles and 9 UI events:

  Materials (7):
    - brass     : mechanical relay snap, resonant metallic ping, pneumatic valve hiss, deep valve clunk
    - paper     : filtered paper rustle, dry cardstock flick, damped stamp thud, crisp tear noise burst
    - woodblock : crisp wooden hyoshigi clack, hollow modal wood knock, bamboo clapper
    - glass     : harmonic crystalline chime, pure vitric clink, sparkling arpeggio shimmer
    - cathedral : warm cathedral fifth organ/choir chord, forged iron latch clank, stone hall tail
    - optical   : tight damped tactical micro-switch, crisp high-tech phosphor telemetry chirp
    - sim       : bubbly pitch-bent marimba/pop plinks and cheerful pentatonic bloops

  Events (9):
    hover, press, confirm, back, error, open, close, tick, moment

CLI:
    python kit/ui/sound.py <identity> [--material brass|paper|woodblock|glass|cathedral|optical|sim|auto]
        [--identities assets/ui/identities] [--out build/ui/sounds] [--write-identity] [--seed 7]

Python API:
    from sound import synthesize_kit, synth_event, resolve_material, EVENTS, MATERIALS, SAMPLE_RATE
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import time
import wave
from typing import Any

import numpy as np
from scipy import signal

SAMPLE_RATE = 44100

EVENTS = (
    "hover",
    "press",
    "confirm",
    "back",
    "error",
    "open",
    "close",
    "tick",
    "moment",
)

MATERIALS = (
    "brass",
    "paper",
    "woodblock",
    "glass",
    "cathedral",
    "optical",
    "sim",
)

# Relative target peak amplitudes per event (hover/tick subtle, moment rich)
EVENT_PEAK = {
    "hover": 0.42,
    "tick": 0.48,
    "press": 0.76,
    "back": 0.72,
    "close": 0.74,
    "open": 0.78,
    "confirm": 0.86,
    "error": 0.82,
    "moment": 0.92,
}

# Keyword rules for auto-resolving a material from identity metadata or name
_MATERIAL_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("cathedral", ("cathedral", "reliquary", "relic", "gothic", "chapel", "choir", "altar", "stone", "marble", "gold", "medieval", "stained")),
    ("brass", ("brass", "bronze", "copper", "metal", "iron", "steel", "steampunk", "bathysphere", "clockwork", "valve", "gauge", "rivet", "industrial", "mech")),
    ("woodblock", ("woodblock", "wood", "bamboo", "lacquer", "ukiyo", "sumi", "shrine", "temple", "samurai", "hyoshigi", "carved", "timber")),
    ("paper", ("paper", "parchment", "scroll", "washi", "ink", "print", "comic", "manga", "zine", "cardstock", "book", "folio", "newspaper", "cloth", "leather")),
    ("glass", ("glass", "crystal", "ice", "prism", "mirror", "gem", "arcane", "potion", "vial", "frost", "diamond")),
    ("sim", ("sim", "plastic", "toy", "bubble", "bubbly", "cozy", "pop", "arcade", "candy", "cute", "jelly", "casual", "slime", "marimba")),
    ("optical", ("optical", "phosphor", "neon", "tactical", "cyber", "sci", "hud", "radar", "crt", "pixel", "digital", "light", "holo", "synth", "laser")),
)


# --------------------------------------------------------------------------- DSP Building Blocks
def _time_axis(duration: float, sr: int = SAMPLE_RATE) -> np.ndarray:
    n = max(16, int(round(duration * sr)))
    return np.arange(n, dtype=np.float64) / float(sr)


def _ad_env(t: np.ndarray, attack: float, decay: float, power: float = 1.0) -> np.ndarray:
    """Smooth attack-exponential-decay envelope."""
    att = np.clip(t / max(attack, 1e-4), 0.0, 1.0)
    dec = np.exp(-np.maximum(0.0, t - attack) / max(decay, 1e-4))
    env = np.where(t < attack, att, dec)
    if power != 1.0:
        env = np.power(np.clip(env, 0.0, 1.0), power)
    return env


def _butter_filter(
    x: np.ndarray,
    kind: str,
    cutoff: float | tuple[float, float],
    sr: int = SAMPLE_RATE,
    order: int = 3,
) -> np.ndarray:
    """Numerically safe zero-blowup Butterworth filter (lowpass/highpass/bandpass)."""
    nyq = 0.5 * sr
    if isinstance(cutoff, tuple):
        lo = max(20.0, min(nyq * 0.94, float(cutoff[0])))
        hi = max(lo + 40.0, min(nyq * 0.96, float(cutoff[1])))
        wn: Any = [lo / nyq, hi / nyq]
    else:
        wn = max(20.0, min(nyq * 0.95, float(cutoff))) / nyq
    sos = signal.butter(order, wn, btype=kind, output="sos")
    return signal.sosfilt(sos, x)


def _chirp_sine(t: np.ndarray, f0: float, f1: float, tau: float | None = None) -> np.ndarray:
    """Exponential or linear pitch-swept sine oscillator."""
    if tau is not None and tau > 1e-4:
        # Exponential frequency glide f(t) = f1 + (f0 - f1) * exp(-t / tau)
        phase = 2.0 * math.pi * (f1 * t + (f0 - f1) * tau * (1.0 - np.exp(-t / tau)))
    else:
        dur = max(float(t[-1]), 1e-4)
        phase = 2.0 * math.pi * (f0 * t + 0.5 * (f1 - f0) * (t * t) / dur)
    return np.sin(phase)


def _modal_bank(
    t: np.ndarray,
    f0: float,
    ratios: list[float] | tuple[float, ...],
    amps: list[float] | tuple[float, ...],
    decays: list[float] | tuple[float, ...],
    rng: np.random.Generator,
    attack: float = 0.0015,
    detune: float = 0.002,
) -> np.ndarray:
    """Modal resonator bank: sum of decaying sinusoidal partials with micro-detune & phase."""
    out = np.zeros_like(t)
    att = np.clip(t / max(attack, 1e-4), 0.0, 1.0)
    for r, a, d in zip(ratios, amps, decays):
        freq = f0 * r * (1.0 + rng.uniform(-detune, detune))
        if freq >= 0.47 * SAMPLE_RATE:
            continue
        ph = rng.uniform(0.0, 0.35)
        out += a * np.sin(2.0 * math.pi * freq * t + ph) * np.exp(-t / max(d, 1e-4))
    return out * att


def _noise_burst(
    t: np.ndarray,
    rng: np.random.Generator,
    band: tuple[float, float],
    attack: float,
    decay: float,
    sr: int = SAMPLE_RATE,
    order: int = 3,
) -> np.ndarray:
    """Band-limited tactile noise burst."""
    raw = rng.standard_normal(len(t))
    filt = _butter_filter(raw, "bandpass", band, sr=sr, order=order)
    return filt * _ad_env(t, attack, decay)


def _place(buf: np.ndarray, sig: np.ndarray, offset_s: float, gain: float = 1.0, sr: int = SAMPLE_RATE) -> None:
    """Mix `sig * gain` into `buf` starting at `offset_s` seconds."""
    start = max(0, int(round(offset_s * sr)))
    if start >= len(buf):
        return
    n = min(len(sig), len(buf) - start)
    if n > 0:
        buf[start : start + n] += sig[:n] * gain


def _hall_reverb(x: np.ndarray, wet: float = 0.32, rt60: float = 0.45, sr: int = SAMPLE_RATE) -> np.ndarray:
    """Lightweight multi-tap damped hall tail for cathedral/glass spaces (pure numpy)."""
    taps_ms = (13.7, 23.1, 37.3, 53.9, 71.2, 97.4, 131.8, 173.5)
    out = x.copy()
    for i, ms in enumerate(taps_ms):
        d = int(round(ms * 0.001 * sr))
        if d <= 0 or d >= len(x):
            continue
        g = wet * math.exp(-3.0 * (ms * 0.001) / max(rt60, 0.08)) * (0.42 if i % 2 == 0 else -0.34)
        out[d:] += x[:-d] * g
    # Warm low-pass on the reverberant wash
    tail = _butter_filter(out - x, "lowpass", 2800.0, sr=sr, order=2)
    return x + tail


def _finalize(x: np.ndarray, event: str, sr: int = SAMPLE_RATE) -> np.ndarray:
    """Remove DC offset, apply boundary de-click ramps, soft-limit and normalize to event headroom."""
    y = np.asarray(x, dtype=np.float64)
    if y.size == 0:
        return np.zeros(256, dtype=np.float64)
    y = y - float(np.mean(y))
    # Gentle subsonic high-pass to eliminate DC thumps
    if y.size > 64:
        y = _butter_filter(y, "highpass", 28.0, sr=sr, order=2)
    # Soft saturation for musical warmth before peak normalization
    peak = float(np.max(np.abs(y)))
    if peak < 1e-8:
        # Fallback safety: never produce dead silence
        t = _time_axis(0.06, sr)
        y = np.sin(2.0 * math.pi * 660.0 * t) * _ad_env(t, 0.002, 0.02)
        peak = float(np.max(np.abs(y)))
    y = np.tanh((y / peak) * 1.18) / math.tanh(1.18)
    target = EVENT_PEAK.get(event, 0.80)
    y *= target / max(float(np.max(np.abs(y))), 1e-8)
    # De-click fade-in (1.5 ms) and fade-out (6 ms)
    fin = min(len(y) // 4, max(8, int(0.0015 * sr)))
    fout = min(len(y) // 3, max(16, int(0.006 * sr)))
    y[:fin] *= np.linspace(0.0, 1.0, fin)
    y[-fout:] *= np.linspace(1.0, 0.0, fout)
    return np.clip(y, -0.99, 0.99)


# --------------------------------------------------------------------------- 7 Material Synthesizers
def _synth_brass(event: str, rng: np.random.Generator, sr: int) -> np.ndarray:
    """Mechanical relay snap, resonant metallic ping, pneumatic valve hiss, deep valve clunk."""
    brass_ratios = (1.0, 1.58, 2.31, 3.14, 4.18)
    if event == "hover":
        t = _time_axis(0.07, sr)
        click = _noise_burst(t, rng, (1800, 4200), 0.0006, 0.004, sr) * 0.45
        ping = _modal_bank(t, 640.0, brass_ratios[:4], (0.55, 0.35, 0.20, 0.10), (0.025, 0.018, 0.012, 0.008), rng)
        return click + ping
    if event == "tick":
        t = _time_axis(0.055, sr)
        snap = _noise_burst(t, rng, (1400, 3800), 0.0005, 0.0035, sr) * 0.65
        ratchet = _modal_bank(t, 820.0, (1.0, 1.62, 2.45), (0.5, 0.3, 0.15), (0.015, 0.010, 0.007), rng)
        return snap + ratchet
    if event == "press":
        t = _time_axis(0.14, sr)
        buf = np.zeros_like(t)
        # Mechanical relay double-snap + low brass valve seat
        t1 = _time_axis(0.08, sr)
        clunk = _chirp_sine(t1, 185.0, 74.0, 0.018) * _ad_env(t1, 0.001, 0.024) * 0.85
        relay = _noise_burst(t1, rng, (1600, 4600), 0.0005, 0.005, sr) * 0.70
        ring = _modal_bank(t1, 520.0, brass_ratios, (0.45, 0.30, 0.22, 0.14, 0.08), (0.04, 0.03, 0.022, 0.015, 0.010), rng)
        _place(buf, clunk + relay + ring, 0.0, 1.0, sr)
        t2 = _time_axis(0.04, sr)
        release = _noise_burst(t2, rng, (2200, 5200), 0.0005, 0.004, sr) * 0.42
        _place(buf, release, 0.022, 1.0, sr)
        return buf
    if event == "confirm":
        t = _time_axis(0.34, sr)
        buf = np.zeros_like(t)
        # Relay latch + warm brass bell fifth (440 Hz -> 660 Hz)
        t_snap = _time_axis(0.05, sr)
        _place(buf, _noise_burst(t_snap, rng, (1500, 4400), 0.0006, 0.005, sr), 0.0, 0.55, sr)
        _place(buf, _chirp_sine(t_snap, 160.0, 68.0, 0.015) * _ad_env(t_snap, 0.001, 0.020), 0.0, 0.55, sr)
        t_b = _time_axis(0.30, sr)
        b1 = _modal_bank(t_b, 440.0, brass_ratios, (0.7, 0.42, 0.24, 0.14, 0.07), (0.14, 0.10, 0.07, 0.05, 0.03), rng)
        b2 = _modal_bank(t_b, 659.25, brass_ratios, (0.65, 0.36, 0.20, 0.11, 0.05), (0.17, 0.12, 0.08, 0.05, 0.03), rng)
        _place(buf, b1, 0.004, 0.75, sr)
        _place(buf, b2, 0.055, 0.85, sr)
        return buf
    if event == "back":
        t = _time_axis(0.20, sr)
        buf = np.zeros_like(t)
        t_s = _time_axis(0.16, sr)
        valve = _chirp_sine(t_s, 145.0, 56.0, 0.022) * _ad_env(t_s, 0.001, 0.042) * 0.90
        ping = _modal_bank(t_s, 360.0, brass_ratios[:4], (0.5, 0.3, 0.18, 0.09), (0.06, 0.04, 0.025, 0.015), rng)
        hiss = _noise_burst(t_s, rng, (2200, 5800), 0.008, 0.040, sr) * 0.28
        _place(buf, valve + ping, 0.0, 1.0, sr)
        _place(buf, hiss, 0.015, 0.8, sr)
        return buf
    if event == "error":
        t = _time_axis(0.28, sr)
        buf = np.zeros_like(t)
        # Jammed mechanical solenoid double-clunk + dissonant brass buzz
        for off in (0.0, 0.095):
            ts = _time_axis(0.12, sr)
            buzz = (_modal_bank(ts, 210.0, (1.0, 1.414, 2.12, 3.03), (0.65, 0.55, 0.35, 0.2), (0.05, 0.04, 0.03, 0.02), rng)
                    + _noise_burst(ts, rng, (900, 2800), 0.001, 0.012, sr) * 0.5)
            _place(buf, buzz, off, 0.85, sr)
        return buf
    if event == "open":
        t = _time_axis(0.32, sr)
        buf = np.zeros_like(t)
        # Latch release + pneumatic pressure hiss + rising brass resonance
        t_h = _time_axis(0.26, sr)
        hiss = _noise_burst(t_h, rng, (2600, 6800), 0.022, 0.075, sr) * 0.45
        latch = _modal_bank(t_h, 490.0, brass_ratios[:4], (0.55, 0.35, 0.22, 0.12), (0.055, 0.04, 0.025, 0.015), rng)
        thump = _chirp_sine(t_h, 130.0, 72.0, 0.020) * _ad_env(t_h, 0.001, 0.035) * 0.65
        _place(buf, latch + thump, 0.0, 0.9, sr)
        _place(buf, hiss, 0.025, 1.0, sr)
        return buf
    if event == "close":
        t = _time_axis(0.26, sr)
        buf = np.zeros_like(t)
        t_h = _time_axis(0.18, sr)
        # Pressure vent into heavy valve seal clunk
        hiss = _noise_burst(t_h, rng, (2000, 5200), 0.006, 0.042, sr) * 0.42
        clunk = _chirp_sine(t_h, 155.0, 52.0, 0.024) * _ad_env(t_h, 0.001, 0.048) * 0.95
        seal = _modal_bank(t_h, 310.0, brass_ratios[:4], (0.5, 0.3, 0.16, 0.08), (0.06, 0.04, 0.025, 0.015), rng)
        _place(buf, hiss, 0.0, 0.8, sr)
        _place(buf, clunk + seal, 0.048, 1.0, sr)
        return buf
    # moment
    t = _time_axis(0.68, sr)
    buf = np.zeros_like(t)
    t_b = _time_axis(0.62, sr)
    thump = _chirp_sine(t_b, 140.0, 48.0, 0.035) * _ad_env(t_b, 0.002, 0.09) * 0.70
    b1 = _modal_bank(t_b, 293.66, brass_ratios, (0.70, 0.45, 0.28, 0.16, 0.09), (0.28, 0.21, 0.15, 0.10, 0.07), rng)
    b2 = _modal_bank(t_b, 440.00, brass_ratios, (0.65, 0.40, 0.24, 0.14, 0.08), (0.30, 0.22, 0.16, 0.10, 0.07), rng)
    b3 = _modal_bank(t_b, 587.33, brass_ratios, (0.55, 0.32, 0.18, 0.10, 0.05), (0.34, 0.24, 0.17, 0.11, 0.07), rng)
    hiss = _noise_burst(t_b, rng, (3000, 7200), 0.015, 0.09, sr) * 0.22
    _place(buf, thump + b1, 0.0, 0.9, sr)
    _place(buf, b2, 0.045, 0.85, sr)
    _place(buf, b3 + hiss, 0.095, 0.80, sr)
    return buf


def _synth_paper(event: str, rng: np.random.Generator, sr: int) -> np.ndarray:
    """Filtered paper rustle, dry cardstock flick, damped stamp thud, crisp tear noise burst."""
    if event == "hover":
        t = _time_axis(0.055, sr)
        rustle = _noise_burst(t, rng, (2400, 7200), 0.004, 0.014, sr) * 0.85
        edge = _noise_burst(t, rng, (5000, 10500), 0.001, 0.007, sr) * 0.45
        return rustle + edge
    if event == "tick":
        t = _time_axis(0.040, sr)
        # Crisp index-card tab flick
        flick = _noise_burst(t, rng, (3200, 8800), 0.0008, 0.006, sr) * 0.9
        body = _noise_burst(t, rng, (900, 2200), 0.0005, 0.005, sr) * 0.45
        return flick + body
    if event == "press":
        t = _time_axis(0.11, sr)
        # Cardstock snap + dry finger tap
        tap = _chirp_sine(t, 210.0, 95.0, 0.010) * _ad_env(t, 0.001, 0.014) * 0.60
        snap = _noise_burst(t, rng, (2100, 6800), 0.001, 0.016, sr) * 0.85
        crisp = _noise_burst(t, rng, (5200, 11000), 0.0008, 0.008, sr) * 0.55
        return tap + snap + crisp
    if event == "confirm":
        t = _time_axis(0.22, sr)
        buf = np.zeros_like(t)
        # Heavy damped ink/wax stamp thud + dry paper slap
        ts = _time_axis(0.18, sr)
        thud = _chirp_sine(ts, 145.0, 52.0, 0.016) * _ad_env(ts, 0.0015, 0.036) * 0.95
        slap = _noise_burst(ts, rng, (1400, 5400), 0.001, 0.018, sr) * 0.72
        settle = _noise_burst(ts, rng, (3200, 7800), 0.010, 0.032, sr) * 0.35
        _place(buf, thud + slap, 0.0, 1.0, sr)
        _place(buf, settle, 0.025, 0.8, sr)
        return buf
    if event == "back":
        t = _time_axis(0.18, sr)
        # Page flip back (two-band rustle swoosh)
        hi = _noise_burst(t, rng, (3000, 8200), 0.012, 0.038, sr) * 0.70
        mid = _noise_burst(t, rng, (1100, 2900), 0.022, 0.048, sr) * 0.65
        return hi + mid
    if event == "error":
        t = _time_axis(0.24, sr)
        buf = np.zeros_like(t)
        # Dry crumpled paper scrunch / double rip
        for off, band in ((0.0, (1800, 6200)), (0.075, (2400, 7600))):
            ts = _time_axis(0.12, sr)
            crinkle = _noise_burst(ts, rng, band, 0.002, 0.024, sr)
            # Micro-stutter amplitude modulation simulates stiff fiber crinkling
            mod = 0.55 + 0.45 * np.abs(np.sin(2.0 * math.pi * 68.0 * ts))
            _place(buf, crinkle * mod, off, 0.9, sr)
        return buf
    if event == "open":
        t = _time_axis(0.28, sr)
        buf = np.zeros_like(t)
        # Unfolding heavy parchment/map sheet
        t1 = _time_axis(0.22, sr)
        swoosh = _noise_burst(t1, rng, (1500, 4800), 0.035, 0.068, sr) * 0.80
        flutter = _noise_burst(t1, rng, (4200, 9600), 0.045, 0.055, sr) * 0.50
        _place(buf, swoosh + flutter, 0.0, 1.0, sr)
        return buf
    if event == "close":
        t = _time_axis(0.20, sr)
        buf = np.zeros_like(t)
        t1 = _time_axis(0.14, sr)
        _place(buf, _noise_burst(t1, rng, (2200, 6600), 0.008, 0.028, sr), 0.0, 0.65, sr)
        t2 = _time_axis(0.12, sr)
        shut = _chirp_sine(t2, 130.0, 58.0, 0.015) * _ad_env(t2, 0.001, 0.030) * 0.85
        clap = _noise_burst(t2, rng, (1200, 4400), 0.001, 0.016, sr) * 0.70
        _place(buf, shut + clap, 0.042, 1.0, sr)
        return buf
    # moment: crisp paper tear burst + dramatic heavy seal stamp
    t = _time_axis(0.42, sr)
    buf = np.zeros_like(t)
    t_tear = _time_axis(0.22, sr)
    tear = _noise_burst(t_tear, rng, (2600, 9400), 0.008, 0.065, sr)
    tear *= 0.6 + 0.4 * np.sin(2.0 * math.pi * 92.0 * t_tear) ** 2
    _place(buf, tear, 0.0, 0.85, sr)
    t_st = _time_axis(0.24, sr)
    stamp = _chirp_sine(t_st, 155.0, 44.0, 0.022) * _ad_env(t_st, 0.001, 0.055) * 1.0
    slap = _noise_burst(t_st, rng, (1400, 5800), 0.001, 0.024, sr) * 0.75
    _place(buf, stamp + slap, 0.14, 1.0, sr)
    return buf


def _synth_woodblock(event: str, rng: np.random.Generator, sr: int) -> np.ndarray:
    """Crisp wooden hyoshigi clack, hollow modal bar knock, dry lacquer tap."""
    # Classic rectangular wooden bar / hyoshigi modal frequency ratios
    wood_ratios = (1.0, 2.756, 5.404)

    def clack(freq: float, dur: float = 0.09, decay: float = 0.022) -> np.ndarray:
        t = _time_axis(dur, sr)
        modes = _modal_bank(
            t, freq, wood_ratios,
            (0.85, 0.42, 0.14),
            (decay, decay * 0.55, decay * 0.28),
            rng, attack=0.0008, detune=0.004,
        )
        mallet = _noise_burst(t, rng, (1200, 4200), 0.0004, 0.0032, sr) * 0.55
        cavity = np.sin(2.0 * math.pi * (freq * 0.5) * t) * _ad_env(t, 0.001, decay * 0.75) * 0.22
        return modes + mallet + cavity

    if event == "hover":
        return clack(1120.0, 0.06, 0.013)
    if event == "tick":
        return clack(1380.0, 0.045, 0.009)
    if event == "press":
        return clack(880.0, 0.095, 0.024)
    if event == "confirm":
        t = _time_axis(0.24, sr)
        buf = np.zeros_like(t)
        # Double hyoshigi clack rising fifth
        _place(buf, clack(784.0, 0.10, 0.024), 0.0, 0.82, sr)
        _place(buf, clack(1174.7, 0.13, 0.032), 0.068, 1.0, sr)
        return buf
    if event == "back":
        t = _time_axis(0.20, sr)
        buf = np.zeros_like(t)
        _place(buf, clack(698.5, 0.09, 0.022), 0.0, 0.85, sr)
        _place(buf, clack(493.9, 0.11, 0.026), 0.062, 0.90, sr)
        return buf
    if event == "error":
        t = _time_axis(0.22, sr)
        buf = np.zeros_like(t)
        # Dull muted double wood knock
        for off, f in ((0.0, 340.0), (0.072, 310.0)):
            _place(buf, clack(f, 0.09, 0.016), off, 0.9, sr)
        return buf
    if event == "open":
        t = _time_axis(0.24, sr)
        buf = np.zeros_like(t)
        # Quick 3-bead wooden latch cascade
        for off, f, g in ((0.0, 620.0, 0.65), (0.042, 830.0, 0.80), (0.084, 1080.0, 0.95)):
            _place(buf, clack(f, 0.09, 0.020), off, g, sr)
        return buf
    if event == "close":
        t = _time_axis(0.20, sr)
        buf = np.zeros_like(t)
        _place(buf, clack(760.0, 0.08, 0.018), 0.0, 0.72, sr)
        t_lid = _time_axis(0.12, sr)
        thock = _chirp_sine(t_lid, 240.0, 115.0, 0.014) * _ad_env(t_lid, 0.001, 0.028) * 0.85
        _place(buf, thock + clack(460.0, 0.12, 0.024) * 0.75, 0.045, 1.0, sr)
        return buf
    # moment: Kabuki hyoshigi double strike + deep taiko-wood body bloom
    t = _time_axis(0.52, sr)
    buf = np.zeros_like(t)
    _place(buf, clack(932.3, 0.14, 0.032), 0.0, 0.90, sr)
    _place(buf, clack(1244.5, 0.18, 0.042), 0.105, 1.0, sr)
    t_tk = _time_axis(0.38, sr)
    taiko = _chirp_sine(t_tk, 138.0, 64.0, 0.032) * _ad_env(t_tk, 0.002, 0.11) * 0.80
    _place(buf, taiko, 0.105, 0.85, sr)
    return buf


def _synth_glass(event: str, rng: np.random.Generator, sr: int) -> np.ndarray:
    """Harmonic crystalline chime, vitric ping, sparkling high-frequency arpeggio."""
    glass_ratios = (1.0, 2.002, 2.996, 4.04, 5.42)

    def chime(freq: float, dur: float, decay: float) -> np.ndarray:
        t = _time_axis(dur, sr)
        body = _modal_bank(
            t, freq, glass_ratios,
            (0.75, 0.45, 0.25, 0.15, 0.09),
            (decay, decay * 0.82, decay * 0.62, decay * 0.45, decay * 0.30),
            rng, attack=0.0012, detune=0.0015,
        )
        tink = _noise_burst(t, rng, (4800, 12000), 0.0004, 0.003, sr) * 0.25
        return body + tink

    if event == "hover":
        return chime(2637.0, 0.11, 0.038)
    if event == "tick":
        return chime(3136.0, 0.075, 0.022)
    if event == "press":
        return chime(2093.0, 0.16, 0.055)
    if event == "confirm":
        t = _time_axis(0.46, sr)
        buf = np.zeros_like(t)
        for off, f, g in ((0.0, 1568.0, 0.72), (0.032, 1975.5, 0.80), (0.064, 2349.3, 0.92), (0.098, 3136.0, 0.70)):
            _place(buf, chime(f, 0.34, 0.12), off, g, sr)
        return _hall_reverb(buf, wet=0.22, rt60=0.35, sr=sr)
    if event == "back":
        t = _time_axis(0.28, sr)
        buf = np.zeros_like(t)
        _place(buf, chime(2217.5, 0.16, 0.055), 0.0, 0.85, sr)
        _place(buf, chime(1661.2, 0.19, 0.068), 0.055, 0.90, sr)
        return buf
    if event == "error":
        t = _time_axis(0.26, sr)
        buf = np.zeros_like(t)
        # Sharp crystalline micro-fracture dissonance
        _place(buf, chime(2489.0, 0.18, 0.045) + chime(2637.0, 0.18, 0.045), 0.0, 0.85, sr)
        t_c = _time_axis(0.08, sr)
        _place(buf, _noise_burst(t_c, rng, (5500, 13500), 0.0005, 0.008, sr), 0.004, 0.75, sr)
        _place(buf, _noise_burst(t_c, rng, (6200, 14000), 0.0005, 0.006, sr), 0.045, 0.55, sr)
        return buf
    if event == "open":
        t = _time_axis(0.36, sr)
        buf = np.zeros_like(t)
        for i, f in enumerate((1318.5, 1760.0, 2217.5, 2637.0)):
            _place(buf, chime(f, 0.24, 0.085), i * 0.032, 0.65 + 0.08 * i, sr)
        return _hall_reverb(buf, wet=0.20, rt60=0.30, sr=sr)
    if event == "close":
        t = _time_axis(0.30, sr)
        buf = np.zeros_like(t)
        for i, f in enumerate((2349.3, 1760.0, 1396.9)):
            _place(buf, chime(f, 0.20, 0.065), i * 0.034, 0.82 - 0.10 * i, sr)
        return buf
    # moment: radiant multi-octave crystal chandelier chord
    t = _time_axis(0.76, sr)
    buf = np.zeros_like(t)
    notes = ((0.0, 1568.0, 0.75), (0.025, 2093.0, 0.80), (0.055, 2637.0, 0.85), (0.085, 3136.0, 0.78), (0.12, 3951.1, 0.62))
    for off, f, g in notes:
        _place(buf, chime(f, 0.60, 0.22), off, g, sr)
    return _hall_reverb(buf, wet=0.34, rt60=0.50, sr=sr)


def _synth_cathedral(event: str, rng: np.random.Generator, sr: int) -> np.ndarray:
    """Warm cathedral fifth chord, forged iron latch clank, reverberant stone hall."""
    def organ_voice(freq: float, dur: float, attack: float = 0.025, decay: float = 0.22) -> np.ndarray:
        t = _time_axis(dur, sr)
        # Warm principal organ pipes (octave + soft fifth + warm low-pass)
        sig = (
            0.70 * np.sin(2.0 * math.pi * freq * t)
            + 0.34 * np.sin(2.0 * math.pi * (freq * 2.0) * t + 0.2)
            + 0.16 * np.sin(2.0 * math.pi * (freq * 3.0) * t + 0.5)
            + 0.08 * np.sin(2.0 * math.pi * (freq * 4.0) * t + 0.9)
        )
        sig *= _ad_env(t, attack, decay)
        return _butter_filter(sig, "lowpass", 1800.0, sr=sr, order=2)

    def iron_latch(dur: float = 0.14) -> np.ndarray:
        t = _time_axis(dur, sr)
        body = _chirp_sine(t, 195.0, 82.0, 0.018) * _ad_env(t, 0.001, 0.032) * 0.75
        clank = _modal_bank(t, 460.0, (1.0, 1.71, 2.53), (0.45, 0.25, 0.12), (0.038, 0.024, 0.015), rng)
        return _butter_filter(body + clank, "lowpass", 2200.0, sr=sr, order=2)

    if event == "hover":
        return _hall_reverb(organ_voice(293.66, 0.14, 0.008, 0.042), wet=0.25, rt60=0.25, sr=sr)
    if event == "tick":
        t = _time_axis(0.09, sr)
        esc = _modal_bank(t, 392.0, (1.0, 1.5, 2.0), (0.65, 0.30, 0.12), (0.022, 0.016, 0.010), rng)
        return _hall_reverb(esc, wet=0.22, rt60=0.20, sr=sr)
    if event == "press":
        return _hall_reverb(iron_latch(0.18), wet=0.28, rt60=0.28, sr=sr)
    if event == "confirm":
        t = _time_axis(0.54, sr)
        buf = np.zeros_like(t)
        # Iron clasp + warm D-major/fifth cathedral chord
        _place(buf, iron_latch(0.14), 0.0, 0.45, sr)
        for f, g, off in ((146.83, 0.72, 0.0), (220.0, 0.65, 0.012), (293.66, 0.58, 0.024), (369.99, 0.36, 0.038)):
            _place(buf, organ_voice(f, 0.48, 0.018, 0.18), off, g, sr)
        return _hall_reverb(buf, wet=0.40, rt60=0.52, sr=sr)
    if event == "back":
        t = _time_axis(0.32, sr)
        buf = np.zeros_like(t)
        _place(buf, organ_voice(220.0, 0.18, 0.008, 0.075), 0.0, 0.80, sr)
        _place(buf, organ_voice(146.83, 0.24, 0.010, 0.10), 0.055, 0.90, sr)
        return _hall_reverb(buf, wet=0.35, rt60=0.40, sr=sr)
    if event == "error":
        t = _time_axis(0.36, sr)
        buf = np.zeros_like(t)
        # Solemn low minor-second toll
        _place(buf, organ_voice(130.81, 0.32, 0.008, 0.12), 0.0, 0.85, sr)
        _place(buf, organ_voice(138.59, 0.32, 0.008, 0.12), 0.0, 0.80, sr)
        _place(buf, iron_latch(0.12), 0.0, 0.45, sr)
        return _hall_reverb(buf, wet=0.32, rt60=0.38, sr=sr)
    if event == "open":
        t = _time_axis(0.46, sr)
        buf = np.zeros_like(t)
        _place(buf, iron_latch(0.15), 0.0, 0.65, sr)
        _place(buf, organ_voice(146.83, 0.40, 0.040, 0.16), 0.02, 0.70, sr)
        _place(buf, organ_voice(220.00, 0.38, 0.050, 0.16), 0.04, 0.65, sr)
        return _hall_reverb(buf, wet=0.42, rt60=0.50, sr=sr)
    if event == "close":
        t = _time_axis(0.34, sr)
        buf = np.zeros_like(t)
        t_th = _time_axis(0.24, sr)
        stone = _chirp_sine(t_th, 115.0, 44.0, 0.030) * _ad_env(t_th, 0.002, 0.065) * 0.90
        _place(buf, stone + iron_latch(0.24) * 0.65, 0.0, 1.0, sr)
        _place(buf, organ_voice(146.83, 0.24, 0.008, 0.085), 0.02, 0.50, sr)
        return _hall_reverb(buf, wet=0.38, rt60=0.42, sr=sr)
    # moment: majestic grand cathedral fifth bloom
    t = _time_axis(0.86, sr)
    buf = np.zeros_like(t)
    chord = ((73.42, 0.60, 0.0), (146.83, 0.78, 0.0), (220.00, 0.72, 0.015), (293.66, 0.62, 0.030), (369.99, 0.44, 0.050), (440.00, 0.38, 0.070))
    for f, g, off in chord:
        _place(buf, organ_voice(f, 0.78, 0.032, 0.30), off, g, sr)
    return _hall_reverb(buf, wet=0.48, rt60=0.68, sr=sr)


def _synth_optical(event: str, rng: np.random.Generator, sr: int) -> np.ndarray:
    """Tight damped tactical micro-switch, subtle high-tech phosphor chirp."""
    def micro_switch(dur: float = 0.035) -> np.ndarray:
        t = _time_axis(dur, sr)
        snap = _noise_burst(t, rng, (2400, 7600), 0.0003, 0.0022, sr) * 0.85
        thip = _chirp_sine(t, 1900.0, 820.0, 0.003) * _ad_env(t, 0.0003, 0.004) * 0.65
        return snap + thip

    if event == "hover":
        t = _time_axis(0.036, sr)
        chirp = _chirp_sine(t, 1950.0, 2380.0, 0.012) * _ad_env(t, 0.0008, 0.009) * 0.75
        return chirp + micro_switch(0.036) * 0.30
    if event == "tick":
        t = _time_axis(0.028, sr)
        pip = np.sin(2.0 * math.pi * 3100.0 * t) * _ad_env(t, 0.0005, 0.0045) * 0.70
        return pip + micro_switch(0.028) * 0.55
    if event == "press":
        t = _time_axis(0.075, sr)
        buf = np.zeros_like(t)
        _place(buf, micro_switch(0.035), 0.0, 1.0, sr)
        _place(buf, micro_switch(0.030), 0.014, 0.52, sr)
        t_p = _time_axis(0.055, sr)
        lock = _chirp_sine(t_p, 1480.0, 1820.0, 0.014) * _ad_env(t_p, 0.001, 0.014) * 0.45
        _place(buf, lock, 0.004, 1.0, sr)
        return buf
    if event == "confirm":
        t = _time_axis(0.18, sr)
        buf = np.zeros_like(t)
        _place(buf, micro_switch(0.030), 0.0, 0.70, sr)
        t1 = _time_axis(0.07, sr)
        p1 = _chirp_sine(t1, 1420.0, 2130.0, 0.018) * _ad_env(t1, 0.001, 0.018)
        t2 = _time_axis(0.10, sr)
        p2 = _chirp_sine(t2, 2130.0, 2840.0, 0.022) * _ad_env(t2, 0.001, 0.030)
        _place(buf, p1, 0.005, 0.78, sr)
        _place(buf, p2, 0.052, 0.92, sr)
        return buf
    if event == "back":
        t = _time_axis(0.12, sr)
        sw = _chirp_sine(t, 1980.0, 940.0, 0.028) * _ad_env(t, 0.001, 0.032) * 0.85
        return sw + micro_switch(0.12) * 0.45
    if event == "error":
        t = _time_axis(0.22, sr)
        buf = np.zeros_like(t)
        # Dual crisp digital deny pulse
        for off in (0.0, 0.082):
            ts = _time_axis(0.065, sr)
            sq = np.tanh(3.2 * np.sin(2.0 * math.pi * 460.0 * ts))
            sq = _butter_filter(sq, "bandpass", (320, 2200), sr=sr, order=2)
            _place(buf, sq * _ad_env(ts, 0.001, 0.022), off, 0.90, sr)
        return buf
    if event == "open":
        t = _time_axis(0.22, sr)
        sweep = _chirp_sine(t, 680.0, 2560.0, 0.055) * _ad_env(t, 0.004, 0.062) * 0.75
        phosphor = _noise_burst(t, rng, (2800, 6400), 0.008, 0.045, sr) * 0.25
        return sweep + phosphor + micro_switch(0.22) * 0.40
    if event == "close":
        t = _time_axis(0.18, sr)
        sweep = _chirp_sine(t, 2240.0, 560.0, 0.045) * _ad_env(t, 0.002, 0.048) * 0.80
        return sweep + micro_switch(0.18) * 0.35
    # moment: phosphor telemetry lock harmonic chord
    t = _time_axis(0.42, sr)
    buf = np.zeros_like(t)
    _place(buf, micro_switch(0.035), 0.0, 0.65, sr)
    for off, f0, f1 in ((0.0, 1100.0, 1650.0), (0.045, 1650.0, 2200.0), (0.095, 2200.0, 3300.0)):
        ts = _time_axis(0.26, sr)
        sig = _chirp_sine(ts, f0, f1, 0.030) * _ad_env(ts, 0.0015, 0.085)
        _place(buf, sig, off, 0.72, sr)
    return buf


def _synth_sim(event: str, rng: np.random.Generator, sr: int) -> np.ndarray:
    """Bubbly pitched marimba/pop plinks and cheerful pentatonic bloops."""
    def pop_plink(f0: float, f1: float, dur: float = 0.11, decay: float = 0.032) -> np.ndarray:
        t = _time_axis(dur, sr)
        # Classic upward bubble pop glide + warm marimba 4x overtone
        fund = _chirp_sine(t, f0, f1, 0.014) * _ad_env(t, 0.0015, decay)
        marimba_ov = np.sin(2.0 * math.pi * (f1 * 3.98) * t) * _ad_env(t, 0.001, decay * 0.28) * 0.22
        return fund + marimba_ov

    if event == "hover":
        return pop_plink(523.25, 783.99, 0.075, 0.018)
    if event == "tick":
        return pop_plink(880.0, 1244.5, 0.052, 0.012)
    if event == "press":
        return pop_plink(493.88, 698.46, 0.11, 0.030)
    if event == "confirm":
        t = _time_axis(0.32, sr)
        buf = np.zeros_like(t)
        # Cheerful C-major pentatonic bubble arpeggio
        for off, f0, f1, g in (
            (0.0, 440.0, 523.25, 0.75),
            (0.048, 523.25, 659.25, 0.82),
            (0.096, 659.25, 783.99, 0.88),
            (0.144, 783.99, 1046.5, 0.95),
        ):
            _place(buf, pop_plink(f0, f1, 0.15, 0.045), off, g, sr)
        return buf
    if event == "back":
        t = _time_axis(0.18, sr)
        buf = np.zeros_like(t)
        _place(buf, pop_plink(698.46, 523.25, 0.10, 0.026), 0.0, 0.85, sr)
        _place(buf, pop_plink(523.25, 392.00, 0.12, 0.032), 0.048, 0.88, sr)
        return buf
    if event == "error":
        t = _time_axis(0.24, sr)
        buf = np.zeros_like(t)
        # Playful wobbly low bwoop-bwoop
        _place(buf, pop_plink(360.0, 240.0, 0.11, 0.034), 0.0, 0.90, sr)
        _place(buf, pop_plink(290.0, 195.0, 0.13, 0.040), 0.088, 0.92, sr)
        return buf
    if event == "open":
        t = _time_axis(0.26, sr)
        buf = np.zeros_like(t)
        for i, (f0, f1) in enumerate(((392.0, 523.25), (523.25, 659.25), (659.25, 880.0))):
            _place(buf, pop_plink(f0, f1, 0.12, 0.034), i * 0.042, 0.74 + 0.10 * i, sr)
        return buf
    if event == "close":
        t = _time_axis(0.22, sr)
        buf = np.zeros_like(t)
        for i, (f0, f1) in enumerate(((783.99, 587.33), (587.33, 440.0))):
            _place(buf, pop_plink(f0, f1, 0.12, 0.034), i * 0.046, 0.85 - 0.08 * i, sr)
        return buf
    # moment: sparkling bubbly marimba fanfare
    t = _time_axis(0.56, sr)
    buf = np.zeros_like(t)
    fanfare = (
        (0.0, 523.25, 659.25, 0.78),
        (0.055, 659.25, 783.99, 0.84),
        (0.110, 783.99, 1046.5, 0.92),
        (0.165, 1046.5, 1318.5, 0.88),
        (0.165, 523.25, 523.25, 0.65),
    )
    for off, f0, f1, g in fanfare:
        _place(buf, pop_plink(f0, f1, 0.34, 0.12), off, g, sr)
    return buf


_BUILDERS = {
    "brass": _synth_brass,
    "paper": _synth_paper,
    "woodblock": _synth_woodblock,
    "glass": _synth_glass,
    "cathedral": _synth_cathedral,
    "optical": _synth_optical,
    "sim": _synth_sim,
}


# --------------------------------------------------------------------------- Analysis & I/O
def audio_metrics(samples: np.ndarray, sr: int = SAMPLE_RATE) -> dict[str, float]:
    """Compute duration, peak, RMS dBFS, and spectral centroid (Hz) for a waveform."""
    y = np.asarray(samples, dtype=np.float64)
    n = len(y)
    dur = float(n) / float(sr)
    peak = float(np.max(np.abs(y))) if n else 0.0
    rms = float(np.sqrt(np.mean(y * y))) if n else 0.0
    rms_db = 20.0 * math.log10(max(rms, 1e-9))
    if n >= 16:
        win = np.hanning(n)
        spec = np.abs(np.fft.rfft(y * win))
        freqs = np.fft.rfftfreq(n, d=1.0 / float(sr))
        denom = float(np.sum(spec))
        centroid = float(np.sum(freqs * spec) / denom) if denom > 1e-12 else 0.0
    else:
        centroid = 0.0
    return {
        "duration": round(dur, 4),
        "peak": round(peak, 4),
        "rms_db": round(rms_db, 2),
        "spectral_centroid_hz": round(centroid, 1),
    }


def write_wav(path: str, samples: np.ndarray, sr: int = SAMPLE_RATE) -> None:
    """Write mono 16-bit signed PCM WAV file."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    pcm = np.clip(np.round(np.asarray(samples, dtype=np.float64) * 32767.0), -32767, 32767).astype("<i2")
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sr))
        wf.writeframes(pcm.tobytes())


def read_wav(path: str) -> tuple[np.ndarray, int]:
    """Read mono/stereo PCM WAV file into float64 mono waveform in [-1, 1]."""
    with wave.open(path, "rb") as wf:
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    if sw == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif sw == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    elif sw == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sw}")
    if nch > 1:
        data = data.reshape(-1, nch).mean(axis=1)
    return data, int(sr)


def encode_ogg(wav_path: str, ogg_path: str) -> bool:
    """Encode WAV to OGG Vorbis via ffmpeg when installed. Returns True on success."""
    ff = shutil.which("ffmpeg")
    if not ff:
        return False
    res = subprocess.run(
        [ff, "-y", "-loglevel", "error", "-i", wav_path, "-c:a", "libvorbis", "-q:a", "5", ogg_path],
        capture_output=True,
        check=False,
    )
    return res.returncode == 0 and os.path.isfile(ogg_path)


# --------------------------------------------------------------------------- Public API
def resolve_material(
    identity: str | None,
    identities_dir: str = "assets/ui/identities",
    requested: str = "auto",
) -> str:
    """Resolve material profile ('auto' inspects <identities_dir>/<identity>.json and identity name)."""
    req = (requested or "auto").strip().lower()
    if req in MATERIALS:
        return req
    if req != "auto":
        raise ValueError(f"Unknown material '{requested}' (supported: {', '.join(MATERIALS)}, auto)")

    haystack_parts: list[str] = []
    if identity:
        haystack_parts.append(str(identity))
        ip = os.path.join(identities_dir, f"{identity}.json")
        if os.path.isfile(ip):
            try:
                with open(ip, encoding="utf-8") as fh:
                    data = json.load(fh)
                if isinstance(data, dict):
                    direct_mat = str(data.get("material") or "").strip().lower()
                    if direct_mat in MATERIALS:
                        return direct_mat
                    audio_mat = str((data.get("audio") or {}).get("material") or "").strip().lower()
                    if audio_mat in MATERIALS:
                        return audio_mat
                    axes_mat = str((data.get("axes") or {}).get("material") or "").strip().lower()
                    if axes_mat in MATERIALS:
                        return axes_mat
                    for field in ("material", "medium", "world_object", "title", "big_idea", "style", "theme"):
                        val = data.get(field)
                        if isinstance(val, str):
                            haystack_parts.append(val)
                    if axes_mat:
                        haystack_parts.append(axes_mat)
            except (OSError, json.JSONDecodeError):
                pass

    haystack = " ".join(haystack_parts).lower()
    for mat, kws in _MATERIAL_KEYWORDS:
        if any(kw in haystack for kw in kws):
            return mat
    return "optical"


def synth_event(
    material: str,
    event: str,
    seed: int = 7,
    sample_rate: int = SAMPLE_RATE,
) -> np.ndarray:
    """Synthesize a single UI foley event as a normalized mono float64 waveform."""
    mat = (material or "").strip().lower()
    if mat not in _BUILDERS:
        raise ValueError(f"Unknown material '{material}' (supported: {', '.join(MATERIALS)})")
    ev = (event or "").strip().lower()
    if ev not in EVENTS:
        raise ValueError(f"Unknown event '{event}' (supported: {', '.join(EVENTS)})")
    # Deterministic per-(material, event, seed) RNG
    ev_seed = (int(seed) * 1000003 + sum(ord(c) * (i + 1) for i, c in enumerate(f"{mat}:{ev}"))) & 0xFFFFFFFF
    rng = np.random.default_rng(ev_seed)
    raw = _BUILDERS[mat](ev, rng, int(sample_rate))
    return _finalize(raw, ev, int(sample_rate))


def synthesize_kit(
    identity: str,
    material: str = "auto",
    identities_dir: str = "assets/ui/identities",
    out_dir: str = "build/ui/sounds",
    write_identity: bool = False,
    seed: int = 7,
    sample_rate: int = SAMPLE_RATE,
) -> dict[str, Any]:
    """Synthesize all 9 UI foley events for `identity` and write WAV, OGG, and foley.sound.json."""
    t0 = time.time()
    mat = resolve_material(identity, identities_dir=identities_dir, requested=material)
    kit_dir = os.path.join(out_dir, identity)
    os.makedirs(kit_dir, exist_ok=True)

    events_meta: dict[str, dict[str, Any]] = {}
    audio_map: dict[str, Any] = {}
    ogg_count = 0

    for ev in EVENTS:
        wav_path = os.path.join(kit_dir, f"{ev}.wav")
        ogg_path = os.path.join(kit_dir, f"{ev}.ogg")
        sig = synth_event(mat, ev, seed=seed, sample_rate=sample_rate)
        write_wav(wav_path, sig, sr=sample_rate)
        has_ogg = encode_ogg(wav_path, ogg_path)
        if has_ogg:
            ogg_count += 1
        metrics = audio_metrics(sig, sr=sample_rate)
        wav_norm = wav_path.replace("\\", "/")
        ogg_norm = ogg_path.replace("\\", "/") if has_ogg else None
        events_meta[ev] = {
            "wav": wav_norm,
            "ogg": ogg_norm,
            **metrics,
        }
        audio_map[ev] = ogg_norm or wav_norm

    manifest_path = os.path.join(kit_dir, "foley.sound.json")
    manifest = {
        "schema": 1,
        "kind": "ui_foley",
        "identity": identity,
        "material": mat,
        "seed": int(seed),
        "sample_rate": int(sample_rate),
        "events": events_meta,
        "seconds": round(time.time() - t0, 3),
        "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    with open(manifest_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, indent=1)

    identity_written: str | None = None
    if write_identity:
        os.makedirs(identities_dir, exist_ok=True)
        id_path = os.path.join(identities_dir, f"{identity}.json")
        if os.path.isfile(id_path):
            with open(id_path, encoding="utf-8") as fh:
                id_data = json.load(fh)
        else:
            id_data = {"name": identity}
        id_data["audio"] = {
            "material": mat,
            "manifest": manifest_path.replace("\\", "/"),
            **audio_map,
        }
        with open(id_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(id_data, fh, indent=2)
        identity_written = id_path.replace("\\", "/")

    return {
        "identity": identity,
        "material": mat,
        "out_dir": kit_dir.replace("\\", "/"),
        "manifest": manifest_path.replace("\\", "/"),
        "events": events_meta,
        "wav_count": len(EVENTS),
        "ogg_count": ogg_count,
        "identity_written": identity_written,
        "seconds": manifest["seconds"],
    }


# --------------------------------------------------------------------------- CLI
def _emit(status: str, summary: str, next_action: str, **extra: Any) -> int:
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra}))
    return 0 if status == "pass" else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Parallax UI v10 Procedural UI Foley Kit Synthesizer")
    ap.add_argument("identity", help="UI identity name (e.g. brass, cathedral, optical)")
    ap.add_argument(
        "--material",
        default="auto",
        choices=list(MATERIALS) + ["auto"],
        help="Material foley profile (default: auto-resolve from identity JSON/name)",
    )
    ap.add_argument("--identities", default="assets/ui/identities", help="Directory of UI identity JSON files")
    ap.add_argument("--out", default="build/ui/sounds", help="Output directory for synthesized foley kits")
    ap.add_argument("--write-identity", action="store_true", help="Record the audio event map into <identities>/<identity>.json")
    ap.add_argument("--seed", type=int, default=7, help="Deterministic RNG seed (default 7)")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    try:
        res = synthesize_kit(
            identity=a.identity,
            material=a.material,
            identities_dir=a.identities,
            out_dir=a.out,
            write_identity=a.write_identity,
            seed=a.seed,
        )
    except Exception as exc:  # noqa: BLE001
        return _emit("fail", f"sound: synthesis failed for '{a.identity}': {exc}", "check --material and identity path")

    ogg_note = f" + {res['ogg_count']} OGG" if res["ogg_count"] else ""
    id_note = f", wrote {res['identity_written']}" if res["identity_written"] else ""
    return _emit(
        "pass",
        f"sound {a.identity}: synthesized {res['wav_count']} WAV{ogg_note} ({res['material']} profile, {res['seconds']:.2f}s){id_note}",
        f"listen to {res['out_dir']}/confirm.wav or wire cues in <Screen>.reel.json under \"sfx\"",
        **res,
    )


if __name__ == "__main__":
    raise SystemExit(main())
