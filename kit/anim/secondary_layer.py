"""secondary_layer.py — Upper-body/additive layer masks and damped secondary motion baker.

Aligned with ``src/kit/AnimLayers.luau`` and ``src/kit/AnimSecondary.luau``:
1. ``extract_masked_layer``: upper-body / arms / lower-body joint mask extraction so combat
   overlays blend cleanly over locomotion without clobbering leg tracks.
2. ``bake_additive_layer`` & ``apply_additive_layer``: frame-by-frame quaternion + offset
   deltas against a base pose (``inv(ref) * pose``) and offline composition helper.
3. ``bake_secondary_chain``: multi-link damped spring-pendulum baker for capes, hair,
   scarves, and chains driven by parent bone acceleration with body-clearance clamping
   and loop-seam closure.

CLI:
    python kit/anim/secondary_layer.py mask <in.clip.json> --mask upper --out <out.clip.json>
    python kit/anim/secondary_layer.py additive <in.clip.json> --out <out.clip.json>
    python kit/anim/secondary_layer.py secondary <in.clip.json> --kind cape|hair|chain --out <out.clip.json>
"""

from __future__ import annotations

import copy
import json
import math
import os
import sys
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402


def _load_rig(rig_name: str, root: str | None = None) -> dict[str, Any]:
    base = root or ROOT
    if os.path.isfile(C.rig_path(rig_name, base)):
        return C.load_rig(rig_name, root=base)
    return C.load_rig(rig_name, root=ROOT)

MASK_SETS = {
    "R6": {
        "upper": {"Torso", "Head", "Right Arm", "Left Arm", "Handle", "LeftHandle"},
        "arms": {"Right Arm", "Left Arm", "Handle", "LeftHandle"},
        "lower": {"Right Leg", "Left Leg"},
    },
    "R15": {
        "upper": {"UpperTorso", "Head", "RightUpperArm", "RightLowerArm", "RightHand", "LeftUpperArm", "LeftLowerArm", "LeftHand"},
        "arms": {"RightUpperArm", "RightLowerArm", "RightHand", "LeftUpperArm", "LeftLowerArm", "LeftHand"},
        "lower": {"LowerTorso", "RightUpperLeg", "RightLowerLeg", "RightFoot", "LeftUpperLeg", "LeftLowerLeg", "LeftFoot"},
    },
}

SECONDARY_PRESETS = {
    "cape": {"attach": "Torso", "segments": ["Cape1", "Cape2", "Cape3"], "stiffness": 55.0, "damping": 0.42, "gain": 0.035, "gravity": 18.0, "max_deg": 48.0, "back_clearance_deg": 4.0},
    "hair": {"attach": "Head", "segments": ["Hair1", "Hair2"], "stiffness": 85.0, "damping": 0.50, "gain": 0.025, "gravity": 14.0, "max_deg": 35.0, "back_clearance_deg": 2.0},
    "chain": {"attach": "Torso", "segments": ["Chain1", "Chain2", "Chain3"], "stiffness": 40.0, "damping": 0.30, "gain": 0.045, "gravity": 26.0, "max_deg": 55.0, "back_clearance_deg": 3.0},
}


def _qmul(a: list[float] | np.ndarray, b: list[float] | np.ndarray) -> list[float]:
    ax, ay, az, aw = (float(v) for v in a[:4])
    bx, by, bz, bw = (float(v) for v in b[:4])
    q = np.array(
        [
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz,
        ],
        dtype=float,
    )
    n = float(np.linalg.norm(q))
    if n > 1e-9:
        q /= n
    if q[3] < 0:
        q = -q
    return [round(float(v), 6) for v in q]


def _qinv(q: list[float] | np.ndarray) -> list[float]:
    x, y, z, w = (float(v) for v in q[:4])
    n2 = x * x + y * y + z * z + w * w
    if n2 < 1e-12:
        return [0.0, 0.0, 0.0, 1.0]
    return [-x / n2, -y / n2, -z / n2, w / n2]


def extract_masked_layer(
    clip: dict[str, Any],
    mask: str | list[str] | set[str] = "upper",
) -> dict[str, Any]:
    """Extract only the masked joints into an overlay layer clip."""
    out = copy.deepcopy(clip)
    rig_name = str(clip.get("rig", "R6")).upper()
    if isinstance(mask, str):
        allowed = MASK_SETS.get(rig_name, MASK_SETS["R6"]).get(mask)
        if allowed is None:
            raise ValueError(f"unknown mask {mask!r} for rig {rig_name}")
        mask_label = mask
    else:
        allowed = set(mask)
        mask_label = "custom"

    out["joints"] = {
        k: copy.deepcopy(v)
        for k, v in (clip.get("joints") or {}).items()
        if k in allowed
    }
    out["mask"] = mask_label
    return out


def bake_additive_layer(
    clip: dict[str, Any],
    ref_clip: dict[str, Any] | None = None,
    ref_frame: int = 0,
) -> dict[str, Any]:
    """Bake per-frame delta transforms relative to ``ref_clip`` (or frame 0 / rest pose)."""
    out = copy.deepcopy(clip)
    new_joints: dict[str, dict[str, Any]] = {}
    for jname, jdata in (clip.get("joints") or {}).items():
        frames = jdata.get("frames") or []
        if not frames:
            continue
        if ref_clip is not None and jname in (ref_clip.get("joints") or {}):
            ref_frames = ref_clip["joints"][jname]["frames"]
        else:
            ref_pose = frames[min(ref_frame, len(frames) - 1)]
            ref_frames = [ref_pose] * len(frames)

        deltas = []
        for i, fr in enumerate(frames):
            rf = ref_frames[min(i, len(ref_frames) - 1)]
            dq = _qmul(_qinv(rf[:4]), fr[:4])
            dp = [round(float(fr[k]) - float(rf[k]), 5) for k in range(4, 7)]
            deltas.append(dq + dp)
        new_joints[jname] = {"frames": deltas}

    out["joints"] = new_joints
    out["additive"] = True
    return out


def apply_additive_layer(
    base_clip: dict[str, Any],
    additive_clip: dict[str, Any],
    weight: float = 1.0,
) -> dict[str, Any]:
    """Compose an additive delta clip onto a base clip at ``weight`` (0..1)."""
    w = max(0.0, min(1.0, float(weight)))
    out = copy.deepcopy(base_clip)
    ident = [0.0, 0.0, 0.0, 1.0]
    for jname, add_data in (additive_clip.get("joints") or {}).items():
        add_fr = add_data.get("frames") or []
        if not add_fr:
            continue
        base_fr = (out.get("joints") or {}).get(jname, {}).get("frames")
        if not base_fr:
            base_fr = [[0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]] * len(base_clip["times"])
        composed = []
        for i in range(len(base_fr)):
            bf = base_fr[i]
            af = add_fr[min(i, len(add_fr) - 1)]
            dq = C.slerp(ident, af[:4], w)
            q = _qmul(bf[:4], dq)
            p = [round(float(bf[k]) + w * float(af[k]), 5) for k in range(4, 7)]
            composed.append(q + p)
        out.setdefault("joints", {})[jname] = {"frames": composed}
    return out


def bake_secondary_chain(
    clip: dict[str, Any],
    kind: str = "cape",
    attach_part: str | None = None,
    segments: list[str] | None = None,
    rig: dict[str, Any] | str | None = None,
    root: str = ROOT,
    **overrides: Any,
) -> dict[str, Any]:
    """Simulate and bake a damped secondary spring chain driven by parent bone acceleration.

    Models ``AnimSecondary`` physics: acceleration causes trailing opposite-way tilt on starts
    and overshoot on stops, clamped to prevent body penetration, and seamlessly closed on loops.
    """
    preset = dict(SECONDARY_PRESETS.get(kind, SECONDARY_PRESETS["cape"]))
    preset.update(overrides)
    attach = attach_part or str(preset["attach"])
    seg_names = list(segments or preset["segments"])

    if rig is None:
        rig_dict = _load_rig(str(clip.get("rig", "R6")), root=root)
    elif isinstance(rig, str):
        rig_dict = _load_rig(rig, root=root)
    else:
        rig_dict = rig
    if attach not in rig_dict["joints"] and "UpperTorso" in rig_dict["joints"]:
        attach = "UpperTorso"

    frames = C.world_frames(clip, rig_dict)
    n = len(frames)
    times = np.asarray(clip["times"], dtype=float)
    if n < 2:
        return copy.deepcopy(clip)

    # Parent bone positions & velocities in character space
    pos = np.asarray([f[attach][:3, 3] for f in frames], dtype=float)
    if isinstance(clip.get("root"), list) and len(clip["root"]) == n:
        # Include root travel velocity/acceleration for locomotion/lunge drag
        r_pos = np.asarray([r[4:7] for r in clip["root"]], dtype=float)
        pos = pos + r_pos

    dt_arr = np.maximum(np.diff(times), 1e-4)
    vel = np.diff(pos, axis=0) / dt_arr[:, None]
    vel = np.vstack([vel[:1], vel])
    acc = np.diff(vel, axis=0) / dt_arr[:, None]
    acc = np.vstack([acc[:1], acc])

    loop = bool(clip.get("loop"))
    # Pre-warm periodic loops for one full cycle so seam matches cleanly
    passes = 2 if loop else 1
    k_stiff = float(preset["stiffness"])
    damp = float(preset["damping"])
    gain = float(preset["gain"])
    max_rad = math.radians(float(preset["max_deg"]))
    min_pitch = -math.radians(float(preset["back_clearance_deg"]))

    # State per segment: pitch (sagittal swing back/fwd) & roll (lateral swing)
    m_seg = len(seg_names)
    px = np.zeros(m_seg, dtype=float)
    vx = np.zeros(m_seg, dtype=float)
    pz = np.zeros(m_seg, dtype=float)
    vz = np.zeros(m_seg, dtype=float)

    baked: dict[str, list[list[float]]] = {s: [] for s in seg_names}
    for pass_i in range(passes):
        if pass_i == passes - 1:
            baked = {s: [] for s in seg_names}
        for i in range(n):
            dt = float(dt_arr[min(i, len(dt_arr) - 1)])
            R_par = frames[i][attach][:3, :3]
            acc_local = R_par.T @ acc[i]
            # Forward acceleration (-Z) pitches trailing chain backward (+X rotation in Roblox)
            drive_x = -float(acc_local[2]) * gain
            drive_z = float(acc_local[0]) * gain

            for s_idx, s_name in enumerate(seg_names):
                # Cascaded drag: outer segments lag slightly softer than root segment
                seg_k = k_stiff * (0.85 ** s_idx)
                c_damp = 2.0 * damp * math.sqrt(seg_k)
                parent_pull_x = (px[s_idx - 1] * 0.35) if s_idx > 0 else 0.0
                parent_pull_z = (pz[s_idx - 1] * 0.35) if s_idx > 0 else 0.0

                ax_s = seg_k * (drive_x + parent_pull_x - px[s_idx]) - c_damp * vx[s_idx]
                az_s = seg_k * (drive_z + parent_pull_z - pz[s_idx]) - c_damp * vz[s_idx]
                vx[s_idx] += ax_s * dt
                vz[s_idx] += az_s * dt
                px[s_idx] = float(np.clip(px[s_idx] + vx[s_idx] * dt, min_pitch, max_rad))
                pz[s_idx] = float(np.clip(pz[s_idx] + vz[s_idx] * dt, -max_rad, max_rad))

                R_seg = C.euler_mat((math.degrees(px[s_idx]), 0.0, math.degrees(pz[s_idx])))
                baked[s_name].append([round(float(v), 6) for v in C.mat_quat(R_seg)] + [0.0, 0.0, 0.0])

    if loop:
        # Enforce exact periodic loop closure across final 3 frames
        for s_name, frs in baked.items():
            q0 = frs[0][:4]
            for k, w in ((n - 1, 1.0), (n - 2, 0.5)):
                if k > 0:
                    frs[k] = [round(float(v), 6) for v in C.slerp(frs[k][:4], q0, w)] + [0.0, 0.0, 0.0]

    out = copy.deepcopy(clip)
    out.setdefault("secondary", {})[kind] = {
        "attach": attach,
        "segments": seg_names,
        "frames": baked,
        "params": {"stiffness": k_stiff, "damping": damp, "gain": gain, "max_deg": float(preset["max_deg"])},
    }
    return out


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 2 or "--out" not in args:
        print(__doc__)
        return 2
    cmd, in_path = args[0], args[1]
    out_path = args[args.index("--out") + 1]
    clip = C.load_clip(in_path)
    if cmd == "mask":
        mask = args[args.index("--mask") + 1] if "--mask" in args else "upper"
        out = extract_masked_layer(clip, mask)
    elif cmd == "additive":
        out = bake_additive_layer(clip)
    elif cmd == "secondary":
        kind = args[args.index("--kind") + 1] if "--kind" in args else "cape"
        out = bake_secondary_chain(clip, kind=kind)
    else:
        print(__doc__)
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
    print(json.dumps({"schema": 1, "status": "pass", "cmd": cmd, "out": out_path}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
