"""Unit tests for kit/anim/loco_pack.py (R6 canonical & R15 locomotion packs)."""

from __future__ import annotations

import os
import sys

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
ANIM_DIR = os.path.join(ROOT_DIR, "kit", "anim")
if ANIM_DIR not in sys.path:
    sys.path.insert(0, ANIM_DIR)

import clip as C  # noqa: E402
import loco_pack as LP  # noqa: E402


def test_r6_loco_pack_all_10_clips_pass_gates(tmp_path):
    out_dir = os.path.join(str(tmp_path), "r6_pack")
    manifest = LP.build_loco_pack(
        out_dir=out_dir,
        rig="R6",
        backend="auto",
        r6_backend="cpu",
        root=ROOT_DIR,
    )
    assert len(manifest["clips"]) == 10
    assert set(manifest["clips"].keys()) == set(LP.LOCO_ORDER)
    assert manifest["status"] == "pass", f"R6 loco pack problems: {manifest['problems']}"

    for name in LP.LOCO_ORDER:
        clip_path = manifest["clips"][name]["file"]
        clip = C.load_clip(clip_path)
        n = len(clip["times"])
        assert len(clip["foot_phase"]["left_contact"]) == n
        assert len(clip["foot_phase"]["right_contact"]) == n
        assert len(clip["foot_phase"]["phase"]) == n
        assert clip["locomotion"]["kind"] == name
        if name == "jump":
            assert any(e["name"] == "Takeoff" for e in clip["events"])
        elif name == "land":
            assert any(e["name"] == "Land" for e in clip["events"])
        elif name == "pivot":
            assert any(e["name"] == "PivotPlant" for e in clip["events"])


def test_r15_loco_pack_all_10_clips_pass_gates(tmp_path):
    out_dir = os.path.join(str(tmp_path), "r15_pack")
    manifest = LP.build_loco_pack(
        out_dir=out_dir,
        rig="R15",
        backend="auto",
        root=ROOT_DIR,
    )
    assert len(manifest["clips"]) == 10
    assert manifest["status"] == "pass", f"R15 loco pack problems: {manifest['problems']}"
    walk = C.load_clip(manifest["clips"]["walk"]["file"])
    assert walk["rig"] == "R15"
    assert len(walk["joints"]) == 15
