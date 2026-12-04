"""ik_solver.py — Unified IK and weapon-grip solver across R6 (R6_IK.blend), R15, and custom rigs.

Primary R6 path:
    Drives ``assets/rigs/R6_IK.blend`` directly via its real animator controller layer
    (``Main Controller``, ``Body``, ``Head.001``, ``Arm.R``, ``Arm.L``, ``Foot.R``,
    ``Foot.L`` with ``SoftIK.L/R = 2`` and ``FK = False``).

Tier 0 CPU fallback (``solve_r6_softik_cpu``):
    Calibrated directly against ``R6_IK.blend``'s evaluated deform transforms (``hip_anchor``
    offset + ``ik_knee_swing.d_phi`` + ``Bone.005/006`` DAMPED_TRACK aim), matching
    Blender's evaluated rig within < 0.01 studs/deg without requiring Blender.

Also provides:
    - ``solve_two_bone_ik``: analytic law-of-cosines 2-bone IK with pole vectors,
      soft-extension damping (no knee/elbow pops), and floor foot lock (R15).
    - ``solve_fabrik``: multi-joint FABRIK with optional cone limits & pole bias (custom/creature rigs).
    - ``solve_two_hand_grip``: exact two-handed weapon-grip constraint solver across R6/R15/custom.
"""

from __future__ import annotations

import copy
import json
import math
import os
import shutil
import subprocess
import tempfile
from typing import Any

import numpy as np

import clip as C
import rig_schema as RS

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))

# Calibrated from R6_IK.blend rest pose evaluation (Uleg.R / Uleg.L head in Body space)
_R6_HIP_ANCHOR_BLENDER = {
    "Right Leg": np.array([0.50498354, 0.02198775, 2.0638473], dtype=float),
    "Left Leg": np.array([-0.50498354, 0.02198775, 2.0638473], dtype=float),
}
_R6_ULEG_RADIUS = 0.117887
_R6_IK_BONE_AXIS = {
    "Right Leg": np.array([0.0, 0.0112, 0.999937], dtype=float),
    "Left Leg": np.array([0.0, 0.0112, 0.999937], dtype=float),
}
_R6_LEG_MAP = (
    ("Right Leg", "right_foot", "Foot.R", 0.5),
    ("Left Leg", "left_foot", "Foot.L", -0.5),
)


def _unit(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=float)
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-9 else np.zeros_like(v)


def _rot_axis(axis: np.ndarray | list[float], deg: float) -> np.ndarray:
    a = math.radians(deg)
    ax = _unit(np.asarray(axis, dtype=float))
    if float(np.linalg.norm(ax)) < 1e-9:
        return np.eye(3, dtype=float)
    x, y, z = ax
    c, s, t = math.cos(a), math.sin(a), 1.0 - math.cos(a)
    return np.array(
        [
            [t * x * x + c, t * x * y - s * z, t * x * z + s * y],
            [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
            [t * x * z - s * y, t * y * z + s * x, t * z * z + c],
        ],
        dtype=float,
    )


def _arc(a: np.ndarray | list[float], b: np.ndarray | list[float]) -> np.ndarray:
    """Shortest 3x3 rotation taking direction a onto direction b."""
    ua = _unit(np.asarray(a, dtype=float))
    ub = _unit(np.asarray(b, dtype=float))
    if float(np.linalg.norm(ua)) < 1e-9 or float(np.linalg.norm(ub)) < 1e-9:
        return np.eye(3, dtype=float)
    v = np.cross(ua, ub)
    s = float(np.linalg.norm(v))
    c = float(np.clip(np.dot(ua, ub), -1.0, 1.0))
    if s < 1e-9:
        if c > 0.0:
            return np.eye(3, dtype=float)
        perp = np.cross(ua, [1.0, 0.0, 0.0] if abs(ua[0]) < 0.9 else [0.0, 1.0, 0.0])
        return _rot_axis(perp, 180.0)
    return _rot_axis(v, math.degrees(math.atan2(s, c)))


def _m4(R: np.ndarray | None = None, t: np.ndarray | None = None) -> np.ndarray:
    M = np.eye(4, dtype=float)
    if R is not None:
        M[:3, :3] = R
    if t is not None:
        M[:3, 3] = t
    return M


def _about(pivot: np.ndarray, R: np.ndarray, move: np.ndarray | None = None) -> np.ndarray:
    mv = np.zeros(3, dtype=float) if move is None else np.asarray(move, dtype=float)
    return _m4(None, pivot + mv) @ _m4(R) @ _m4(None, -pivot)


def _eval_ease(name: str, u: float) -> float:
    u = min(1.0, max(0.0, float(u)))
    key = str(name or "bezier").lower()
    if key == "linear":
        return u
    if key == "constant":
        return 0.0 if u < 1.0 else 1.0
    if key == "bezier":
        return u * u * (3.0 - 2.0 * u)
    kind, _, way = key.partition("_")
    way = way or "inout"

    def curve(t: float) -> float:
        if kind == "sine":
            return 1.0 - math.cos(t * math.pi / 2.0)
        if kind == "quad":
            return t * t
        if kind == "cubic":
            return t * t * t
        if kind == "quart":
            return t ** 4
        if kind == "quint":
            return t ** 5
        if kind == "expo":
            return 0.0 if t <= 0.0 else 2.0 ** (10.0 * (t - 1.0))
        if kind == "circ":
            return 1.0 - math.sqrt(max(0.0, 1.0 - t * t))
        if kind == "back":
            c1 = 1.70158
            return (c1 + 1.0) * t * t * t - c1 * t * t
        return t * t * (3.0 - 2.0 * t)

    if way == "in":
        return curve(u)
    if way == "out":
        return 1.0 - curve(1.0 - u)
    if u < 0.5:
        return curve(2.0 * u) / 2.0
    return 1.0 - curve(2.0 - 2.0 * u) / 2.0


# ---------------------------------------------------------------------------
# Blender Discovery & Primary R6_IK.blend Driver
# ---------------------------------------------------------------------------

def find_blender() -> str | None:
    """Locate Blender executable if installed locally (None in Tier 0 environments)."""
    env = os.environ.get("BLENDER_BIN")
    if env and os.path.isfile(env):
        return env
    which = shutil.which("blender")
    if which:
        return which
    for ver in ("Blender 5.2", "Blender 4.5", "Blender 4.4", "Blender 4.2", "Blender 4.1"):
        cand = os.path.join("C:\\Program Files\\Blender Foundation", ver, "blender.exe")
        if os.path.isfile(cand):
            return cand
    return None


def _has_root_travel(pose_spec: dict[str, Any]) -> bool:
    """Return True if any key specifies non-trivial HumanoidRootPart travel or yaw."""
    for k in pose_spec.get("keys") or []:
        r = k.get("root") or {}
        pos = r.get("pos") or (0.0, 0.0, 0.0)
        turn = float(r.get("turn", 0.0))
        if abs(turn) > 0.5 or any(abs(float(v)) > 0.05 for v in pos):
            return True
    return False


def _sample_root_track_char(pose_spec: dict[str, Any], f_end: int, fps: int) -> list[list[float]]:
    """Sample character-space root transform [qx, qy, qz, qw, px, py, pz] per frame."""
    keys = _merge_r6_keys(pose_spec, fps)
    out: list[list[float]] = []
    for f in range(f_end + 1):
        fc = max(keys[0]["f"], min(keys[-1]["f"], float(f)))
        cur = keys[-1]
        for a, b in zip(keys, keys[1:]):
            if a["f"] <= fc <= b["f"]:
                span = max(b["f"] - a["f"], 1e-9)
                u = _eval_ease(a.get("ease", "bezier"), (fc - a["f"]) / span)
                cur = _interp_dict(a, b, u)
                break
        r = cur.get("root") or {}
        rp = RS.stage_to_char(r.get("pos", [0.0, 0.0, 0.0]))
        r_turn = float(r.get("turn", 0.0))
        rq = C.mat_quat(_rot_axis([0.0, 1.0, 0.0], -r_turn)) if abs(r_turn) > 1e-4 else [0.0, 0.0, 0.0, 1.0]
        out.append([round(float(v), 6) for v in rq] + [round(float(rp[0]), 5), round(float(rp[1]), 5), round(float(rp[2]), 5)])
    return out


def _restore_event_by_and_root(
    clip: dict[str, Any],
    pose_spec: dict[str, Any],
) -> dict[str, Any]:
    """Restore `by` metadata dropped by `pose_r6.py` and populate `clip['root']` if travel exists."""
    fps = int(clip.get("fps") or pose_spec.get("fps") or 60)
    spec_evs = pose_spec.get("events") or []
    clip_evs = clip.get("events") or []
    for ce in clip_evs:
        if "by" in ce:
            continue
        ct = float(ce.get("t", 0.0))
        best = None
        best_dt = 1e9
        for se in spec_evs:
            if se.get("name") != ce.get("name") or "by" not in se:
                continue
            st = float(se["f"]) / fps if "f" in se else float(se.get("t", 0.0))
            if abs(st - ct) < best_dt:
                best_dt = abs(st - ct)
                best = se
        if best is not None and best_dt <= 0.15:
            ce["by"] = best["by"]

    n = len(clip.get("times") or [])
    if n >= 2 and _has_root_travel(pose_spec) and not clip.get("root"):
        root_tr = _sample_root_track_char(pose_spec, n - 1, fps)
        clip["root"] = root_tr
        # Remove root world delta from Torso frames so HumanoidRootPart carries travel without doubling it
        t_frames = (clip.get("joints") or {}).get("Torso", {}).get("frames")
        if isinstance(t_frames, list) and len(t_frames) == len(root_tr):
            for i in range(len(root_tr)):
                R_root = C.quat_mat(root_tr[i][:4])
                p_root = np.asarray(root_tr[i][4:7], dtype=float)
                R_tw = C.quat_mat(t_frames[i][:4])
                p_tw = np.asarray(t_frames[i][4:7], dtype=float)
                R_tl = R_root.T @ R_tw
                p_tl = R_root.T @ (p_tw - p_root)
                t_frames[i] = [round(float(v), 6) for v in C.mat_quat(R_tl)] + [round(float(v), 6) for v in p_tl]
    return clip


def _mirror_pose_spec_x(pose_spec: dict[str, Any]) -> dict[str, Any]:
    """Mirror a left-handed R6 pose_spec to right-handed for canonical Blender `pose_r6.py` baking."""
    out = copy.deepcopy(pose_spec)
    for k in out.get("keys") or []:
        if "root" in k and isinstance(k["root"], dict):
            if "pos" in k["root"]:
                k["root"]["pos"][0] = -float(k["root"]["pos"][0])
            if "turn" in k["root"]:
                k["root"]["turn"] = -float(k["root"]["turn"])
        if "body" in k and isinstance(k["body"], dict):
            if "pos" in k["body"]:
                k["body"]["pos"][0] = -float(k["body"]["pos"][0])
            for fld in ("turn", "tilt"):
                if fld in k["body"]:
                    k["body"][fld] = -float(k["body"][fld])
        if "head" in k and isinstance(k["head"], dict):
            if "look" in k["head"]:
                k["head"]["look"][0] = -float(k["head"]["look"][0])
            if "tilt" in k["head"]:
                k["head"]["tilt"] = -float(k["head"]["tilt"])
        ra, la = copy.deepcopy(k.get("right_arm")), copy.deepcopy(k.get("left_arm"))
        for arm in (ra, la):
            if isinstance(arm, dict):
                if "hand" in arm:
                    arm["hand"][0] = -float(arm["hand"][0])
                if "aim" in arm:
                    arm["aim"][0] = -float(arm["aim"][0])
                if "blade" in arm:
                    arm["blade"][0] = -float(arm["blade"][0])
        if ra is not None or la is not None:
            k["right_arm"], k["left_arm"] = la, ra
        rf, lf = copy.deepcopy(k.get("right_foot")), copy.deepcopy(k.get("left_foot"))
        for ft in (rf, lf):
            if isinstance(ft, dict):
                if "at" in ft:
                    ft["at"][0] = -float(ft["at"][0])
                if "turn" in ft:
                    ft["turn"] = -float(ft["turn"])
        if rf is not None or lf is not None:
            k["right_foot"], k["left_foot"] = lf, rf
    return out


def _mirror_clip_x(clip: dict[str, Any]) -> dict[str, Any]:
    """Mirror an evaluated R6 clip across character X (YZ plane)."""
    out = copy.deepcopy(clip)
    joints = out.get("joints") or {}
    swap_map = {
        "Right Arm": "Left Arm",
        "Left Arm": "Right Arm",
        "Right Leg": "Left Leg",
        "Left Leg": "Right Leg",
    }

    def _mq(f: list[float]) -> list[float]:
        # S @ R @ S with S = diag(-1, 1, 1) negates qy, qz and px
        return [round(float(f[0]), 6), round(-float(f[1]), 6), round(-float(f[2]), 6), round(float(f[3]), 6),
                round(-float(f[4]), 6), round(float(f[5]), 6), round(float(f[6]), 6)]

    new_joints: dict[str, Any] = {}
    for jn, jdata in joints.items():
        dst = swap_map.get(jn, jn)
        fr = jdata.get("frames") or []
        new_joints[dst] = {**jdata, "frames": [_mq(f) for f in fr]}
    out["joints"] = new_joints

    if isinstance(out.get("root"), list):
        out["root"] = [_mq(f) for f in out["root"]]
    sw = out.get("sword")
    if isinstance(sw, dict):
        for k in ("tip", "grip_path", "edge"):
            if isinstance(sw.get(k), list):
                sw[k] = [[round(-float(p[0]), 4), round(float(p[1]), 4), round(float(p[2]), 4)] for p in sw[k]]
    return out


def solve_r6_blend(
    pose_spec: dict[str, Any],
    out_clip_path: str | None = None,
    save_blend_path: str | None = None,
    root: str = ROOT,
    blender_bin: str | None = None,
) -> dict[str, Any]:
    """Run ``assets/rigs/R6_IK.blend`` headless via ``kit/anim/pose_r6.py`` and return clip dict."""
    base_root = root or ROOT
    bl = blender_bin or find_blender()
    if bl is None:
        raise FileNotFoundError("Blender binary not found; use solve_r6_softik_cpu for Tier 0")
    blend_file = os.path.join(base_root, "assets", "rigs", "R6_IK.blend")
    pose_script = os.path.join(base_root, "kit", "anim", "pose_r6.py")
    if not os.path.isfile(blend_file):
        raise FileNotFoundError(f"Canonical R6 rig missing: {blend_file}")

    needs_mirror = any(
        (k.get("right_arm") == "hilt") or (isinstance(k.get("right_arm"), dict) and "on_blade" in k["right_arm"])
        or (isinstance(k.get("left_arm"), dict) and "blade" in k["left_arm"])
        for k in pose_spec.get("keys") or []
    )
    run_spec = _mirror_pose_spec_x(pose_spec) if needs_mirror else pose_spec

    with tempfile.TemporaryDirectory() as tmp:
        spec_path = os.path.join(tmp, "spec.pose.json")
        clip_path = out_clip_path or os.path.join(tmp, "out.clip.json")
        with open(spec_path, "w", encoding="utf-8") as fh:
            json.dump(run_spec, fh)
        cmd = [
            bl,
            "-b",
            blend_file,
            "--disable-autoexec",
            "--python-exit-code",
            "2",
            "-P",
            pose_script,
            "--",
            spec_path,
            "--out",
            clip_path,
        ]
        if save_blend_path:
            cmd += ["--save", save_blend_path]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0 or not os.path.isfile(clip_path):
            raise RuntimeError(
                f"pose_r6.py failed (rc={proc.returncode}): {proc.stdout[-800:]}\n{proc.stderr[-800:]}"
            )
        with open(clip_path, encoding="utf-8") as fh:
            baked = json.load(fh)
        if needs_mirror:
            baked = _mirror_clip_x(baked)
        return _restore_event_by_and_root(baked, pose_spec)


# ---------------------------------------------------------------------------
# Calibrated Tier 0 CPU R6 SoftIK Fallback (calibrated to R6_IK.blend)
# ---------------------------------------------------------------------------

def _body_rot_blender(b: dict[str, Any]) -> np.ndarray:
    return (
        _rot_axis([0.0, 0.0, 1.0], -float(b.get("turn", 0.0)))
        @ _rot_axis([1.0, 0.0, 0.0], -float(b.get("lean", 0.0)))
        @ _rot_axis([0.0, 1.0, 0.0], float(b.get("tilt", 0.0)))
    )


def _grip_dir_blender(pitch_deg: float) -> np.ndarray:
    a = math.radians(pitch_deg)
    return np.array([0.0, math.cos(a), -math.sin(a)], dtype=float)


def _solve_r6_arm_blender(
    side: str,
    D_body: np.ndarray,
    target: np.ndarray | None,
    blade: np.ndarray | None = None,
    grip_pitch: float = 0.0,
    aim: np.ndarray | None = None,
    lock: str = "blade",
    stretch: float = RS.R6_ARM_STRETCH,
) -> tuple[np.ndarray, np.ndarray, float | None, float]:
    Rb = D_body[:3, :3]
    piv = (D_body @ np.append(RS.R6_PIVOT_BLENDER[side], 1.0))[:3]
    h0 = RS.R6_HAND_BLENDER[side] - RS.R6_PIVOT_BLENDER[side]
    if aim is not None:
        want, dist = _unit(aim), RS.R6_ARM_REACH
    else:
        assert target is not None
        v = target - piv
        dist = float(np.linalg.norm(v))
        want = _unit(v)
    if blade is not None and lock == "blade":
        B = _unit(blade)
        phi = math.acos(max(-1.0, min(1.0, float(np.dot(_unit(h0), _grip_dir_blender(grip_pitch))))))
        side_dir = want - float(np.dot(want, B)) * B
        if float(np.linalg.norm(side_dir)) < 1e-6:
            side_dir = np.cross(B, [0.0, 0.0, 1.0]) if abs(B[2]) < 0.9 else np.cross(B, [1.0, 0.0, 0.0])
        want = _unit(math.cos(phi) * B + math.sin(phi) * _unit(side_dir))
        dist = float(np.dot(target - piv, want)) if target is not None else RS.R6_ARM_REACH
    R = _arc(h0, want)
    err = None
    if blade is not None:
        g = R @ _grip_dir_blender(grip_pitch)
        u = g - float(np.dot(g, want)) * want
        w = _unit(blade) - float(np.dot(_unit(blade), want)) * want
        if float(np.linalg.norm(u)) > 1e-6 and float(np.linalg.norm(w)) > 1e-6:
            ang = math.degrees(math.atan2(float(np.dot(np.cross(u, w), want)), float(np.dot(u, w))))
            R = _rot_axis(want, ang) @ R
        got = R @ _grip_dir_blender(grip_pitch)
        err = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(_unit(got), _unit(blade)))))))
    slide = want * min(max(dist - RS.R6_ARM_REACH, 0.0), stretch)
    gap = max(dist - RS.R6_ARM_REACH - stretch, 0.0)
    return Rb.T @ R, Rb.T @ slide, err, gap


def solve_r6_leg_softik_blender(
    side: str,
    D_body: np.ndarray,
    D_root: np.ndarray,
    foot_spec: dict[str, Any],
    schema: RigSchema | None = None,
) -> np.ndarray:
    """Solve one R6 leg's Blender-space delta matrix ``D_leg`` matching ``R6_IK.blend`` SoftIK."""
    schema = schema or RS.load_schema("R6")
    ctrl = "Foot.R" if side == "Right Leg" else "Foot.L"
    sx = 0.5 if side == "Right Leg" else -0.5
    at_stage = foot_spec.get("at", [sx, 0.0])
    lift = float(foot_spec.get("lift", 0.0))
    turn = float(foot_spec.get("turn", 0.0))

    at_bl = np.array([float(at_stage[0]), float(at_stage[1]), lift], dtype=float)
    R_foot = _rot_axis([0.0, 0.0, 1.0], -turn)
    D_foot = D_root @ _about(RS.R6_FOOT_REST_BLENDER[ctrl], R_foot, at_bl - RS.R6_FOOT_REST_BLENDER[ctrl])

    foot_sole = (D_foot @ np.array([sx, 0.0, 0.0, 1.0]))[:3]
    knee_pos = (D_foot @ np.array([sx, 1.0, 1.0, 1.0]))[:3]
    hip_anchor = (D_body @ np.append(_R6_HIP_ANCHOR_BLENDER[side], 1.0))[:3]

    d_vec = foot_sole - hip_anchor
    dist = float(np.linalg.norm(d_vec))
    u_dir = _unit(d_vec) if dist > 1e-6 else np.array([0.0, 0.0, -1.0], dtype=float)

    d_phi = None
    if schema.r6_ik_spec and "ik_knee_swing" in schema.r6_ik_spec:
        d_phi = np.asarray(schema.r6_ik_spec["ik_knee_swing"]["d_phi"], dtype=float)
    if d_phi is not None and len(d_phi) > 0:
        phi = math.radians(float(np.interp(dist, d_phi[:, 0], d_phi[:, 1])))
        pole = knee_pos - hip_anchor
        pole_perp = pole - float(np.dot(pole, u_dir)) * u_dir
        if float(np.linalg.norm(pole_perp)) < 1e-6:
            pole_perp = D_foot[:3, 1] - float(np.dot(D_foot[:3, 1], u_dir)) * u_dir
        pole_perp = _unit(pole_perp)
        uleg_target = hip_anchor + _R6_ULEG_RADIUS * (math.cos(phi) * u_dir + math.sin(phi) * pole_perp)
    else:
        uleg_target = hip_anchor

    y0 = D_foot[:3, :3] @ _R6_IK_BONE_AXIS[side]
    want = _unit(uleg_target - foot_sole)
    R_dt = _arc(y0, want)
    R_leg = R_dt @ D_foot[:3, :3]

    # Deform bone delta relative to rest [sx, 0, 1.0] (center) and [sx, 0, 0] (sole):
    rest_sole = np.array([sx, 0.0, 0.0], dtype=float)
    return _m4(None, foot_sole) @ _m4(R_leg) @ _m4(None, -rest_sole)


def _limb_rot_blender(side: str, limb: dict[str, Any]) -> np.ndarray:
    sign = 1.0 if side.startswith("Left") else -1.0
    return (
        _rot_axis([0.0, 1.0, 0.0], sign * float(limb.get("out", 0.0)))
        @ _rot_axis([1.0, 0.0, 0.0], float(limb.get("swing", 0.0)))
        @ _rot_axis([0.0, 0.0, 1.0], float(limb.get("twist", 0.0)))
    )


def _merge_r6_keys(spec: dict[str, Any], fps: int) -> list[dict[str, Any]]:
    rest = {
        "root": {"pos": [0.0, 0.0, 0.0], "turn": 0.0},
        "body": {"pos": [0.0, 0.0, 0.0], "lean": 0.0, "turn": 0.0, "tilt": 0.0},
        "head": {"look": [0.0, 0.0, 1.0], "tilt": 0.0},
        "right_arm": {"aim": [0.316, -0.949, 0.0]},
        "left_arm": {"aim": [-0.316, -0.949, 0.0]},
        "right_foot": {"at": [0.5, 0.0], "lift": 0.0, "turn": 0.0},
        "left_foot": {"at": [-0.5, 0.0], "lift": 0.0, "turn": 0.0},
        "right_leg": {"swing": 0.0, "out": 0.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
        "left_leg": {"swing": 0.0, "out": 0.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]},
        "ease": "bezier",
    }
    placement = ("hand", "aim", "rot", "swing", "on_blade")
    swing_fields = ("swing", "out", "twist", "slide")
    out: list[dict[str, Any]] = []
    prev = rest
    for k in sorted(spec["keys"], key=lambda x: float(x["f"]) if "f" in x else float(x["t"]) * fps):
        cur = json.loads(json.dumps(prev))
        for field, value in k.items():
            if field in ("f", "t"):
                continue
            if isinstance(value, dict) and isinstance(cur.get(field), dict) and field in (
                "root", "body", "head", "right_foot", "left_foot", "right_leg", "left_leg"
            ):
                cur[field].update(value)
            elif isinstance(value, dict) and isinstance(cur.get(field), dict) and field in ("right_arm", "left_arm"):
                if any(f in value for f in placement):
                    for f in placement + swing_fields:
                        cur[field].pop(f, None)
                cur[field].update(value)
            else:
                cur[field] = value
        cur["f"] = float(k["f"]) if "f" in k else float(k["t"]) * fps
        out.append(cur)
        prev = cur
    return out


def _interp_dict(a: Any, b: Any, u: float) -> Any:
    if isinstance(a, dict) and isinstance(b, dict):
        out = {}
        for k in set(a) | set(b):
            if k in a and k in b:
                out[k] = _interp_dict(a[k], b[k], u)
            else:
                out[k] = a.get(k, b.get(k))
        return out
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [float(x) * (1.0 - u) + float(y) * u for x, y in zip(a, b)]
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return float(a) * (1.0 - u) + float(b) * u
    return a if u < 0.5 else b


def solve_r6_softik_cpu(
    pose_spec: dict[str, Any],
    schema: RigSchema | None = None,
    root: str = ROOT,
) -> dict[str, Any]:
    """Tier 0 CPU fallback calibrated directly against ``R6_IK.blend`` transforms.

    Evaluates controller poses per frame using the exact stage->Blender convention and
    ``R6_IK.blend`` SoftIK leg pinning (or FK legs if ``legs == "fk"``), returning a
    neutral R6 clip compatible with ``clip.py``.
    """
    schema = schema or RS.load_schema("R6", root=root or ROOT)
    fps = int(pose_spec.get("fps", 60))
    keys = _merge_r6_keys(pose_spec, fps)
    if not keys:
        raise ValueError("solve_r6_softik_cpu: pose_spec contains no keys")

    legs_mode = str(pose_spec.get("legs", "ik")).lower()
    stretch = float(pose_spec.get("arm_stretch", RS.R6_ARM_STRETCH))
    sword = pose_spec.get("sword")
    gp = float(sword.get("grip_pitch", 0.0)) if sword else 0.0
    spacing = float(sword.get("spacing", 0.75)) if sword else 0.75
    blade_len = float(sword.get("blade", 4.2)) if sword else 0.0
    offsets = pose_spec.get("offsets") or {}

    f_end = int(math.ceil(keys[-1]["f"] - 1e-6))
    times = [round(f / fps, 6) for f in range(f_end + 1)]
    deform_names = [p for p in RS.R6_PARTS if p != "HumanoidRootPart"]
    frames: dict[str, list[list[float]]] = {n: [] for n in deform_names}
    tips: list[list[float]] = []
    grips: list[list[float]] = []
    edges: list[list[float]] = []

    def sample_key(f_query: float) -> dict[str, Any]:
        fc = max(keys[0]["f"], min(keys[-1]["f"], f_query))
        for a, b in zip(keys, keys[1:]):
            if a["f"] <= fc <= b["f"]:
                span = max(b["f"] - a["f"], 1e-9)
                u = _eval_ease(a.get("ease", "bezier"), (fc - a["f"]) / span)
                return _interp_dict(a, b, u)
        return keys[-1]

    arm_lag = float(offsets.get("arms", 0.0))
    head_lag = float(offsets.get("head", 0.0))

    for f in range(f_end + 1):
        k_body = sample_key(float(f))
        k_arm = sample_key(float(f) - arm_lag) if arm_lag else k_body
        k_head = sample_key(float(f) - head_lag) if head_lag else k_body

        r = k_body.get("root") or {}
        D_root = _about(
            np.zeros(3, dtype=float),
            _rot_axis([0.0, 0.0, 1.0], -float(r.get("turn", 0.0))),
            RS.stage_to_blender(r.get("pos", [0.0, 0.0, 0.0])),
        )
        b = k_body["body"]
        D_body = D_root @ _about(
            RS.R6_PIVOT_BLENDER["Torso"],
            _body_rot_blender(b),
            RS.stage_to_blender(b.get("pos", [0.0, 0.0, 0.0])),
        )

        # Head
        h = k_head["head"]
        look = h.get("look")
        if look is None:
            R_head = np.eye(3, dtype=float)
        else:
            d_look = _unit(D_root[:3, :3] @ RS.stage_to_blender(look))
            yaw = math.degrees(math.atan2(-d_look[0], d_look[1]))
            pitch = math.degrees(math.asin(max(-1.0, min(1.0, d_look[2]))))
            R_hw = (
                _rot_axis([0.0, 0.0, 1.0], yaw)
                @ _rot_axis([1.0, 0.0, 0.0], pitch)
                @ _rot_axis([0.0, 1.0, 0.0], float(h.get("tilt", 0.0)))
            )
            R_head = D_body[:3, :3].T @ R_hw
        D_head = D_body @ _about(RS.R6_PIVOT_BLENDER["Head"], R_head)

        # Right arm & Left arm (handling left-handed primary + "hilt" / {"on_blade": d} on either side)
        ra = k_arm["right_arm"]
        la = k_arm["left_arm"]
        right_held = ra == "hilt" or (isinstance(ra, dict) and "on_blade" in ra)
        left_primary = (isinstance(la, dict) and "blade" in la) or right_held

        def _solve_free_arm(arm_name: str, spec_a: Any) -> tuple[np.ndarray, np.ndarray]:
            if isinstance(spec_a, dict) and "swing" in spec_a:
                return _limb_rot_blender(arm_name, spec_a), RS.stage_to_blender(spec_a.get("slide", [0.0, 0.0, 0.0]))
            if isinstance(spec_a, dict) and "rot" in spec_a:
                return RS.rot_char_to_blender(C.euler_mat(tuple(float(v) for v in spec_a["rot"]))), np.zeros(3, dtype=float)
            tgt = (D_root @ np.append(RS.stage_to_blender(spec_a["hand"]), 1.0))[:3] if isinstance(spec_a, dict) and "hand" in spec_a else None
            aim = D_root[:3, :3] @ RS.stage_to_blender(spec_a["aim"]) if isinstance(spec_a, dict) and "aim" in spec_a and tgt is None else None
            bld = D_root[:3, :3] @ RS.stage_to_blender(spec_a["blade"]) if (sword and isinstance(spec_a, dict) and "blade" in spec_a) else None
            lock = str(spec_a.get("lock", "blade" if bld is not None else "hand")) if isinstance(spec_a, dict) else "hand"
            Rr, sl, _, _ = _solve_r6_arm_blender(arm_name, D_body, tgt, bld, gp, aim, lock, stretch=stretch)
            return Rr, sl

        if left_primary:
            Rr_l, sl_l = _solve_free_arm("Left Arm", la)
            D_la = D_body @ _about(RS.R6_PIVOT_BLENDER["Left Arm"], Rr_l, sl_l)
            if right_held:
                along = -spacing if ra == "hilt" else float(ra["on_blade"])
                l_hand = (D_la @ np.append(RS.R6_HAND_BLENDER["Left Arm"], 1.0))[:3]
                l_blade = _unit(D_la[:3, :3] @ _grip_dir_blender(gp))
                tgt_r = l_hand + l_blade * along
                Rr_r, sl_r, _, _ = _solve_r6_arm_blender("Right Arm", D_body, tgt_r, None, 0.0, None, "hand", stretch=stretch)
            else:
                Rr_r, sl_r = _solve_free_arm("Right Arm", ra)
            D_ra = D_body @ _about(RS.R6_PIVOT_BLENDER["Right Arm"], Rr_r, sl_r)
            primary_D = D_la
            primary_arm_name = "Left Arm"
        else:
            Rr_r, sl_r = _solve_free_arm("Right Arm", ra)
            D_ra = D_body @ _about(RS.R6_PIVOT_BLENDER["Right Arm"], Rr_r, sl_r)
            is_hilt = la == "hilt" or (isinstance(la, dict) and "on_blade" in la)
            if is_hilt:
                along = -spacing if la == "hilt" else float(la["on_blade"])
                r_hand = (D_ra @ np.append(RS.R6_HAND_BLENDER["Right Arm"], 1.0))[:3]
                r_blade = _unit(D_ra[:3, :3] @ _grip_dir_blender(gp))
                tgt_l = r_hand + r_blade * along
                Rr_l, sl_l, _, _ = _solve_r6_arm_blender("Left Arm", D_body, tgt_l, None, 0.0, None, "hand", stretch=stretch)
            else:
                Rr_l, sl_l = _solve_free_arm("Left Arm", la)
            D_la = D_body @ _about(RS.R6_PIVOT_BLENDER["Left Arm"], Rr_l, sl_l)
            primary_D = D_ra
            primary_arm_name = "Right Arm"

        # Legs
        if legs_mode == "fk":
            D_rl = D_body @ _about(
                RS.R6_PIVOT_BLENDER["Right Leg"],
                _limb_rot_blender("Right Leg", k_body["right_leg"]),
                RS.stage_to_blender(k_body["right_leg"].get("slide", [0.0, 0.0, 0.0])),
            )
            D_ll = D_body @ _about(
                RS.R6_PIVOT_BLENDER["Left Leg"],
                _limb_rot_blender("Left Leg", k_body["left_leg"]),
                RS.stage_to_blender(k_body["left_leg"].get("slide", [0.0, 0.0, 0.0])),
            )
        else:
            D_rl = solve_r6_leg_softik_blender("Right Leg", D_body, D_root, k_body["right_foot"], schema=schema)
            D_ll = solve_r6_leg_softik_blender("Left Leg", D_body, D_root, k_body["left_foot"], schema=schema)

        emit_root = _has_root_travel(pose_spec)
        deltas = {
            "HumanoidRootPart": D_root if emit_root else np.eye(4, dtype=float),
            "Torso": D_body,
            "Head": D_head,
            "Right Arm": D_ra,
            "Left Arm": D_la,
            "Right Leg": D_rl,
            "Left Leg": D_ll,
        }
        # Express each part in parent-relative character space (matching pose_r6.sample:
        # arm.data.bones[n].matrix_local[:3, 3] == RS.R6_PIVOT_BLENDER[n])
        for n in deform_names:
            par = "HumanoidRootPart" if n == "Torso" else "Torso"
            Dp, Dn = deltas[par], deltas[n]
            rp = Dp[:3, :3]
            rn = Dn[:3, :3]
            R_bl = rp.T @ rn
            rest_p = RS.R6_PIVOT_BLENDER.get(par, RS.R6_HRP_BLENDER)
            rest_n = RS.R6_PIVOT_BLENDER[n]
            pose_p = (Dp @ np.append(rest_p, 1.0))[:3]
            pose_n = (Dn @ np.append(rest_n, 1.0))[:3]
            predicted = pose_p + rp @ (rest_n - rest_p)
            off_bl = rp.T @ (pose_n - predicted)
            R_ch = RS.rot_blender_to_char(R_bl)
            p_ch = RS.P3_BLENDER_TO_CHAR @ off_bl
            frames[n].append([round(float(v), 6) for v in C.mat_quat(R_ch)] + [round(float(v), 6) for v in p_ch])

        if sword is not None:
            D_root_inv = np.linalg.inv(D_root) if emit_root else np.eye(4, dtype=float)
            D_sw = D_root_inv @ primary_D
            hand = (D_sw @ np.append(RS.R6_HAND_BLENDER[primary_arm_name], 1.0))[:3]
            d_bl = _unit(D_sw[:3, :3] @ _grip_dir_blender(gp))
            g_bl = hand - d_bl * (spacing / 2.0)
            tip_bl = hand + d_bl * (blade_len + 0.36)
            edge_bl = _unit(-(D_sw[:3, :3] @ _rot_axis([1.0, 0.0, 0.0], -gp))[:, 2])
            grips.append([round(float(v), 4) for v in RS.blender_to_char(g_bl)])
            tips.append([round(float(v), 4) for v in RS.blender_to_char(tip_bl)])
            edges.append([round(float(v), 4) for v in RS.P3_BLENDER_TO_CHAR @ edge_bl])

    joints = {
        n: {"frames": fr}
        for n, fr in frames.items()
        if any(abs(f[3]) < 0.9999999 or any(abs(v) > 1e-4 for v in f[4:7]) for f in fr)
    }
    if pose_spec.get("only"):
        only = set(pose_spec["only"])
        joints = {n: j for n, j in joints.items() if n in only}

    events = []
    for e in pose_spec.get("events") or []:
        t = float(e["f"]) / fps if "f" in e else float(e["t"])
        ev_item: dict[str, Any] = {"name": e["name"], "t": round(t, 6)}
        if "by" in e:
            ev_item["by"] = e["by"]
        if "value" in e:
            ev_item["value"] = e["value"]
        events.append(ev_item)

    clip: dict[str, Any] = {
        "schema": 1,
        "name": pose_spec.get("name", "r6_cpu_pose"),
        "rig": "R6",
        "fps": fps,
        "duration": times[-1],
        "loop": bool(pose_spec.get("loop", False)),
        "priority": pose_spec.get("priority", "Action"),
        "joints": joints,
        "times": times,
        "events": events,
        "source": {"kind": "ik_solver_cpu", "rig_ref": "assets/rigs/R6_IK.blend"},
    }
    if _has_root_travel(pose_spec):
        clip["root"] = _sample_root_track_char(pose_spec, f_end, fps)
    if sword is not None:
        clip["sword"] = {
            "length": blade_len + 0.36 + spacing / 2.0,
            "grip": spacing,
            "tip": tips,
            "grip_path": grips,
            "edge": edges,
        }
        if sword.get("kind"):
            clip["sword"]["kind"] = str(sword["kind"])
    return clip


# ---------------------------------------------------------------------------
# R15 Analytic Two-Bone IK (Pole Vector + Soft Extension + Foot Lock)
# ---------------------------------------------------------------------------

def solve_two_bone_ik(
    root_pos: np.ndarray | list[float],
    target_pos: np.ndarray | list[float],
    len_upper: float,
    len_lower: float,
    pole_vec: np.ndarray | list[float] = (0.0, 0.0, -1.0),
    rest_upper_dir: np.ndarray | list[float] = (0.0, -1.0, 0.0),
    rest_lower_dir: np.ndarray | list[float] = (0.0, -1.0, 0.0),
    soft_clamp: float = 0.995,
    foot_floor_y: float | None = None,
) -> dict[str, Any]:
    """Analytic 2-bone IK solver with pole vector, soft-extension damping, and floor lock.

    Returns world-space rotations ``R_upper``, ``R_lower``, joint positions ``mid_pos``,
    ``end_pos``, and ``reach_error``.
    """
    p0 = np.asarray(root_pos, dtype=float)
    tgt = np.asarray(target_pos, dtype=float).copy()
    if foot_floor_y is not None and tgt[1] < float(foot_floor_y):
        tgt[1] = float(foot_floor_y)

    L1, L2 = float(len_upper), float(len_lower)
    total = L1 + L2
    min_reach = abs(L1 - L2) + 1e-4

    to_tgt = tgt - p0
    d_raw = float(np.linalg.norm(to_tgt))
    if d_raw < 1e-9:
        u_dir = _unit(np.asarray(rest_upper_dir, dtype=float))
    else:
        u_dir = to_tgt / d_raw

    # Soft extension damping near full reach prevents knee/elbow pops
    max_eff = total * float(soft_clamp)
    soft_start = total * 0.92
    if d_raw > soft_start:
        excess = (d_raw - soft_start) / max(total - soft_start, 1e-6)
        d = soft_start + (max_eff - soft_start) * math.tanh(excess)
    else:
        d = max(min_reach, d_raw)
    reach_err = max(0.0, d_raw - max_eff)

    cos_a = float(np.clip((L1 * L1 + d * d - L2 * L2) / (2.0 * L1 * d), -1.0, 1.0))
    sin_a = math.sqrt(max(0.0, 1.0 - cos_a * cos_a))

    pole = np.asarray(pole_vec, dtype=float)
    pole_perp = pole - float(np.dot(pole, u_dir)) * u_dir
    if float(np.linalg.norm(pole_perp)) < 1e-6:
        fallback = np.array([1.0, 0.0, 0.0], dtype=float) if abs(u_dir[0]) < 0.9 else np.array([0.0, 1.0, 0.0], dtype=float)
        pole_perp = np.cross(u_dir, fallback)
    pole_perp = _unit(pole_perp)

    mid_pos = p0 + L1 * (cos_a * u_dir + sin_a * pole_perp)
    end_pos = p0 + d * u_dir

    dir1 = _unit(mid_pos - p0)
    dir2 = _unit(end_pos - mid_pos)
    binorm = _unit(np.cross(dir1, pole_perp))
    if float(np.linalg.norm(binorm)) < 1e-6:
        binorm = np.cross(dir1, np.array([1.0, 0.0, 0.0], dtype=float))

    def _frame_rot(rest_d: np.ndarray | list[float], target_d: np.ndarray) -> np.ndarray:
        rd = _unit(np.asarray(rest_d, dtype=float))
        R_base = _arc(rd, target_d)
        # Align bend plane perpendicular (keep twist anchored to pole plane)
        ref_r = np.cross(rd, [0.0, 0.0, -1.0] if abs(rd[2]) < 0.9 else [1.0, 0.0, 0.0])
        ref_r = _unit(ref_r)
        got_b = R_base @ ref_r
        got_b -= float(np.dot(got_b, target_d)) * target_d
        want_b = pole_perp - float(np.dot(pole_perp, target_d)) * target_d
        if float(np.linalg.norm(got_b)) > 1e-6 and float(np.linalg.norm(want_b)) > 1e-6:
            got_b, want_b = _unit(got_b), _unit(want_b)
            ang = math.degrees(math.atan2(float(np.dot(np.cross(got_b, want_b), target_d)), float(np.dot(got_b, want_b))))
            R_base = _rot_axis(target_d, ang) @ R_base
        return R_base

    return {
        "R_upper": _frame_rot(rest_upper_dir, dir1),
        "R_lower": _frame_rot(rest_lower_dir, dir2),
        "mid_pos": mid_pos,
        "end_pos": end_pos,
        "reach_error": float(reach_err),
    }


# ---------------------------------------------------------------------------
# Custom / Creature FABRIK Solver
# ---------------------------------------------------------------------------

def solve_fabrik(
    joint_positions: list[np.ndarray] | np.ndarray,
    target_pos: np.ndarray | list[float],
    bone_lengths: list[float] | None = None,
    max_iters: int = 24,
    tol: float = 1e-4,
    pole_vec: np.ndarray | list[float] | None = None,
    cone_limits_deg: list[float] | None = None,
    fixed_root: bool = True,
) -> dict[str, Any]:
    """Multi-link FABRIK solver with optional per-joint cone constraints and pole stabilization."""
    pts = np.asarray(joint_positions, dtype=float).copy()
    n = len(pts)
    if n < 2:
        raise ValueError("solve_fabrik requires at least 2 joint positions")
    if bone_lengths is None:
        lengths = [float(np.linalg.norm(pts[i + 1] - pts[i])) for i in range(n - 1)]
    else:
        lengths = [float(x) for x in bone_lengths]
    if len(lengths) != n - 1:
        raise ValueError("bone_lengths must have length len(joint_positions) - 1")

    root0 = pts[0].copy()
    tgt = np.asarray(target_pos, dtype=float)
    total_len = sum(lengths)

    # Apply subtle pole nudge to intermediate joints so collinear rest poses bend naturally
    if pole_vec is not None and n > 2:
        pole = _unit(np.asarray(pole_vec, dtype=float))
        for i in range(1, n - 1):
            pts[i] = pts[i] + pole * (1e-3 * math.sin(math.pi * i / (n - 1)))

    if float(np.linalg.norm(tgt - root0)) >= total_len - 1e-6 and fixed_root:
        u = _unit(tgt - root0)
        for i in range(n - 1):
            pts[i + 1] = pts[i] + u * lengths[i]
    else:
        for _ in range(max_iters):
            if float(np.linalg.norm(pts[-1] - tgt)) <= tol:
                break
            # Backward pass: end -> root
            pts[-1] = tgt.copy()
            for i in range(n - 2, -1, -1):
                d = _unit(pts[i] - pts[i + 1])
                if float(np.linalg.norm(d)) < 1e-9:
                    d = np.array([0.0, -1.0, 0.0], dtype=float)
                pts[i] = pts[i + 1] + d * lengths[i]
            # Forward pass: root -> end
            if fixed_root:
                pts[0] = root0.copy()
            for i in range(n - 1):
                d = _unit(pts[i + 1] - pts[i])
                if float(np.linalg.norm(d)) < 1e-9:
                    d = np.array([0.0, -1.0, 0.0], dtype=float)
                if cone_limits_deg is not None and i > 0 and i < len(cone_limits_deg):
                    lim = math.radians(float(cone_limits_deg[i]))
                    prev_d = _unit(pts[i] - pts[i - 1])
                    ang = math.acos(float(np.clip(np.dot(prev_d, d), -1.0, 1.0)))
                    if ang > lim:
                        axis = np.cross(prev_d, d)
                        if float(np.linalg.norm(axis)) > 1e-9:
                            d = _rot_axis(axis, math.degrees(lim)) @ prev_d
                pts[i + 1] = pts[i] + d * lengths[i]

    rest_dirs = [_unit(np.asarray(joint_positions[i + 1], float) - np.asarray(joint_positions[i], float)) for i in range(n - 1)]
    rotations = [_arc(rest_dirs[i], _unit(pts[i + 1] - pts[i])) for i in range(n - 1)]
    residual = float(np.linalg.norm(pts[-1] - tgt))
    return {"positions": pts, "rotations": rotations, "residual": residual}


# ---------------------------------------------------------------------------
# Unified Two-Handed Weapon-Grip Constraint Solver
# ---------------------------------------------------------------------------

def solve_two_hand_grip(
    rig_type: str,
    torso_world: np.ndarray,
    primary_target: np.ndarray | list[float],
    blade_dir: np.ndarray | list[float],
    spacing: float = 0.75,
    grip_pitch: float = 0.0,
    on_blade_offset: float | None = None,
    arm_slide_max: float = 0.5,
    prev_facing: dict[str, np.ndarray] | None = None,
    twist_rate_deg: float = 15.0,
    schema: RigSchema | None = None,
) -> dict[str, Any]:
    """Solve both arms onto a weapon hilt/blade across R6, R15, or custom rigs (character space).

    Places the primary (right) hand at ``primary_target`` with exact blade alignment,
    solves the secondary (left) hand at ``primary_target + along * unit(blade_dir)``
    (where ``along = -spacing`` for hilt or ``on_blade_offset`` for half-sword/block),
    enforces continuous frame-to-frame arm facing, and clears torso intersection.
    """
    T = np.asarray(torso_world, dtype=float)
    Rt, pt = T[:3, :3], T[:3, 3]
    B = _unit(np.asarray(blade_dir, dtype=float))
    tgt_p = np.asarray(primary_target, dtype=float).copy()
    along = -float(spacing) if on_blade_offset is None else float(on_blade_offset)

    if str(rig_type).upper() == "R6":
        # Convert character-space torso & target into Blender frame for canonical R6 solve
        D_body = np.eye(4, dtype=float)
        D_body[:3, :3] = RS.rot_char_to_blender(Rt)
        D_body[:3, 3] = RS.char_to_blender(pt) - D_body[:3, :3] @ RS.R6_PIVOT_BLENDER["Torso"] + RS.R6_PIVOT_BLENDER["Torso"]

        tgt_bl = RS.char_to_blender(tgt_p)
        bld_bl = RS.P3_CHAR_TO_BLENDER @ B

        # Torso-clearance pushout: keep hand outside torso cylinder/box
        rel_char = Rt.T @ (tgt_p - pt)
        if abs(rel_char[0]) < 0.75 and abs(rel_char[1]) < 0.95 and abs(rel_char[2]) < 0.55:
            push_dir = _unit(Rt @ np.array([0.0, 0.0, -1.0], dtype=float))
            tgt_p = tgt_p + push_dir * (0.65 - abs(rel_char[2]))
            tgt_bl = RS.char_to_blender(tgt_p)

        Rr_p, sl_p, err_p, gap_p = _solve_r6_arm_blender(
            "Right Arm", D_body, tgt_bl, bld_bl, grip_pitch, None, "blade", stretch=arm_slide_max
        )
        D_ra = D_body @ _about(RS.R6_PIVOT_BLENDER["Right Arm"], Rr_p, sl_p)
        fist_r_bl = (D_ra @ np.append(RS.R6_HAND_BLENDER["Right Arm"], 1.0))[:3]
        actual_blade_bl = _unit(D_ra[:3, :3] @ _grip_dir_blender(grip_pitch))
        tgt_s_bl = fist_r_bl + actual_blade_bl * along

        Rr_s, sl_s, _, gap_s = _solve_r6_arm_blender(
            "Left Arm", D_body, tgt_s_bl, None, 0.0, None, "hand", stretch=arm_slide_max
        )
        # Continuous facing stabilization if prev_facing provided
        new_facing: dict[str, np.ndarray] = {}
        for side_name, R_loc in (("Right Arm", Rr_p), ("Left Arm", Rr_s)):
            Rw = D_body[:3, :3] @ R_loc
            x_cur = Rw[:, 0]
            if prev_facing and side_name in prev_facing:
                px = prev_facing[side_name]
                h_dir = _unit(Rw @ (RS.R6_HAND_BLENDER[side_name] - RS.R6_PIVOT_BLENDER[side_name]))
                px_p = px - float(np.dot(px, h_dir)) * h_dir
                cx_p = x_cur - float(np.dot(x_cur, h_dir)) * h_dir
                if float(np.linalg.norm(px_p)) > 1e-6 and float(np.linalg.norm(cx_p)) > 1e-6:
                    px_p, cx_p = _unit(px_p), _unit(cx_p)
                    if float(np.dot(px_p, cx_p)) < 0.0:
                        cx_p = -cx_p
                    ang = math.degrees(math.atan2(float(np.dot(np.cross(px_p, cx_p), h_dir)), float(np.dot(px_p, cx_p))))
                    cap = float(twist_rate_deg)
                    if abs(ang) > cap:
                        corr = math.copysign(cap, ang) - ang
                        R_loc = D_body[:3, :3].T @ _rot_axis(h_dir, corr) @ Rw
                        if side_name == "Right Arm":
                            Rr_p = R_loc
                        else:
                            Rr_s = R_loc
                        x_cur = (D_body[:3, :3] @ R_loc)[:, 0]
            new_facing[side_name] = x_cur

        fist_r = RS.blender_to_char(fist_r_bl)
        D_la = D_body @ _about(RS.R6_PIVOT_BLENDER["Left Arm"], Rr_s, sl_s)
        fist_l = RS.blender_to_char((D_la @ np.append(RS.R6_HAND_BLENDER["Left Arm"], 1.0))[:3])
        return {
            "rig_type": "R6",
            "Right Arm": (RS.rot_blender_to_char(Rr_p), RS.P3_BLENDER_TO_CHAR @ sl_p),
            "Left Arm": (RS.rot_blender_to_char(Rr_s), RS.P3_BLENDER_TO_CHAR @ sl_s),
            "primary_hand": fist_r,
            "secondary_hand": fist_l,
            "blade_dir": RS.P3_BLENDER_TO_CHAR @ actual_blade_bl,
            "blade_err_deg": float(err_p or 0.0),
            "hilt_gap": float(max(gap_p, gap_s)),
            "facing": new_facing,
        }

    # R15 (2-bone IK) or custom (FABRIK)
    schema = schema or RS.load_schema(rig_type)
    tgt_s = tgt_p + B * along
    out: dict[str, Any] = {
        "rig_type": schema.rig_type,
        "primary_hand": tgt_p,
        "secondary_hand": tgt_s,
        "blade_dir": B,
        "blade_err_deg": 0.0,
        "hilt_gap": 0.0,
    }
    if schema.is_r15():
        for chain_key, wrist_tgt, pole_local in (
            ("right_arm", tgt_p, np.array([0.3, -0.2, 1.0], dtype=float)),
            ("left_arm", tgt_s, np.array([-0.3, -0.2, 1.0], dtype=float)),
        ):
            ch = schema.chains[chain_key]
            sh_local = ch.rest_pivots[0] - schema.rest_pos["UpperTorso"]
            sh_world = pt + Rt @ sh_local
            res = solve_two_bone_ik(
                sh_world,
                wrist_tgt,
                ch.bone_lengths[0],
                ch.bone_lengths[1],
                pole_vec=Rt @ pole_local,
            )
            out[chain_key] = res
            out["hilt_gap"] = max(out["hilt_gap"], res["reach_error"])
    else:
        for chain_key, wrist_tgt in (("right_arm", tgt_p), ("left_arm", tgt_s)):
            if chain_key in schema.chains:
                ch = schema.chains[chain_key]
                pivs = [pt + Rt @ (p - schema.rest_pos[schema.root]) for p in ch.rest_pivots]
                res = solve_fabrik(pivs, wrist_tgt, ch.bone_lengths, pole_vec=Rt @ np.array([0.0, 0.0, 1.0]))
                out[chain_key] = res
                out["hilt_gap"] = max(out["hilt_gap"], res["residual"])
    return out
