"""Sprint 3 tests: calibration input stamps (B11), loud not_checked & proc_gates verify-built (N5), and B12 fixes."""
import io
import json
import os
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "anim"))
os.chdir(ROOT)

import gmr_r6 as GMR        # noqa: E402
import proc_calib as PC    # noqa: E402
import proc_gates as PG    # noqa: E402


def _make_clip(name="TestBlade", kind="proc_blade", moving=True):
    n = 40
    times = [round(i / 60.0, 6) for i in range(n)]
    joints = {}
    for j in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"):
        joints[j] = {
            "frames": [
                [0.0, (0.25 if moving else 0.0) * np.sin(i * 0.2), 0.0, float(np.sqrt(max(0.0, 1.0 - ((0.25 if moving else 0.0) * np.sin(i * 0.2)) ** 2))), 0.0, 0.0, 0.0]
                for i in range(n)
            ]
        }
    return {"schema": 1, "name": name, "rig": "R6", "fps": 60, "loop": False, "times": times, "joints": joints, "source": {"kind": kind}}


def test_proc_calib_inputs_sha_and_check_stamp(tmp_path):
    lib = tmp_path / "r6lib"
    lib.mkdir()
    idx = lib / "index.json"
    idx.write_text(json.dumps([{"id": "c1", "owner_verdict": "love", "licence": "game", "group": "combat"}]))
    sha1 = PC.inputs_sha(str(lib))
    assert isinstance(sha1, str) and len(sha1) == 16

    cal = {"schema": 1, "inputs_sha": sha1, "categories": {}}
    assert PC.check_stamp(cal, lib_dir=str(lib))["fresh"] is True

    cal_no_stamp = {"schema": 1, "categories": {}}
    st_missing = PC.check_stamp(cal_no_stamp, lib_dir=str(lib))
    assert st_missing["fresh"] is False and "no inputs_sha" in st_missing["warning"]

    idx.write_text(json.dumps([
        {"id": "c1", "owner_verdict": "love", "licence": "game", "group": "combat"},
        {"id": "c2", "owner_verdict": "love", "licence": "game", "group": "combat"},
    ]))
    st_stale = PC.check_stamp(cal, lib_dir=str(lib))
    assert st_stale["fresh"] is False and "stale" in st_stale["warning"]


def test_proc_gates_not_checked_loud_status():
    sb = PG.style_band(np.zeros((20, 6)), {"body_motion": {"n": 10, "min": 1.0, "max": 100.0}})
    assert sb["pass"] is True and sb["checked"] is False and sb["status"] == "not_checked"


def test_proc_gates_verify_built_checks_procedural_clips_only(tmp_path, monkeypatch):
    bdir = tmp_path / "build"
    bdir.mkdir()
    monkeypatch.setattr(PG, "BANK", str(tmp_path / "missing_bank.npz"))
    monkeypatch.setattr(PC, "inputs_sha", lambda *_a, **_k: None)

    (bdir / "KeyedMove.clip.json").write_text(json.dumps(_make_clip("KeyedMove", kind="keyed", moving=False)))
    (bdir / "StatueBlade.clip.json").write_text(json.dumps(_make_clip("StatueBlade", kind="proc_blade", moving=False)))

    rep = PG.verify_built(build_dir=str(bdir), category="combat")
    assert rep["checked"] == 1
    assert rep["status"] == "fail"
    assert rep["failures"][0]["clip"] == "StatueBlade"
    assert "statue" in rep["failures"][0]["gates"]
    assert any("copy_floor data missing" in w for w in rep["warnings"])


def test_b12_gmr_missing_file_and_fps_rounding():
    with pytest.raises(FileNotFoundError, match="somaskel77.json"):
        GMR.retarget("missing.npz")
    import feel as FL
    import strike as ST
    import inspect
    assert "round(float(" in inspect.getsource(FL.apply)
    assert "round(float(" in inspect.getsource(ST.generate)


def test_pick_warnings_renders_loud_not_checked_on_cards():
    import pick_warnings as PW
    doc = "<html><head></head><body><h1>Test</h1><figure class=\"card\" data-id=\"c1\"><figcaption></figcaption></figure></body></html>"
    out, _w, present = PW.annotate(doc, [{"id": "c1", "not_checked": ["style_band: only 10 loved clips"]}])
    assert present == 1
    assert "<b>Not checked:</b>" in out and "only 10 loved clips" in out
