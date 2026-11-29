"""Regression tests for deep-dive bugs B8 (strike.slerp anti-parallel vectors) and B9 (proc_gates missing BANK)."""
import math
import os
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))
os.chdir(ROOT)

import clip as C         # noqa: E402
import proc_gates as PG  # noqa: E402
import strike as ST      # noqa: E402


@pytest.mark.parametrize(
    "a,b",
    [
        ([1.0, 0.0, 0.0], [-1.0, 0.0, 0.0]),
        ([0.0, 1.0, 0.0], [0.0, -1.0, 0.0]),
        ([0.0, 0.0, 1.0], [0.0, 0.0, -1.0]),
    ],
)
def test_strike_slerp_antiparallel_stays_unit_and_finite(a, b):
    mid = ST.slerp(a, b, 0.5)
    assert np.all(np.isfinite(mid))
    assert math.isclose(float(np.linalg.norm(mid)), 1.0, abs_tol=1e-6)
    assert math.isclose(float(np.dot(mid, np.asarray(a, float))), 0.0, abs_tol=1e-6)

    for t in (0.0, 0.25, 0.75, 1.0):
        v = ST.slerp(a, b, t)
        assert np.all(np.isfinite(v))
        assert math.isclose(float(np.linalg.norm(v)), 1.0, abs_tol=1e-6)

    assert np.allclose(ST.slerp(a, b, 0.0), np.asarray(a, float), atol=1e-6)
    assert np.allclose(ST.slerp(a, b, 1.0), np.asarray(b, float), atol=1e-6)


def test_proc_gates_missing_bank_marks_copy_floor_skipped(monkeypatch, tmp_path):
    n = 30
    times = [round(i / 60.0, 6) for i in range(n)]
    joints = {}
    for name in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"):
        joints[name] = {
            "frames": [
                [0.0, math.sin(i * 0.2) * 0.15, 0.0, math.cos(math.sin(i * 0.2) * 0.15), 0.0, 0.0, 0.0]
                for i in range(n)
            ]
        }
    clip = {"name": "SyntheticCheck", "fps": 60, "loop": False, "times": times, "joints": joints}
    missing_bank = str(tmp_path / "nonexistent_proc_windows.npz")
    monkeypatch.setattr(PG, "BANK", missing_bank)
    res = PG.check(clip, category="idle")
    assert res["copy_floor"]["pass"] is True
    assert res["copy_floor"]["skipped"] is True
    assert "copy_floor data missing:" in res["copy_floor"]["warning"]
    assert "nonexistent_proc_windows.npz" in res["copy_floor"]["warning"]
