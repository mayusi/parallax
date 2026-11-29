"""fidelity.py — ACL-style world-space export fidelity line on every clip (§4.9).

Compares a built kit clip (`build/animations/<Name>.clip.json`) against its exported Roblox
`KeyframeSequence` (`src/assets/animations/<Name>.model.json` or `src/animations/<Name>.model.json`)
by placing virtual vertices in bone-local coordinates (hands, soles, head crown, and blade tip) and
measuring max world-space displacement error in studs.

    python kit/anim/fidelity.py <Name> [--clip <path>] [--model <path>] [--all] [--json]
"""
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402

PASS_STUDS = 0.02
WARN_STUDS = 0.08
BLADE_LOCAL = np.array([0.0, 0.0, -1.0], float)
GRIP_LOCAL = np.array([0.0, -1.0, 0.0], float)


def _ease_u(u, style, direction):
    u = max(0.0, min(1.0, float(u)))
    s = str(style or "Linear").lower()
    d = str(direction or "InOut").lower()
    if s in ("0", "linear") or "linear" in s:
        return u
    if s in ("1", "constant") or "constant" in s:
        return 0.0 if u < 1.0 else 1.0
    if s in ("4", "cubic", "5", "cubicv2") or "cubic" in s:
        if d in ("0", "in"):
            return u * u * u
        if d in ("1", "out"):
            return 1.0 - (1.0 - u) ** 3
        return 4.0 * u * u * u if u < 0.5 else 1.0 - ((-2.0 * u + 2.0) ** 3) / 2.0
    return u


def _to_rot3(ori):
    if isinstance(ori, list) and len(ori) == 3 and isinstance(ori[0], list):
        return np.array(ori, dtype=float)
    if isinstance(ori, list) and len(ori) == 9:
        return np.array(ori, dtype=float).reshape((3, 3))
    return np.eye(3, dtype=float)


def parse_model_sequence(model_dict):
    """Parse a Rojo KeyframeSequence .model.json dict -> {name, tracks: {part: [(t, q, p, ease, dir)]}}."""
    if not isinstance(model_dict, dict):
        raise ValueError("model_dict must be a JSON object")
    tracks = {}

    def walk_pose(node, t_val):
        if not isinstance(node, dict):
            return
        if node.get("ClassName") == "Pose":
            props = node.get("Properties") or {}
            w = float(props.get("Weight", 1.0))
            if w > 0.0:
                cf_wrap = (props.get("CFrame") or {}).get("CFrame") or {}
                pos = np.array(cf_wrap.get("position") or [0.0, 0.0, 0.0], dtype=float)
                rot = _to_rot3(cf_wrap.get("orientation"))
                q = np.array(C.mat_quat(rot), dtype=float)
                tracks.setdefault(str(node.get("Name") or ""), []).append({
                    "t": float(t_val),
                    "q": q,
                    "p": pos,
                    "ease": props.get("EasingStyle", "Linear"),
                    "dir": props.get("EasingDirection", "InOut"),
                })
        for child in node.get("Children") or []:
            walk_pose(child, t_val)

    for kf in model_dict.get("Children") or []:
        if not isinstance(kf, dict) or kf.get("ClassName") != "Keyframe":
            continue
        t_val = float((kf.get("Properties") or {}).get("Time", 0.0))
        for child in kf.get("Children") or []:
            walk_pose(child, t_val)

    for part, keys in tracks.items():
        keys.sort(key=lambda item: item["t"])
        for a, b in zip(keys, keys[1:]):
            if float(np.dot(a["q"], b["q"])) < 0.0:
                b["q"] = -b["q"]

    return {"name": model_dict.get("Name"), "tracks": tracks}


def _interp_track(keys, t):
    if not keys:
        return np.array([0.0, 0.0, 0.0, 1.0], float), np.zeros(3, float)
    if t <= keys[0]["t"] or len(keys) == 1:
        return keys[0]["q"], keys[0]["p"]
    if t >= keys[-1]["t"]:
        return keys[-1]["q"], keys[-1]["p"]
    for a, b in zip(keys, keys[1:]):
        if a["t"] <= t <= b["t"]:
            span = b["t"] - a["t"]
            if span <= 1e-12:
                return b["q"], b["p"]
            u = _ease_u((t - a["t"]) / span, a.get("ease"), a.get("dir"))
            q = C.slerp(a["q"], b["q"], u)
            p = a["p"] * (1.0 - u) + b["p"] * u
            return np.asarray(q, float), np.asarray(p, float)
    return keys[-1]["q"], keys[-1]["p"]


def eval_model_world(seq, rig, times):
    """Evaluate parsed KeyframeSequence at `times` -> list[{part: 4x4}] world CFrames."""
    tracks = seq.get("tracks") or {}
    out = []
    for t in times:
        world = {rig["root"]: np.eye(4, dtype=float)}
        for part in rig["order"]:
            j = rig["joints"][part]
            t4 = np.eye(4, dtype=float)
            if part in tracks:
                q, p = _interp_track(tracks[part], float(t))
                t4[:3, :3] = C.quat_mat(q)
                t4[:3, 3] = p
            world[part] = world[j["parent"]] @ C.cf(j["c0"]) @ t4 @ np.linalg.inv(C.cf(j["c1"]))
        if "Handle" in tracks and "Right Arm" in world:
            q, p = _interp_track(tracks["Handle"], float(t))
            ht = np.eye(4, dtype=float)
            ht[:3, :3] = C.quat_mat(q)
            ht[:3, 3] = p
            world["Handle"] = world["Right Arm"] @ C.cf([0.0, -1.0, 0.0]) @ ht
        out.append(world)
    return out


def _world_pt(mat, local):
    return (mat @ np.array([local[0], local[1], local[2], 1.0], dtype=float))[:3]


def measure_fidelity(clip_dict, model_dict, rig=None):
    """Compare clip_dict world-space FK vs exported model_dict FK using ACL virtual vertices."""
    rig = rig or C.load_rig(clip_dict.get("rig") or "R6")
    times = [float(t) for t in clip_dict.get("times") or []]
    if not times:
        raise ValueError("clip has no times")
    w_clip = C.world_frames(clip_dict, rig)
    seq = parse_model_sequence(model_dict)
    w_seq = eval_model_world(seq, rig, times)

    vpts = [
        ("Head", "head_crown", np.array([0.0, 0.5, 0.0], float)),
        ("Right Arm", "right_hand", np.array([0.0, -1.0, 0.0], float)),
        ("Left Arm", "left_hand", np.array([0.0, -1.0, 0.0], float)),
        ("Right Leg", "right_sole", np.array([0.0, -1.0, 0.0], float)),
        ("Left Leg", "left_sole", np.array([0.0, -1.0, 0.0], float)),
    ]
    sw = clip_dict.get("sword") if isinstance(clip_dict.get("sword"), dict) else {}
    blade_len = float(sw.get("length") or 0.0) if sw else 0.0
    if blade_len > 0:
        vpts.append(("Right Arm", "blade_tip", GRIP_LOCAL + BLADE_LOCAL * blade_len))

    per_vertex_max = {label: 0.0 for _, label, _ in vpts}
    max_err = 0.0
    worst_frame = 0
    worst_vertex = ""
    sum_err = 0.0
    samples = 0

    for fi in range(len(times)):
        wc = w_clip[fi]
        ws = w_seq[fi]
        for part, label, local in vpts:
            if part not in wc or part not in ws:
                continue
            pc = _world_pt(wc[part], local)
            ps = _world_pt(ws[part], local)
            err = float(np.linalg.norm(pc - ps))
            per_vertex_max[label] = max(per_vertex_max[label], err)
            sum_err += err
            samples += 1
            if err > max_err:
                max_err = err
                worst_frame = fi
                worst_vertex = label

    mean_err = sum_err / samples if samples else 0.0
    status = "pass" if max_err <= PASS_STUDS else ("warn" if max_err <= WARN_STUDS else "fail")
    return {
        "name": clip_dict.get("name") or model_dict.get("Name"),
        "frames": len(times),
        "max_err_studs": round(max_err, 5),
        "mean_err_studs": round(mean_err, 5),
        "worst_frame": int(worst_frame),
        "worst_vertex": worst_vertex,
        "per_vertex_max": {k: round(v, 5) for k, v in per_vertex_max.items()},
        "status": status,
    }


def find_clip_path(name):
    for cand in (
        os.path.join("build", "animations", f"{name}.clip.json"),
        os.path.join("build", "animations", f"{name}_R6.clip.json"),
    ):
        if os.path.isfile(cand):
            return cand
    return None


def find_model_path(name):
    for cand in (
        os.path.join("src", "assets", "animations", f"{name}.model.json"),
        os.path.join("src", "animations", f"{name}.model.json"),
    ):
        if os.path.isfile(cand):
            return cand
    return None


def scan_all(clips_dir=None, models_dirs=None):
    """Measure fidelity across all clip/model pairs present on disk."""
    cdir = clips_dir or os.path.join("build", "animations")
    mdirs = models_dirs or (os.path.join("src", "assets", "animations"), os.path.join("src", "animations"))
    rows = []
    if os.path.isdir(cdir):
        for fn in sorted(os.listdir(cdir)):
            if not fn.endswith(".clip.json"):
                continue
            stem = fn[:-len(".clip.json")]
            mpath = None
            for md in mdirs:
                cand = os.path.join(md, f"{stem}.model.json")
                if os.path.isfile(cand):
                    mpath = cand
                    break
            if not mpath:
                continue
            try:
                c = json.load(open(os.path.join(cdir, fn), encoding="utf-8"))
                m = json.load(open(mpath, encoding="utf-8"))
                rows.append(measure_fidelity(c, m))
            except (OSError, ValueError):
                continue
    worst = max(rows, key=lambda r: r["max_err_studs"]) if rows else None
    return {
        "checked": len(rows),
        "worst_clip": worst["name"] if worst else None,
        "worst_err_studs": worst["max_err_studs"] if worst else 0.0,
        "rows": rows,
    }


def _flag(args, name, default=None):
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    argv = sys.argv[1:]
    if "--all" in argv:
        print(json.dumps(scan_all(), indent=1))
        sys.exit(0)
    pos = [a for i, a in enumerate(argv) if not a.startswith("-") and (i == 0 or argv[i - 1] not in ("--clip", "--model"))]
    if not pos:
        print("usage: python kit/anim/fidelity.py <Name> [--clip <path>] [--model <path>] [--all] [--json]")
        sys.exit(2)
    name = pos[0]
    cpath = _flag(argv, "--clip") or find_clip_path(name)
    mpath = _flag(argv, "--model") or find_model_path(name)
    if not cpath or not os.path.isfile(cpath) or not mpath or not os.path.isfile(mpath):
        print(json.dumps({"name": name, "status": "missing", "clip": cpath, "model": mpath}, indent=1))
        sys.exit(0)
    c = json.load(open(cpath, encoding="utf-8"))
    m = json.load(open(mpath, encoding="utf-8"))
    res = measure_fidelity(c, m)
    print(json.dumps(res, indent=1))
    sys.exit(0 if res["status"] != "fail" else 1)
