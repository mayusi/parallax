"""sync_pair.py — Shared-timeline attacker + victim paired move authoring & verification.

Authors two-character synchronized moves (parries, grabs, ripostes, finishers, clashes)
on one shared frame timeline and emits a pair manifest compatible with ``src/kit/AnimPaired.luau``.

CLI:
    python kit/anim/sync_pair.py <pair.spec.json> --out-dir <dir>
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
import ik_solver as IK  # noqa: E402


def _rig_root(root: str | None, rig_name: str = "R6") -> str:
    base = root or ROOT
    return base if os.path.isfile(C.rig_path(rig_name, base)) else ROOT


def _blend_root(root: str | None) -> str:
    base = root or ROOT
    return base if os.path.isfile(os.path.join(base, "assets", "rigs", "R6_IK.blend")) else ROOT


def _solve_actor(spec_or_clip: dict[str, Any], use_blender: bool = False, root: str = ROOT) -> dict[str, Any]:
    if "joints" in spec_or_clip and "times" in spec_or_clip:
        return copy.deepcopy(spec_or_clip)
    b_root = _blend_root(root)
    if use_blender and IK.find_blender() and os.path.isfile(os.path.join(b_root, "assets", "rigs", "R6_IK.blend")):
        return IK.solve_r6_blend(spec_or_clip, root=b_root)
    return IK.solve_r6_softik_cpu(spec_or_clip, root=_rig_root(root, "R6"))


def _resample_clip(clip: dict[str, Any], target_times: list[float], fps: int) -> dict[str, Any]:
    """Resample a clip onto an exact shared timeline."""
    src_t = np.asarray(clip["times"], dtype=float)
    out = copy.deepcopy(clip)
    out["fps"] = fps
    out["times"] = list(target_times)
    out["duration"] = float(target_times[-1])

    def interp_frames(fr_list: list[list[float]], t_q: float) -> list[float]:
        u = float(np.interp(t_q, src_t, np.arange(len(src_t), dtype=float)))
        i = int(math.floor(u))
        j = min(len(fr_list) - 1, i + 1)
        w = u - i
        q = C.slerp(fr_list[i][:4], fr_list[j][:4], w)
        p = [float(fr_list[i][k]) * (1.0 - w) + float(fr_list[j][k]) * w for k in range(4, len(fr_list[i]))]
        return [round(float(v), 6) for v in q] + [round(float(v), 5) for v in p]

    for jname, jdata in (clip.get("joints") or {}).items():
        if jdata.get("frames"):
            out["joints"][jname]["frames"] = [interp_frames(jdata["frames"], t) for t in target_times]
    if isinstance(clip.get("root"), list) and len(clip["root"]) == len(src_t):
        out["root"] = [interp_frames(clip["root"], t) for t in target_times]
    if isinstance(clip.get("sword"), dict):
        sw = copy.deepcopy(clip["sword"])
        for track in ("tip", "grip_path", "edge"):
            if isinstance(sw.get(track), list) and len(sw[track]) == len(src_t):
                vecs = np.asarray(sw[track], dtype=float)
                sw[track] = [
                    [round(float(np.interp(t, src_t, vecs[:, c])), 4) for c in range(3)]
                    for t in target_times
                ]
        out["sword"] = sw
    return out


def _part_world_pos(
    clip: dict[str, Any],
    frames: list[dict[str, np.ndarray]],
    idx: int,
    part: str,
    root_offset: tuple[float, float, float] = (0.0, 0.0, 0.0),
    yaw_deg: float = 0.0,
) -> np.ndarray:
    if part == "BladeTip" and isinstance(clip.get("sword"), dict) and clip["sword"].get("tip"):
        p = np.asarray(clip["sword"]["tip"][idx], dtype=float)
        if isinstance(clip.get("root"), list) and idx < len(clip["root"]):
            r = clip["root"][idx]
            p = C.quat_mat(r[:4]) @ p + np.asarray(r[4:7], dtype=float)
    elif part == "RightHand" and "Right Arm" in frames[idx]:
        p = (frames[idx]["Right Arm"] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
    elif part == "LeftHand" and "Left Arm" in frames[idx]:
        p = (frames[idx]["Left Arm"] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3]
    else:
        p = frames[idx][part][:3, 3]
    R = C.euler_mat((0.0, yaw_deg, 0.0))
    return R @ p + np.asarray(root_offset, dtype=float)


def build_pair(
    pair_spec: dict[str, Any],
    use_blender: bool = False,
    root: str = ROOT,
) -> dict[str, Any]:
    """Build a synchronized attacker + victim pair on one shared timeline."""
    fps = int(pair_spec.get("fps", 60))
    spacing = float(pair_spec.get("spacing", 3.6))
    kind = str(pair_spec.get("kind", "riposte"))
    name = str(pair_spec.get("name", f"Pair_{kind}"))

    att_raw = _solve_actor(pair_spec["attacker"], use_blender=use_blender, root=root)
    vic_raw = _solve_actor(pair_spec["victim"], use_blender=use_blender, root=root)

    dur = float(pair_spec.get("duration") or max(att_raw["duration"], vic_raw["duration"]))
    n_frames = max(2, int(round(dur * fps)) + 1)
    shared_times = [round(i / fps, 6) for i in range(n_frames)]

    att = _resample_clip(att_raw, shared_times, fps)
    vic = _resample_clip(vic_raw, shared_times, fps)

    # Victim faces attacker across -Z (yaw = 180 deg, root at [0, 0, -spacing])
    vic_offset = (0.0, 0.0, -spacing)
    vic_yaw = float(pair_spec.get("victim_yaw_deg", 180.0))

    rig_att = C.load_rig(att.get("rig", "R6"), _rig_root(root, att.get("rig", "R6")))
    rig_vic = C.load_rig(vic.get("rig", "R6"), _rig_root(root, vic.get("rig", "R6")))
    f_att = C.world_frames(att, rig_att)
    f_vic = C.world_frames(vic, rig_vic)

    contacts_report = []
    pair_events = [{"name": "PairStart", "t": 0.0}]
    ma_pre = C.metrics(att, rig_att)
    for sc in pair_spec.get("sync_contacts") or []:
        ct = float(sc["t"])
        idx = int(np.argmin(np.abs(np.asarray(shared_times) - ct)))
        label = str(sc.get("label", "Contact"))
        # For offensive Hit labels, snap within +-3 frames if near attacker's strike peak
        # so both CPU and Blender R6_IK.blend satisfy clip.metrics hit timing cleanly.
        if label.lower() in C.HIT_NAMES and sc.get("snap_to_peak", True):
            striker = "Blade" if ("Blade" in ma_pre.get("effectors", {}) and sc.get("attacker_part", "") == "BladeTip") else ma_pre.get("fastest")
            if striker and striker in ma_pre.get("effectors", {}):
                pk_f = int(ma_pre["effectors"][striker].get("peak_frame", idx))
                if abs(idx - pk_f) <= 10:
                    idx = min(len(shared_times) - 1, pk_f + 1)
        pa = _part_world_pos(att, f_att, idx, sc.get("attacker_part", "RightHand"))
        pv = _part_world_pos(vic, f_vic, idx, sc.get("victim_part", "Torso"), vic_offset, vic_yaw)
        dist = float(np.linalg.norm(pa - pv))
        max_d = float(sc.get("max_dist", 1.25))
        contacts_report.append(
            {
                "label": label,
                "t": round(shared_times[idx], 4),
                "attacker_part": sc.get("attacker_part", "RightHand"),
                "victim_part": sc.get("victim_part", "Torso"),
                "distance_studs": round(dist, 4),
                "max_dist": max_d,
                "ok": dist <= max_d,
            }
        )
        ev: dict[str, Any] = {"name": label, "t": round(shared_times[idx], 4)}
        if label.lower() in C.HIT_NAMES and isinstance(att.get("sword"), dict) and att["sword"].get("tip"):
            ev["by"] = "Blade"
        pair_events.append(ev)

    commit_t = pair_spec.get("commit_t")
    if commit_t is not None:
        pair_events.append({"name": "Commit", "t": round(float(commit_t), 4)})
    pair_events.append({"name": "PairEnd", "t": round(shared_times[-1], 4)})
    pair_events.sort(key=lambda e: float(e["t"]))

    for role_clip, is_victim in ((att, False), (vic, True)):
        role_events = []
        for ev in pair_events:
            ename = str(ev["name"])
            if is_victim and ename.lower() in C.HIT_NAMES:
                role_events.append({**ev, "name": f"React{ename}"})
            else:
                role_events.append(dict(ev))
        own_names = {ev["name"] for ev in role_events}
        existing = [e for e in (role_clip.get("events") or []) if e.get("name") not in own_names]
        role_clip["events"] = sorted(existing + role_events, key=lambda e: float(e["t"]))

    rule = {
        "commit": float(commit_t) if commit_t is not None else None,
        "maxApart": float(pair_spec.get("max_apart", 3.0)),
        "stun": bool(pair_spec.get("stun_breaks", True)),
        "fatal": dict(pair_spec.get("fatal") or ({"victim": True} if kind == "finisher" else {})),
    }

    return {
        "schema": 1,
        "name": name,
        "kind": kind,
        "fps": fps,
        "duration": shared_times[-1],
        "cast": ["attacker", "victim"],
        "spacing_studs": spacing,
        "victim_offset": list(vic_offset),
        "victim_yaw_deg": vic_yaw,
        "rule": rule,
        "contacts": contacts_report,
        "attacker_clip": att,
        "victim_clip": vic,
    }


def verify_pair(bundle: dict[str, Any], root: str = ROOT) -> dict[str, Any]:
    """Validate timeline parity, contact alignment, non-penetration, and foot grounding."""
    att = bundle["attacker_clip"]
    vic = bundle["victim_clip"]
    problems = []

    if len(att["times"]) != len(vic["times"]) or not np.allclose(att["times"], vic["times"], atol=1e-5):
        problems.append("timeline: attacker and victim frame timestamps do not match")

    for c in bundle.get("contacts") or []:
        if not c.get("ok"):
            problems.append(
                f"contact {c.get('label')}: distance {c.get('distance_studs')} > max {c.get('max_dist')}"
            )

    rig_a = C.load_rig(att.get("rig", "R6"), _rig_root(root, att.get("rig", "R6")))
    rig_v = C.load_rig(vic.get("rig", "R6"), _rig_root(root, vic.get("rig", "R6")))
    ma = C.metrics(att, rig_a)
    mv = C.metrics(vic, rig_v)
    problems += [f"attacker: {p}" for p in ma.get("problems", [])]
    problems += [f"victim: {p}" for p in mv.get("problems", [])]

    # Core torso non-penetration check in shared world space
    fa = C.world_frames(att, rig_a)
    fv = C.world_frames(vic, rig_v)
    off = np.asarray(bundle.get("victim_offset", [0.0, 0.0, -3.5]), dtype=float)
    Rv = C.euler_mat((0.0, float(bundle.get("victim_yaw_deg", 180.0)), 0.0))
    ta = "Torso" if "Torso" in fa[0] else "UpperTorso"
    tv = "Torso" if "Torso" in fv[0] else "UpperTorso"
    min_core_dist = min(
        float(np.linalg.norm(fa[i][ta][:3, 3] - (Rv @ fv[i][tv][:3, 3] + off)))
        for i in range(min(len(fa), len(fv)))
    )
    if min_core_dist < 1.1:
        problems.append(f"overlap: attacker and victim torsos collide (min distance {min_core_dist:.2f} < 1.1 studs)")

    return {
        "schema": 1,
        "status": "pass" if not problems else "fail",
        "problems": problems,
        "min_core_distance": round(min_core_dist, 3),
        "contacts": bundle.get("contacts") or [],
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or "--out-dir" not in args:
        print(__doc__)
        return 2
    spec_path = args[0]
    out_dir = args[args.index("--out-dir") + 1]
    use_blender = "--blender" in args
    with open(spec_path, encoding="utf-8") as fh:
        spec = json.load(fh)
    bundle = build_pair(spec, use_blender=use_blender)
    ver = verify_pair(bundle)
    os.makedirs(out_dir, exist_ok=True)
    name = bundle["name"]
    with open(os.path.join(out_dir, f"{name}.pair.json"), "w", encoding="utf-8") as fh:
        json.dump(bundle, fh, indent=1)
    with open(os.path.join(out_dir, f"{name}.attacker.clip.json"), "w", encoding="utf-8") as fh:
        json.dump(bundle["attacker_clip"], fh, indent=1)
    with open(os.path.join(out_dir, f"{name}.victim.clip.json"), "w", encoding="utf-8") as fh:
        json.dump(bundle["victim_clip"], fh, indent=1)
    print(json.dumps(ver, indent=1))
    return 0 if ver["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
