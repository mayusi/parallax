"""e2e_helpers.py — Shared opaque-box helpers for Parallax R6 Animation E2E suites (Tiers 1-4).

All helpers operate strictly through public module APIs, CLI subprocesses (cwd=ROOT),
and temporary directories without mutating locked files, fixtures, or baseline DodgeRoll assets.
"""

from __future__ import annotations

import contextlib
import glob
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any, Iterator

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
ANIM_DIR = os.path.join(ROOT, "kit", "anim")
FIXTURES_DIR = os.path.join(ROOT, "kit", "test", "fixtures")
BUILD_ANIM_DIR = os.path.join(ROOT, "build", "animations")
PROTOTYPES_DIR = os.path.join(ROOT, "build", "prototypes")
VERIFY_MAKE_DIR = os.path.join(ROOT, ".verify", "make")
DOSSIERS_DIR = os.path.join(ROOT, "assets", "animations", "dossiers")

BASELINE_DODGEROLL_SHA256 = "6ae0f3ea04cfac719c7522413252265fc8ccf4122a20e88d9d05257d8a02508a"
LOCKED_FILES = (
    "kit/anim/pose_r6.py",
    "kit/anim/clip.py",
    "kit/anim/gait_r6.py",
)
R6_JOINTS = ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")
REQUIRED_DIAGNOSTIC_KEYS = (
    "raw_hip_gap",
    "raw_arm_detach",
    "sole_coverage",
    "dead_tail_ratio",
    "leg_splay_deg",
    "facing_drift_deg",
    "mid_roll_torso_y",
)
PROTOTYPE_CATEGORIES = ("dodge_roll", "locomotion", "combat", "acrobatic", "idle_emote")


def ensure_anim_path() -> str:
    """Ensure `kit/anim` is importable and current working directory is repo ROOT."""
    if ANIM_DIR not in sys.path:
        sys.path.insert(0, ANIM_DIR)
    if os.path.abspath(os.getcwd()) != ROOT:
        os.chdir(ROOT)
    return ROOT


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def run_cli(
    args: list[str],
    *,
    timeout: int = 60,
    env_extra: dict[str, str] | None = None,
    cwd: str | Path = ROOT,
) -> subprocess.CompletedProcess[str]:
    """Run a Python script or module from repo ROOT with explicit timeout."""
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def run_cmd(
    cmd: list[str],
    *,
    timeout: int = 60,
    env_extra: dict[str, str] | None = None,
    cwd: str | Path = ROOT,
) -> subprocess.CompletedProcess[str]:
    """Run an external command (e.g. `lune`, `git`) with explicit timeout from ROOT."""
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def parse_json_output(text: str) -> dict[str, Any]:
    """Parse JSON object from CLI stdout (tolerates leading non-JSON log lines)."""
    raw = text.strip()
    if not raw:
        raise ValueError("Empty stdout; expected JSON")
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    # Scan backwards from '{' candidates
    idx = len(raw)
    while True:
        idx = raw.rfind("{", 0, idx)
        if idx < 0:
            break
        try:
            obj = json.loads(raw[idx:])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    # Fallback line-by-line JSON
    for line in reversed(raw.splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                obj = json.loads(s)
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue
    raise ValueError(f"Could not decode JSON object from output:\n{raw[:600]}")


def unique_e2e_name(prefix: str = "E2E") -> str:
    """Return a unique temporary piece name safe for `build/animations` & `.verify/make`."""
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def cleanup_e2e_piece(name: str) -> None:
    """Remove all `build/animations/<name>*` and `.verify/make/<name>*` test artifacts."""
    if not isinstance(name, str) or not re.fullmatch(r"E2E_[A-Za-z0-9_-]+", name):
        raise ValueError(f"Refusing to clean up non-E2E_<id> piece name: {name!r}")
    for base in (BUILD_ANIM_DIR, VERIFY_MAKE_DIR):
        for path in glob.glob(os.path.join(base, f"{name}*")):
            try:
                if os.path.isdir(path) and not os.path.islink(path):
                    shutil.rmtree(path, ignore_errors=True)
                elif os.path.isfile(path) or os.path.islink(path):
                    os.remove(path)
            except OSError:
                pass


@contextlib.contextmanager
def e2e_piece_scope(prefix: str = "E2E") -> Iterator[str]:
    """Yield a unique `E2E_<hex>` piece name and clean up repo build/verify files in `finally`."""
    name = unique_e2e_name(prefix)
    try:
        yield name
    finally:
        cleanup_e2e_piece(name)


def find_baseline_dodgeroll_path() -> str:
    """Locate baseline defective DodgeRoll fixture in `kit/test/fixtures/` or verified build fallback."""
    if os.path.isdir(FIXTURES_DIR):
        clip_candidates: list[str] = []
        json_candidates: list[str] = []
        for entry in sorted(os.listdir(FIXTURES_DIR)):
            low = entry.lower()
            if "dodgeroll" in low and low.endswith(".clip.json"):
                clip_candidates.append(os.path.join(FIXTURES_DIR, entry))
            elif "dodgeroll" in low and low.endswith(".json"):
                json_candidates.append(os.path.join(FIXTURES_DIR, entry))
        for cand in clip_candidates + json_candidates:
            if os.path.isfile(cand):
                return cand

    fallback = os.path.join(BUILD_ANIM_DIR, "DodgeRoll.clip.json")
    if os.path.isfile(fallback):
        digest = sha256_file(fallback)
        if digest != BASELINE_DODGEROLL_SHA256:
            raise AssertionError(
                f"No DodgeRoll baseline fixture found in kit/test/fixtures/ and "
                f"build/animations/DodgeRoll.clip.json SHA-256 ({digest}) != baseline ({BASELINE_DODGEROLL_SHA256})"
            )
        return fallback

    raise FileNotFoundError(
        "Baseline DodgeRoll fixture not found in kit/test/fixtures/ and build/animations/DodgeRoll.clip.json missing"
    )


def load_baseline_dodgeroll_clip() -> dict[str, Any]:
    """Load the preserved defective baseline DodgeRoll clip dict."""
    path = find_baseline_dodgeroll_path()
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_clip_json(clip: dict[str, Any], path: str | Path) -> str:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(clip, fh, indent=1)
    return str(p)


def read_clip_json(path: str | Path) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def assert_canonical_r6_clip(clip: dict[str, Any], min_frames: int = 2) -> None:
    """Verify canonical 60 fps R6 `.clip.json` structure, finite 7-float frames, root track, and unit quats."""
    assert isinstance(clip, dict), f"clip must be dict, got {type(clip).__name__}"
    fps = clip.get("fps")
    assert type(fps) in (int, float) and math.isfinite(float(fps)) and float(fps) == 60.0, (
        f"expected numeric fps == 60.0, got {fps!r} ({type(fps).__name__})"
    )
    rig = str(clip.get("rig") or "")
    assert rig.upper() == "R6", f"expected rig == 'R6', got {rig!r}"

    times = clip.get("times")
    assert isinstance(times, list) and len(times) >= min_frames, (
        f"expected >= {min_frames} times, got {len(times) if isinstance(times, list) else type(times).__name__}"
    )
    for idx, t in enumerate(times):
        assert type(t) in (int, float) and math.isfinite(float(t)), f"non-numeric or non-finite time at {idx}: {t!r}"
        if idx == 0:
            assert float(t) >= -1e-9, f"negative start time at 0: {t!r}"
        else:
            assert float(t) > float(times[idx - 1]), f"times not strictly increasing at {idx}: {times[idx - 1]} -> {t}"

    n_frames = len(times)
    if "root" in clip and clip["root"] is not None:
        root_track = clip["root"]
        assert isinstance(root_track, list) and len(root_track) == n_frames, (
            f"root track frame count mismatch: {len(root_track) if isinstance(root_track, list) else type(root_track).__name__} != {n_frames}"
        )
        for fi, rfr in enumerate(root_track):
            assert isinstance(rfr, (list, tuple)) and len(rfr) == 7, (
                f"root frame {fi} expected 7 floats, got {rfr!r}"
            )
            assert all(type(v) in (int, float) and math.isfinite(float(v)) for v in rfr), (
                f"non-numeric or non-finite value in root[{fi}]: {rfr!r}"
            )
            rqnorm = math.sqrt(sum(float(v) * float(v) for v in rfr[:4]))
            assert 0.995 <= rqnorm <= 1.005, f"unnormalized quaternion in root[{fi}]: ||q||={rqnorm:.6f}"

    joints = clip.get("joints")
    assert isinstance(joints, dict), "clip['joints'] must be a dict"
    assert set(joints.keys()) == set(R6_JOINTS), (
        f"joints must match exact R6 set {set(R6_JOINTS)}, got {set(joints.keys())}"
    )
    for jname in R6_JOINTS:
        frames = joints[jname].get("frames") if isinstance(joints[jname], dict) else None
        assert isinstance(frames, list) and len(frames) == n_frames, (
            f"joint {jname!r} frame count mismatch: {len(frames) if isinstance(frames, list) else None} != {n_frames}"
        )
        for fi, fr in enumerate(frames):
            assert isinstance(fr, (list, tuple)) and len(fr) == 7, (
                f"joint {jname!r} frame {fi} expected 7 floats, got {fr!r}"
            )
            assert all(type(v) in (int, float) and math.isfinite(float(v)) for v in fr), (
                f"non-numeric or non-finite value in {jname!r}[{fi}]: {fr!r}"
            )
            vals = [float(v) for v in fr]
            qnorm = math.sqrt(sum(v * v for v in vals[:4]))
            assert 0.995 <= qnorm <= 1.005, f"unnormalized quaternion in {jname!r}[{fi}]: ||q||={qnorm:.6f}"


def loved_clip_or_skip(cid: str) -> dict[str, Any]:
    """Load a clip from `loved_lib` from repo ROOT, or skip cleanly if dataset is unavailable."""
    ensure_anim_path()
    import loved_lib as LL  # noqa: PLC0415

    if not LL.available():
        pytest.skip("loved_lib dataset (_artifacts/r6data/labels.jsonl + _artifacts/r6lib/clips) not available")
    clip, _, _ = LL.loved_clip(cid)
    return clip


def torso_forward_z_at(clip: dict[str, Any], frame_idx: int) -> float:
    """Return world-space Z component of Torso's local -Z forward vector at `frame_idx` (negative => facing -Z)."""
    fr = clip["joints"]["Torso"]["frames"][frame_idx]
    qx, qy, qz, qw = [float(v) for v in fr[:4]]
    # Third column of rotation matrix applied to (0, 0, -1):
    # R * (0,0,-1) = -(2(xz+yw), 2(yz-xw), 1 - 2(x^2+y^2))
    fwd_z = -(1.0 - 2.0 * (qx * qx + qy * qy))
    if isinstance(clip.get("root"), list) and len(clip["root"]) == len(clip["times"]):
        rqx, rqy, rqz, rqw = [float(v) for v in clip["root"][frame_idx][:4]]
        # Compose root rotation * torso rotation around Z/Y approximately via full matrix
        import clip as C  # noqa: PLC0415

        R_tot = C.quat_mat([rqx, rqy, rqz, rqw]) @ C.quat_mat([qx, qy, qz, qw])
        fwd_z = float((R_tot @ np.array([0.0, 0.0, -1.0]))[2])
    return float(fwd_z)


def make_rest_r6_clip(name: str = "E2E_Rest", n_frames: int = 31, fps: int = 60) -> dict[str, Any]:
    """Create a static rest-pose R6 clip in memory."""
    times = [round(i / fps, 6) for i in range(n_frames)]
    rest = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]
    return {
        "schema": 1,
        "name": name,
        "rig": "R6",
        "fps": fps,
        "duration": times[-1],
        "loop": False,
        "priority": "Action",
        "times": times,
        "joints": {j: {"frames": [list(rest) for _ in times]} for j in R6_JOINTS},
        "events": [],
        "source": {"kind": "e2e_synthetic"},
    }


def make_floating_r6_clip(name: str = "E2E_Float", n_frames: int = 45, y_offset: float = 2.6) -> dict[str, Any]:
    """Create an airborne floating R6 clip with zero floor contact."""
    clip = make_rest_r6_clip(name=name, n_frames=n_frames)
    clip["locomotion"] = {"speed": 8.0, "direction": [0.0, 0.0, -1.0], "cycle": clip["duration"]}
    clip["loop"] = True
    for i in range(n_frames):
        u = i / max(1, n_frames - 1)
        bob = 0.25 * math.sin(2.0 * math.pi * u)
        clip["joints"]["Torso"]["frames"][i][5] = round(y_offset + bob, 4)
        ang = 0.35 * math.sin(2.0 * math.pi * u)
        s = math.sin(ang * 0.5)
        c = math.cos(ang * 0.5)
        clip["joints"]["Right Leg"]["frames"][i][:4] = [s, 0.0, 0.0, c]
        clip["joints"]["Left Leg"]["frames"][i][:4] = [-s, 0.0, 0.0, c]
    return clip


def make_detached_splayed_clip(name: str = "E2E_Splay", n_frames: int = 45) -> dict[str, Any]:
    """Create an adversarial R6 clip with severely detached & splayed chicken-wing arms."""
    clip = make_rest_r6_clip(name=name, n_frames=n_frames)
    for i in range(n_frames):
        u = i / max(1, n_frames - 1)
        roll = 0.95 + 0.15 * math.sin(math.pi * u)  # ~110 deg outward Z roll
        sz, cz = math.sin(roll * 0.5), math.cos(roll * 0.5)
        clip["joints"]["Right Arm"]["frames"][i] = [0.0, 0.0, sz, cz, 1.35, 0.25, 0.0]
        clip["joints"]["Left Arm"]["frames"][i] = [0.0, 0.0, -sz, cz, -1.35, 0.25, 0.0]
    return clip


def make_dead_tail_clip(name: str = "E2E_DeadTail", n_frames: int = 95) -> dict[str, Any]:
    """Create a clip with active roll/swing in the first 30% followed by a 60%+ frozen dead tail."""
    clip = make_rest_r6_clip(name=name, n_frames=n_frames)
    active_end = max(10, int(0.32 * n_frames))
    for i in range(active_end):
        u = i / max(1, active_end - 1)
        pitch = -2.0 * math.pi * u
        sx, cx = math.sin(pitch * 0.5), math.cos(pitch * 0.5)
        clip["joints"]["Torso"]["frames"][i] = [sx, 0.0, 0.0, cx, 0.0, -0.4 * math.sin(math.pi * u), 0.0]
        clip["joints"]["Right Arm"]["frames"][i][:4] = [math.sin(0.6 * u), 0.0, 0.0, math.cos(0.6 * u)]
        clip["joints"]["Left Arm"]["frames"][i][:4] = [math.sin(0.6 * u), 0.0, 0.0, math.cos(0.6 * u)]
    # Freeze the remaining frames completely
    frozen_pose = {j: list(clip["joints"][j]["frames"][active_end - 1]) for j in R6_JOINTS}
    for i in range(active_end, n_frames):
        for j in R6_JOINTS:
            clip["joints"][j]["frames"][i] = list(frozen_pose[j])
    return clip


def make_one_frame_clip(name: str = "E2E_OneFrame") -> dict[str, Any]:
    return make_rest_r6_clip(name=name, n_frames=1)


def make_non_r6_clip(name: str = "E2E_R15", n_frames: int = 25) -> dict[str, Any]:
    times = [round(i / 60.0, 6) for i in range(n_frames)]
    rest = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]
    r15_joints = ("LowerTorso", "UpperTorso", "Head", "RightUpperArm", "LeftUpperArm", "RightUpperLeg", "LeftUpperLeg")
    return {
        "schema": 1,
        "name": name,
        "rig": "R15",
        "fps": 60,
        "duration": times[-1],
        "loop": False,
        "priority": "Action",
        "times": times,
        "joints": {j: {"frames": [list(rest) for _ in times]} for j in r15_joints},
        "events": [],
        "source": {"kind": "e2e_synthetic_r15"},
    }


def make_synthetic_cut_with_faults(name: str = "E2E_FaultCut", n_frames: int = 45) -> dict[str, Any]:
    """Create a sword-bearing R6 cut with zero crouch (`stilts`) and tiny hand sweep (`arm-only`)."""
    clip = make_rest_r6_clip(name=name, n_frames=n_frames)
    tips, grips, edges = [], [], []
    for i in range(n_frames):
        u = i / max(1, n_frames - 1)
        # Small wrist-only bob in place: Torso never drops (stilts), hand moves < 1.2 studs (arm-only)
        ang = 0.28 * math.sin(math.pi * u)
        clip["joints"]["Right Arm"]["frames"][i][:4] = [math.sin(ang * 0.5), 0.0, 0.0, math.cos(ang * 0.5)]
        gx = 1.5
        gy = 0.0 + 0.35 * math.sin(math.pi * u)
        gz = -0.7 - 0.35 * math.sin(math.pi * u)
        grips.append([gx, gy, gz])
        tips.append([gx, gy + 2.2, gz - 2.2])
        edges.append([0.0, 0.707, -0.707])
    clip["sword"] = {"length": 3.2, "grip": 0.4, "grip_path": grips, "tip": tips, "edge": edges}
    clip["events"] = [{"name": "Hit", "t": round(clip["duration"] * 0.5, 4), "by": "Right Arm"}]
    return clip


def make_synthetic_smpl_walk(n_frames: int = 36, fps: float = 30.0) -> dict[str, Any]:
    """Build a valid upright SMPL-22 walking sequence in Y-up meters facing -Z."""
    # Canonical approximate SMPL-22 rest offsets (meters)
    base = np.array([
        [0.00, 0.95,  0.00],  # 0 pelvis
        [0.10, 0.88,  0.00],  # 1 L_hip
        [-0.10, 0.88, 0.00],  # 2 R_hip
        [0.00, 1.07,  0.00],  # 3 spine1
        [0.10, 0.48,  0.00],  # 4 L_knee
        [-0.10, 0.48, 0.00],  # 5 R_knee
        [0.00, 1.21,  0.00],  # 6 spine2
        [0.10, 0.07,  0.00],  # 7 L_ankle
        [-0.10, 0.07, 0.00],  # 8 R_ankle
        [0.00, 1.35,  0.00],  # 9 spine3
        [0.10, 0.02, -0.10],  # 10 L_foot
        [-0.10, 0.02, -0.10], # 11 R_foot
        [0.00, 1.48,  0.00],  # 12 neck
        [0.12, 1.42,  0.00],  # 13 L_collar
        [-0.12, 1.42, 0.00],  # 14 R_collar
        [0.00, 1.62,  0.00],  # 15 head
        [0.20, 1.40,  0.00],  # 16 L_shoulder
        [-0.20, 1.40, 0.00],  # 17 R_shoulder
        [0.24, 1.15,  0.00],  # 18 L_elbow
        [-0.24, 1.15, 0.00],  # 19 R_elbow
        [0.26, 0.92, -0.05],  # 20 L_wrist
        [-0.26, 0.92, -0.05], # 21 R_wrist
    ], dtype=float)
    pos = np.repeat(base[None, :, :], n_frames, axis=0)
    for i in range(n_frames):
        u = 2.0 * math.pi * (i / max(1, n_frames - 1))
        fwd = -0.8 * (i / max(1, n_frames - 1))
        pos[i, :, 2] += fwd
        pos[i, :, 1] += 0.02 * math.sin(2.0 * u)
        stride = 0.22 * math.sin(u)
        lift_l = max(0.0, 0.08 * math.sin(u))
        lift_r = max(0.0, -0.08 * math.sin(u))
        pos[i, [7, 10], 2] += stride
        pos[i, [7, 10], 1] += lift_l
        pos[i, [8, 11], 2] -= stride
        pos[i, [8, 11], 1] += lift_r
        pos[i, [20], 2] -= stride * 0.8
        pos[i, [21], 2] += stride * 0.8
    return {"schema": 1, "fps": fps, "positions_22": pos, "rotations_22": None, "source": {"kind": "e2e_smpl_walk"}}


def make_synthetic_smpl_tumble(
    n_active: int = 32,
    n_dead_tail: int = 16,
    fps: float = 30.0,
) -> dict[str, Any]:
    """Build a synthetic SMPL-22 forward-roll tumble with upright entry/exit along -Z and trailing dead tail."""
    walk = make_synthetic_smpl_walk(n_frames=n_active, fps=fps)
    base_pos = walk["positions_22"][0].copy()
    pelvis0 = base_pos[0].copy()
    rel = base_pos - pelvis0[None, :]
    frames = []
    for i in range(n_active):
        u = i / max(1, n_active - 1)
        # Entry (0..0.20) upright planted stance, dive (0.20..0.30), middle (0.30..0.85) 360-deg forward pitch roll, exit (0.85..1.0) upright
        if u < 0.20:
            theta = 0.0
            drop = 0.0
            z_fwd = 0.0
        elif u < 0.30:
            w = (u - 0.20) / 0.10
            theta = 0.0
            drop = 0.30 * w
            z_fwd = -2.2 * ((u - 0.20) / 0.80)
        elif u <= 0.85:
            v = (u - 0.30) / 0.55
            theta = -2.0 * math.pi * v
            drop = 0.35 + 0.10 * math.sin(math.pi * v)
            z_fwd = -2.2 * ((u - 0.20) / 0.80)
        else:
            theta = -2.0 * math.pi
            drop = 0.30 * (1.0 - (u - 0.85) / 0.15)
            z_fwd = -2.2
        c, s = math.cos(theta), math.sin(theta)
        Rx = np.array([[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]], dtype=float)
        rot_rel = rel @ Rx.T
        center = pelvis0 + np.array([0.0, -drop, z_fwd], dtype=float)
        fr_pts = center[None, :] + rot_rel
        min_y_fr = float(fr_pts[:, 1].min())
        if min_y_fr < 0.02:
            fr_pts[:, 1] += (0.02 - min_y_fr)
        frames.append(fr_pts)
    for _ in range(n_dead_tail):
        frames.append(frames[-1].copy())
    pos = np.stack(frames, axis=0)
    return {
        "schema": 1,
        "fps": fps,
        "positions_22": pos,
        "rotations_22": None,
        "source": {"kind": "e2e_smpl_tumble"},
    }


def write_dummy_visual_artifacts(build_dir: str | Path, name: str) -> None:
    """Create valid minimal multi-frame GIF89a `.review.gif`, `.review_strip.png`, and `.vision.png` files in `build_dir`."""
    from PIL import Image  # noqa: PLC0415

    bdir = Path(build_dir)
    bdir.mkdir(parents=True, exist_ok=True)
    f0 = Image.new("RGB", (32, 32), (32, 64, 128))
    f1 = Image.new("RGB", (32, 32), (180, 96, 48))
    f0.save(bdir / f"{name}.review.gif", format="GIF", save_all=True, append_images=[f1], duration=50, loop=0)
    Image.new("RGB", (64, 32), (48, 120, 96)).save(bdir / f"{name}.review_strip.png", format="PNG")
    Image.new("RGB", (64, 64), (72, 84, 140)).save(bdir / f"{name}.vision.png", format="PNG")


PROTOTYPE_CATEGORY_ALIASES = {
    "dodge_roll": "dodge_roll",
    "dodgeroll": "dodge_roll",
    "locomotion": "locomotion",
    "loco": "locomotion",
    "combat": "combat",
    "combat_melee": "combat",
    "melee": "combat",
    "acrobatic": "acrobatic",
    "acro": "acrobatic",
    "idle_emote": "idle_emote",
    "idle": "idle_emote",
    "emote": "idle_emote",
}


def normalize_prototype_category(raw: str) -> str | None:
    key = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    return PROTOTYPE_CATEGORY_ALIASES.get(key)


def _find_bundle_files(cdir: Path) -> dict[str, Path] | None:
    clips = sorted(cdir.glob("*.clip.json"))
    gifs = [cdir / "review.gif"] if (cdir / "review.gif").is_file() else sorted(cdir.glob("*.review.gif"))
    strips = [cdir / "review_strip.png"] if (cdir / "review_strip.png").is_file() else sorted(cdir.glob("*.review_strip.png"))
    visions = [cdir / "vision.png"] if (cdir / "vision.png").is_file() else sorted(cdir.glob("*.vision.png"))
    if clips and gifs and strips and visions:
        return {"clip": clips[0], "gif": gifs[0], "strip": strips[0], "vision": visions[0]}
    return None


def collect_prototype_approaches(proto_root: Path) -> dict[str, dict[str, dict[str, Path]]]:
    """Return `{approach_name: {canonical_category: bundle_paths}}` excluding non-approach/unrendered dirs."""
    approaches: dict[str, dict[str, dict[str, Path]]] = {}
    if not proto_root.is_dir():
        return approaches
    for adir in sorted(proto_root.iterdir()):
        if not adir.is_dir():
            continue
        if adir.name.startswith((".", "_")) or adir.name.lower() in ("smpl_cache", "cache", "tmp"):
            continue
        cat_bundles: dict[str, dict[str, Path]] = {}
        for cdir in sorted(adir.iterdir()):
            if not cdir.is_dir():
                continue
            bundle = _find_bundle_files(cdir)
            if bundle is None:
                continue
            cat = normalize_prototype_category(cdir.name)
            if cat is None:
                try:
                    clip_data = read_clip_json(bundle["clip"])
                    src_cat = str((clip_data.get("source") or {}).get("category") or "")
                    cat = normalize_prototype_category(src_cat) or cdir.name.lower()
                except Exception:
                    cat = cdir.name.lower()
            cat_bundles[cat] = bundle
        if cat_bundles:
            approaches[adir.name] = cat_bundles
    return approaches


def validate_prototype_comparison_report(proto_root: Path) -> Path:
    """Locate and validate prototype comparison report (approaches, categories, recommendation)."""
    reports = sorted(
        list(proto_root.glob("*comparison*.json"))
        + list(proto_root.glob("*comparison*.md"))
        + list(proto_root.glob("REPORT.md"))
    )
    assert reports, f"No prototype comparison report found in {proto_root}"
    report_path = reports[0]
    text = report_path.read_text(encoding="utf-8")
    low = text.lower()
    assert len(text.strip()) > 100, f"Prototype comparison report too short: {report_path}"

    # Verify >= 2 distinct approaches referenced (require explicit underscore tokens or engine names)
    approach_tokens = set(re.findall(r"\bapproach_([abc])\b", low))
    named_engines = {
        k
        for k in ("smpl_retarget", "r6_native_synth", "r6_traj_opt")
        if k in low
    }
    assert len(approach_tokens) >= 2 or len(named_engines) >= 2, (
        f"Comparison report {report_path.name} must reference >= 2 distinct approaches (approach_a/b/c or engine names)"
    )

    has_numeric_scores = bool(re.search(r"(?:anim_vision|overall|score)[\"'`\s:|=\-]*\d+(?:\.\d+)?", low))
    assert has_numeric_scores, (
        f"Comparison report {report_path.name} must include numeric score rows/metrics"
    )

    # Verify all 5 required motion categories are covered
    has_dodge_roll = ("dodge_roll" in low) or ("dodge roll" in low) or ("dodgeroll" in low)
    has_loco = "locomotion" in low
    has_combat = "combat" in low
    has_acro = "acrobatic" in low
    has_idle = ("idle_emote" in low) or ("idle/emote" in low) or ("idle" in low and "emote" in low)
    assert has_dodge_roll and has_loco and has_combat and has_acro and has_idle, (
        f"Comparison report {report_path.name} must cover all 5 categories "
        f"(dodge_roll={has_dodge_roll}, locomotion={has_loco}, combat={has_combat}, acrobatic={has_acro}, idle_emote={has_idle})"
    )

    # Verify recommendation / winner field or section
    has_rec = any(tok in low for tok in ("recommend", "winner", "selected_approach", "production_choice"))
    assert has_rec, f"Comparison report {report_path.name} must include a recommendation or winner section/field"
    return report_path


def make_valid_make_record(
    name: str,
    clip_path: str | Path,
    *,
    category: str = "combat",
    vision_overall: float = 82.0,
    vision_gate: str = "PASS",
    vision_flags: list[str] | None = None,
    include_visual_review: bool = True,
    owner_judge_score: float = 0.75,
    artifact_cost: float = 0.12,
    motion_critic_score: float = 0.72,
    engine: str = "direct",
    root: str | Path = ROOT,
) -> dict[str, Any]:
    """Build a valid `.verify/make/<Name>.json` provenance ledger for isolated guard tests."""
    digest = sha256_file(clip_path)
    tools = [
        "loved_lib",
        "proc_dossier",
        "metrics",
        "validate_r6",
        "proc_gates",
        "anim_vision",
        "owner_judge",
        "motion_critic",
    ]
    if include_visual_review:
        tools.append("visual_review")
    return {
        "schema": 1,
        "name": name,
        "category": category,
        "status": "pass",
        "provenance": {
            "clip": os.path.relpath(str(clip_path), str(root)).replace("\\", "/"),
            "clip_sha256": digest,
            "tools_executed": tools,
            "vision_overall": vision_overall,
            "vision_gate": vision_gate,
            "vision_flags": list(vision_flags or []),
            "owner_judge_score": owner_judge_score,
            "owner_judge_artifact_cost": artifact_cost,
            "motion_critic_score": motion_critic_score,
            "tournament": {"engine": engine},
            "rounds_run": 1,
        },
        "skipped_tools": [],
        "stages": [
            {
                "stage": "gates",
                "ran": [
                    {"command": "metrics", "exit": 0},
                    {"command": "validate_r6", "exit": 0},
                    {"command": "proc_gates", "exit": 0},
                    {"command": "vision", "exit": 0},
                ],
            }
        ],
    }


def run_lune_kfs_parity(clip_path: str | Path, tmp_path: Path, rig_name: str = "R6") -> dict[str, Any]:
    """Invoke `lune` on a temporary `.luau` harness calling `Anim.modelFromClip` and return parsed JSON."""
    anim_luau = os.path.join(ROOT, "kit", "lib", "anim")
    try:
        rel = os.path.relpath(anim_luau, str(tmp_path)).replace("\\", "/")
    except ValueError as exc:
        raise RuntimeError(f"tmp_path {tmp_path} must be on same drive as {ROOT} for Lune relative require") from exc
    if not rel.startswith("."):
        rel = "./" + rel

    script = tmp_path / f"kfs_parity_{uuid.uuid4().hex[:6]}.luau"
    luau_src = (
        'local fs = require("@lune/fs")\n'
        'local serde = require("@lune/serde")\n'
        'local process = require("@lune/process")\n'
        f'local Anim = require("{rel}")\n'
        'local clip = serde.decode("json", fs.readFile(process.args[1]))\n'
        f'local model, data, issues = Anim.modelFromClip(clip, "{rig_name}")\n'
        'local poseNames = {}\n'
        'local seen = {}\n'
        'local function collectPoses(node)\n'
        '    if not node then return end\n'
        '    if node.ClassName == "Pose" and node.Name and not seen[node.Name] then\n'
        '        seen[node.Name] = true\n'
        '        table.insert(poseNames, node.Name)\n'
        '    end\n'
        '    for _, child in node.Children or {} do\n'
        '        collectPoses(child)\n'
        '    end\n'
        'end\n'
        'if model and model.Children and model.Children[1] then\n'
        '    collectPoses(model.Children[1])\n'
        'end\n'
        'print(serde.encode("json", {\n'
        '    ok = model ~= nil,\n'
        '    className = model and model.ClassName or nil,\n'
        '    keyframes = model and model.Children and #model.Children or 0,\n'
        '    loop = model and model.Properties and model.Properties.Loop,\n'
        '    priority = model and model.Properties and model.Properties.Priority,\n'
        '    poseNames = poseNames,\n'
        '    issues = issues,\n'
        '}))\n'
    )
    script.write_text(luau_src, encoding="utf-8", newline="\n")
    proc = run_cmd(["lune", "run", str(script), str(clip_path)], timeout=30)
    assert proc.returncode == 0, f"lune failed ({proc.returncode}): {proc.stdout}\n{proc.stderr}"
    return parse_json_output(proc.stdout)
