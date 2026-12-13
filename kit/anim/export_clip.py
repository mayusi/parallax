"""export_clip.py — a kit clip OUT of Roblox (2026-10-24): an R6 clip as a glTF 2.0 binary (.glb) any engine or DCC
loads (Blender, Unity, Unreal, three.js, Godot), and an .fbx through Blender. An R6 body is six rigid boxes, so the
animation is NODE animation (no skinning): each part's world transform per frame, the root travel composed in, and a
sword clip's blade as its own animated node. Roblox and glTF are both right-handed, +Y up, in studs (1 stud = 1 unit).

    python kit/anim/export_clip.py <clip.json> <out.glb> [--fbx <out.fbx>] [--gltf]
    python kit/anim/export_clip.py <cutscene scene.json> <out.glb> --cutscene [--fbx <out.fbx>] [--gltf]
    (--gltf: the same scene as <out>.gltf too - one JSON text file, the buffer embedded)
"""
import hashlib
import json
import math
import os
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as _xml_esc

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import clip as C  # noqa: E402
import motion_lib as ML  # noqa: E402


def _load_rig(rig_name: str = "r6", root: str | None = None):
    base = root or ROOT
    if os.path.isfile(C.rig_path(rig_name, base)):
        return C.load_rig(rig_name, root=base)
    return C.load_rig(rig_name, root=ROOT)

PARTS = ["Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"]
COLOURS = {"Torso": (0.05, 0.41, 0.67), "Head": (0.96, 0.8, 0.19), "Right Arm": (0.96, 0.8, 0.19),
           "Left Arm": (0.96, 0.8, 0.19), "Right Leg": (0.64, 0.75, 0.28), "Left Leg": (0.64, 0.75, 0.28),
           "Sword": (0.82, 0.84, 0.88)}


def box(size):
    """a box centred on 0: 24 vertices (flat normals), 36 indices"""
    hx, hy, hz = (s / 2 for s in size)
    pos, nrm, idx = [], [], []
    for axis in range(3):
        for sign in (1.0, -1.0):
            n = [0.0, 0.0, 0.0]
            n[axis] = sign
            u, v = [(a for a in range(3) if a != axis)][0]
            base = len(pos)
            for du, dv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                p = [0.0, 0.0, 0.0]
                p[axis] = sign * (hx, hy, hz)[axis]
                p[u] = du * (hx, hy, hz)[u]
                p[v] = dv * (hx, hy, hz)[v]
                pos.append(p)
                nrm.append(n)
            a, b, c, d = base, base + 1, base + 2, base + 3
            pa, pb, pc = (np.asarray(pos[k]) for k in (a, b, c))
            outward = float(np.cross(pb - pa, pc - pa) @ np.asarray(n)) > 0     # (counter-clockwise seen from outside)
            idx += [a, b, c, a, c, d] if outward else [a, c, b, a, d, c]
    return pos, nrm, idx


def continuous(qs):
    """quaternions with no sign flips between neighbours (q and -q are one rotation; a LINEAR player would spin)"""
    out = []
    for q in qs:
        if out and float(np.dot(out[-1], q)) < 0:
            q = [-v for v in q]
        out.append(list(q))
    return out


def tracks(clip, rig):
    """{node: (times, [translation], [rotation xyzw])} in the clip's world (studs), the root travel composed in"""
    W = C.world_frames(clip, rig)
    times = [float(t) for t in clip["times"]]
    out = {}
    for part in PARTS:
        if part not in W[0]:
            continue
        out[part] = (times, [[float(v) for v in w[part][:3, 3]] for w in W],
                     continuous([C.mat_quat(w[part][:3, :3]) for w in W]))
    sw = clip.get("sword") or {}
    tips, grips = sw.get("tip") or [], sw.get("grip_path") or []
    if len(tips) == len(times) and len(grips) == len(times):
        root = clip.get("root") if isinstance(clip.get("root"), list) and len(clip["root"]) == len(times) else None
        edges = sw.get("edge") if isinstance(sw.get("edge"), list) and len(sw["edge"]) == len(times) else None
        tr, rot = [], []
        for i in range(len(times)):
            g, t = np.asarray(grips[i], float), np.asarray(tips[i], float)
            y = t - g
            y = y / (np.linalg.norm(y) or 1.0)
            e = np.asarray(edges[i], float) if edges else np.array([0.0, 0.0, -1.0])
            z = e - y * float(e @ y)
            if np.linalg.norm(z) < 1e-6:                       # (no edge: any axis the blade is not along)
                z = np.cross(y, [1.0, 0.0, 0.0] if abs(y[0]) < 0.9 else [0.0, 0.0, 1.0])
            z = z / np.linalg.norm(z)
            x = np.cross(y, z)
            M = np.eye(4)
            M[:3, :3] = np.column_stack([x, y, z])
            # the box spans the WHOLE sword - from the pommel (half the hand spacing behind the grip point, as
            # strike.py lays it: tip = grip + d (length - spacing / 2)) to the tip - not the grip-to-tip span
            L, sp = sw.get("length"), sw.get("grip")
            M[:3, 3] = g + y * (float(L) / 2 - float(sp) / 2) if isinstance(L, (int, float)) and isinstance(
                sp, (int, float)) else (g + t) / 2
            if root:
                R = np.eye(4)
                R[:3, :3] = C.quat_mat(root[i][:4])
                R[:3, 3] = root[i][4:7]
                M = R @ M
            tr.append([float(v) for v in M[:3, 3]])
            rot.append(C.mat_quat(M[:3, :3]))
        out["Sword"] = (times, tr, continuous(rot))
    return out


LOOKS = {"noob": COLOURS,
         "shadow": {"Torso": (0.16, 0.1, 0.24), "Head": (0.08, 0.08, 0.1), "Right Arm": (0.08, 0.08, 0.1),
                    "Left Arm": (0.08, 0.08, 0.1), "Right Leg": (0.12, 0.12, 0.14), "Left Leg": (0.12, 0.12, 0.14),
                    "Sword": (0.82, 0.84, 0.88)}}


def glb(clip, rig, path):
    """write the clip as one .glb -> {nodes, frames, duration}"""
    return glb_actors({None: (clip, "noob")}, rig, path, str(clip.get("name") or os.path.splitext(os.path.basename(path))[0]))


def look_quat(loc, target, prev=None):
    """the rotation of a glTF camera node at `loc` looking at `target` (a glTF camera looks down its own -Z, +Y up);
    a key whose target IS its position has no direction: it keeps `prev` (or looks down -Z)"""
    f = np.asarray(target, float) - np.asarray(loc, float)
    if np.linalg.norm(f) < 1e-9:
        return list(prev) if prev is not None else [0.0, 0.0, 0.0, 1.0]
    f = f / np.linalg.norm(f)
    z = -f
    up = np.array([0.0, 1.0, 0.0]) if abs(f[1]) < 0.999 else np.array([0.0, 0.0, 1.0])
    x = np.cross(up, z)
    x = x / (np.linalg.norm(x) or 1.0)
    y = np.cross(z, x)
    return C.mat_quat(np.column_stack([x, y, z]))


def glb_actors(actors, rig, path, name, camera=None, fps=60, yfov=None):
    """several actors' clips (actor -> (clip, look[, visible per frame]); actor None = one clip, its parts unprefixed)
    and, for a cutscene, its planned CAMERA (per frame {loc, target} at `fps`: an animated glTF camera, the shot as
    directed) in ONE .glb, one
    animation over them all (a cutscene: two swordsmen on one clock) -> {nodes, frames, duration}"""
    blob = bytearray()
    views, accessors = [], []

    def add(data, fmt, comps, target=None, minmax=False):
        while len(blob) % 4:
            blob.append(0)
        off = len(blob)
        flat = [v for row in data for v in (row if isinstance(row, (list, tuple)) else [row])]
        blob.extend(struct.pack(f"<{len(flat)}{fmt}", *flat))
        view = {"buffer": 0, "byteOffset": off, "byteLength": len(blob) - off}
        if target:
            view["target"] = target
        views.append(view)
        acc = {"bufferView": len(views) - 1, "componentType": 5126 if fmt == "f" else 5123,
               "count": len(data), "type": {1: "SCALAR", 3: "VEC3", 4: "VEC4"}[comps]}
        if minmax:
            arr = np.asarray(data, float).reshape(len(data), comps)
            acc["min"] = [float(v) for v in arr.min(0)]
            acc["max"] = [float(v) for v in arr.max(0)]
        accessors.append(acc)
        return len(accessors) - 1

    nodes, meshes, materials = [], [], []
    channels, samplers = [], []
    groups, all_names, frames, duration = [], [], 0, 0.0
    for actor, spec in actors.items():
        clip, look = spec[0], spec[1]
        visible = spec[2] if len(spec) > 2 else None
        tr = tracks(clip, rig)
        sizes = dict(rig["sizes"])
        sw = clip.get("sword") or {}
        sizes["Sword"] = [0.08, float(sw.get("length") or 3.6), 0.25]
        colours = LOOKS.get(look, COLOURS)
        kids = []
        for part in [n for n in PARTS + ["Sword"] if n in tr]:
            label = part if actor is None else f"{actor} {part}"
            pos, nrm, idx = box(sizes.get(part, [1, 1, 1]))
            a_pos = add(pos, "f", 3, 34962, minmax=True)
            a_nrm = add(nrm, "f", 3, 34962)
            a_idx = add(idx, "H", 1, 34963)
            materials.append({"name": label, "pbrMetallicRoughness": {
                "baseColorFactor": list(colours.get(part, (0.8, 0.8, 0.8))) + [1.0],
                "metallicFactor": 0.6 if part == "Sword" else 0.0, "roughnessFactor": 0.5}})
            meshes.append({"name": label, "primitives": [{"attributes": {"POSITION": a_pos, "NORMAL": a_nrm},
                                                          "indices": a_idx, "material": len(materials) - 1}]})
            times, tl, rl = tr[part]
            nodes.append({"name": label, "mesh": len(meshes) - 1, "translation": tl[0], "rotation": rl[0]})
            kids.append(len(nodes) - 1)
            all_names.append(label)
            a_t = add(times, "f", 1, minmax=True)
            for path_, values in (("translation", tl), ("rotation", rl)):
                samplers.append({"input": a_t, "output": add(values, "f", len(values[0])), "interpolation": "LINEAR"})
                channels.append({"sampler": len(samplers) - 1, "target": {"node": len(nodes) - 1, "path": path_}})
        frames = max(frames, len(clip["times"]))
        duration = max(duration, float(clip["times"][-1]))
        if actor is None:
            groups += kids
        else:
            nodes.append({"name": str(actor), "children": kids})
            groups.append(len(nodes) - 1)
            if visible and not all(visible):
                # hidden (a teleport's gap) = the actor's group scaled to 0, STEP: on and off on the frame
                ts = [float(t) for t in clip["times"]]
                vis = (list(visible) + [visible[-1]] * len(ts))[:len(ts)]   # (a short list keeps its last state)
                sc = [[1.0, 1.0, 1.0] if v else [0.0, 0.0, 0.0] for v in vis]
                samplers.append({"input": add(ts, "f", 1, minmax=True), "output": add(sc, "f", 3),
                                 "interpolation": "STEP"})
                channels.append({"sampler": len(samplers) - 1, "target": {"node": len(nodes) - 1, "path": "scale"}})
    cameras = []
    if camera:
        # the directed shot: 32 mm on a 36 mm sensor at 16:9 (the render's lens) unless given
        cameras.append({"type": "perspective", "name": "Planned camera", "perspective": {
            "yfov": float(yfov or 2 * math.atan(18 / 32 * 9 / 16)), "aspectRatio": 16 / 9,
            "znear": 0.1, "zfar": 1000.0}})
        ts = [i / fps for i in range(len(camera))]
        tl = [[float(v) for v in k["loc"]] for k in camera]
        rl, prev = [], None
        for k in camera:
            prev = look_quat(k["loc"], k["target"], prev)
            rl.append(prev)
        rl = continuous(rl)
        nodes.append({"name": "Planned camera", "camera": 0, "translation": tl[0], "rotation": rl[0]})
        groups.append(len(nodes) - 1)
        a_t = add(ts, "f", 1, minmax=True)
        for path_, values in (("translation", tl), ("rotation", rl)):
            samplers.append({"input": a_t, "output": add(values, "f", len(values[0])), "interpolation": "LINEAR"})
            channels.append({"sampler": len(samplers) - 1, "target": {"node": len(nodes) - 1, "path": path_}})
    nodes.append({"name": name, "children": groups})
    doc = {"asset": {"version": "2.0", "generator": "roblox-kit export_clip.py"},
           "scene": 0, "scenes": [{"name": name, "nodes": [len(nodes) - 1]}],
           "nodes": nodes, "meshes": meshes, "materials": materials,
           "animations": [{"name": name, "channels": channels, "samplers": samplers}],
           "accessors": accessors, "bufferViews": views, "buffers": [{"byteLength": len(blob)}]}
    if cameras:
        doc["cameras"] = cameras
    while len(blob) % 4:
        blob.append(0)
    doc["buffers"][0]["byteLength"] = len(blob)
    js = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    js += b" " * ((4 - len(js) % 4) % 4)
    with open(path, "wb") as fh:
        fh.write(struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(js) + 8 + len(blob)))
        fh.write(struct.pack("<II", len(js), 0x4E4F534A) + js)
        fh.write(struct.pack("<II", len(blob), 0x004E4942) + bytes(blob))
    return {"nodes": all_names, "frames": frames, "duration": duration}


def read_glb(path):
    """(json, bin) of a .glb - the format's own two chunks"""
    data = open(path, "rb").read()
    magic, version, total = struct.unpack_from("<III", data, 0)
    if magic != 0x46546C67 or version != 2 or total != len(data):
        raise ValueError(f"{path}: not a glTF 2.0 binary")
    n, kind = struct.unpack_from("<II", data, 12)
    if kind != 0x4E4F534A:
        raise ValueError(f"{path}: the first chunk is not JSON")
    doc = json.loads(data[20:20 + n])
    m, kind2 = struct.unpack_from("<II", data, 20 + n)
    if kind2 != 0x004E4942:
        raise ValueError(f"{path}: the second chunk is not BIN")
    return doc, data[28 + n:28 + n + m]


def gltf_json(glb_path, out_path):
    """the same scene as a .gltf (JSON, its buffer embedded as base64): one text file, for places that take JSON"""
    import base64
    doc, blob = read_glb(glb_path)
    doc["buffers"][0]["uri"] = "data:application/octet-stream;base64," + base64.b64encode(blob).decode("ascii")
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, separators=(",", ":"))
    return out_path


FBX_SCRIPT = """
import bpy, sys
src, dst = sys.argv[sys.argv.index("--") + 1:][:2]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=src)
bpy.ops.export_scene.fbx(filepath=dst, bake_anim=True, bake_anim_use_all_actions=False, add_leaf_bones=False,
                         axis_forward="-Z", axis_up="Y")
print("FBX_OK")
"""

PRIORITY_ENUM = {
    "Idle": 0,
    "Movement": 1,
    "Action": 2,
    "Action2": 3,
    "Action3": 4,
    "Action4": 5,
    "Core": 1000,
}

MARKER_ORDER_RANK = {
    "PairStart": 0,
    "Swing": 1,
    "ActiveStart": 2,
    "Smear": 3,
    "Hit": 4,
    "ReactHit": 4,
    "Commit": 5,
    "FootL": 6,
    "FootR": 6,
    "Takeoff": 6,
    "Apex": 7,
    "Land": 8,
    "PivotPlant": 8,
    "PairEnd": 9,
}


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def normalize_event_markers(clip, rig, category="combat"):
    """Return a clean, monotonically sorted KeyframeMarker timing table for Roblox Studio export.

    Preserves all authored events and fills standard combat (`Swing`, `ActiveStart`, `Smear`, `Hit`)
    or locomotion (`FootL`, `FootR`) markers when absent so runtime scripts always receive a
    complete, deterministic event contract.
    """
    times = [float(t) for t in (clip.get("times") or [0.0])]
    dur = float(times[-1]) if times else 0.0
    cat = str(category or "combat").strip().lower()

    raw = []
    for ev in clip.get("events") or []:
        if not isinstance(ev, dict) or not str(ev.get("name") or "").strip():
            continue
        t_val = float(ev.get("t", 0.0))
        if not math.isfinite(t_val):
            continue
        t_clamped = round(max(0.0, min(dur, t_val)), 6)
        raw.append({
            "name": str(ev["name"]).strip(),
            "t": t_clamped,
            "value": str(ev.get("value", ev.get("by", "")) or ""),
        })

    existing_names = {m["name"] for m in raw}

    if cat == "combat":
        hit_times = sorted(m["t"] for m in raw if m["name"].lower() in C.HIT_NAMES)
        if hit_times:
            first_hit = hit_times[0]
            if "Swing" not in existing_names:
                t_swing = round(max(0.0, first_hit - 0.14), 6)
                raw.append({"name": "Swing", "t": t_swing, "value": "auto"})
            if "ActiveStart" not in existing_names:
                t_swing = min((m["t"] for m in raw if m["name"] == "Swing"), default=0.0)
                t_act = round(max(t_swing, first_hit - 0.04), 6)
                raw.append({"name": "ActiveStart", "t": t_act, "value": "auto"})
            if "Smear" not in existing_names:
                t_act = min((m["t"] for m in raw if m["name"] == "ActiveStart"), default=0.0)
                t_smear = round(max(t_act, min(first_hit, first_hit - (1.0 / 60.0))), 6)
                raw.append({"name": "Smear", "t": t_smear, "value": "auto"})
    elif cat == "locomotion" and not ({"FootL", "FootR"} & existing_names) and len(times) >= 4:
        try:
            W = C.world_frames(clip, rig)
            ground = float(C.rest_ground(rig, ["Left Leg", "Right Leg"]) or -3.0)
            thresh = ground + float(C.CONTACT)
            sole = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
            for leg, mname in (("Left Leg", "FootL"), ("Right Leg", "FootR")):
                if leg not in W[0]:
                    continue
                on = [float((w[leg] @ sole)[1]) <= thresh for w in W]
                for idx in range(1, len(on)):
                    if on[idx] and not on[idx - 1]:
                        raw.append({"name": mname, "t": round(times[idx], 6), "value": leg})
        except Exception:
            pass

    raw.sort(key=lambda m: (float(m["t"]), MARKER_ORDER_RANK.get(m["name"], 50), m["name"]))
    dedup = []
    seen = set()
    for m in raw:
        key = (m["name"], round(float(m["t"]), 5))
        if key not in seen:
            seen.add(key)
            dedup.append(m)
    return dedup


def validate_event_markers(markers, duration, category="combat"):
    """Validate KeyframeMarker table: finite bounded timestamps, strict monotonic ordering, valid combat sequence."""
    failures = []
    prev_t = -1.0
    dur = float(duration)
    for idx, m in enumerate(markers or []):
        if not isinstance(m, dict):
            failures.append(f"marker[{idx}]: expected object")
            continue
        name = str(m.get("name") or "").strip()
        if not name:
            failures.append(f"marker[{idx}]: missing name")
        try:
            t_val = float(m.get("t"))
        except (TypeError, ValueError):
            failures.append(f"marker[{idx}] ({name}): non-numeric timestamp")
            continue
        if not math.isfinite(t_val):
            failures.append(f"marker[{idx}] ({name}): non-finite timestamp")
            continue
        if t_val < -1e-6 or t_val > dur + 1e-4:
            failures.append(f"marker[{idx}] ({name}): t={t_val:.4f} outside [0, {dur:.4f}]")
        if t_val < prev_t - 1e-9:
            failures.append(f"marker[{idx}] ({name}): non-monotonic t={t_val:.4f} < prev {prev_t:.4f}")
        prev_t = t_val

    by_name = {}
    for m in markers or []:
        if isinstance(m, dict) and m.get("name"):
            by_name.setdefault(str(m["name"]), []).append(float(m.get("t", 0.0)))

    if str(category or "").lower() == "combat" and "Hit" in by_name:
        h0 = min(by_name["Hit"])
        if "Swing" in by_name and min(by_name["Swing"]) > h0 + 1e-6:
            failures.append("marker_order: Swing occurs after Hit")
        if "ActiveStart" in by_name and min(by_name["ActiveStart"]) > h0 + 1e-6:
            failures.append("marker_order: ActiveStart occurs after Hit")
        if "Swing" in by_name and "ActiveStart" in by_name and min(by_name["Swing"]) > min(by_name["ActiveStart"]) + 1e-6:
            failures.append("marker_order: Swing occurs after ActiveStart")

    return {
        "schema": 1,
        "status": "pass" if not failures else "fail",
        "pass": len(failures) == 0,
        "count": len(markers or []),
        "monotonic": not any("non-monotonic" in f for f in failures),
        "duration": round(dur, 6),
        "markers": list(markers or []),
        "failures": failures,
    }


def _cframe_xml(M):
    """Format a 4x4 numpy matrix as a Roblox XML CoordinateFrame property."""
    return (
        f'<CoordinateFrame name="CFrame">'
        f"<X>{M[0, 3]:.6f}</X><Y>{M[1, 3]:.6f}</Y><Z>{M[2, 3]:.6f}</Z>"
        f"<R00>{M[0, 0]:.6f}</R00><R01>{M[0, 1]:.6f}</R01><R02>{M[0, 2]:.6f}</R02>"
        f"<R10>{M[1, 0]:.6f}</R10><R11>{M[1, 1]:.6f}</R11><R12>{M[1, 2]:.6f}</R12>"
        f"<R20>{M[2, 0]:.6f}</R20><R21>{M[2, 1]:.6f}</R21><R22>{M[2, 2]:.6f}</R22>"
        f"</CoordinateFrame>"
    )


def _pose_transform_matrix(frame_7, rig, part):
    """Convert character-space joint frame [qx,qy,qz,qw,px,py,pz] to Roblox Motor6D.Transform matrix."""
    R_char = C.quat_mat(frame_7[:4])
    p_char = np.array([float(frame_7[4]), float(frame_7[5]), float(frame_7[6])], dtype=float)
    jdef = (rig.get("joints") or {}).get(part)
    if not jdef or "c0" not in jdef:
        M = np.eye(4, dtype=float)
        M[:3, :3] = R_char
        M[:3, 3] = p_char
        return M
    c0 = jdef["c0"]
    if isinstance(c0, (list, tuple)) and len(c0) == 12:
        # Canonical Roblox CFrame [x, y, z, r00..r22] — match clip.py / frame_contract.ENGINE_POSES exactly
        tj, pj = C.joint_space(rig, part, R_char, p_char)
    elif isinstance(c0, dict) and "rot" in c0:
        R0 = C.euler_mat(c0["rot"])
        tj = R0.T @ R_char @ R0
        pj = R0.T @ p_char
    else:
        c0_arr = np.asarray(c0, dtype=float)
        if c0_arr.shape == (3, 3):
            R0 = c0_arr
            tj = R0.T @ R_char @ R0
            pj = R0.T @ p_char
        else:
            tj, pj = R_char, p_char
    M = np.eye(4, dtype=float)
    M[:3, :3] = tj
    M[:3, 3] = pj
    return M


def write_rbxmx(clip, rig, out_path, markers=None):
    """Write a ready-to-import Roblox Studio XML KeyframeSequence (.rbxmx) with KeyframeMarkers."""
    times = [float(t) for t in (clip.get("times") or [])]
    if not times:
        raise ValueError("clip has no frames to export to .rbxmx")
    name = str(clip.get("name") or os.path.splitext(os.path.basename(out_path))[0])
    loop_str = "true" if clip.get("loop") else "false"
    prio_val = PRIORITY_ENUM.get(str(clip.get("priority") or "Action"), 2)
    joints = clip.get("joints") or {}

    # Assign each marker to its nearest keyframe index
    markers_by_frame = {}
    t_arr = np.asarray(times, dtype=float)
    for m in markers or []:
        idx = int(np.argmin(np.abs(t_arr - float(m["t"]))))
        markers_by_frame.setdefault(idx, []).append(m)

    id_mat = np.eye(4, dtype=float)
    child_parts = [p for p in ("Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg") if p in joints and joints[p].get("frames")]
    root_track = clip.get("root") if isinstance(clip.get("root"), list) and len(clip["root"]) == len(times) else None
    is_r6 = str(clip.get("rig") or "R6").upper() == "R6"
    grip_track = clip.get("grip") if (is_r6 and isinstance(clip.get("grip"), list) and len(clip["grip"]) == len(times)) else None
    grip_left_track = clip.get("grip_left") if (is_r6 and isinstance(clip.get("grip_left"), list) and len(clip["grip_left"]) == len(times)) else None
    sw = clip.get("sword") if isinstance(clip.get("sword"), dict) else None
    hand_off = float(sw.get("grip") or 0.0) / 2.0 if (sw and sw.get("grip_origin") == "hand") else 0.0

    props_on = {}
    if is_r6 and isinstance(clip.get("props"), dict):
        for p_name in sorted(clip["props"]):
            pr = clip["props"][p_name]
            if not isinstance(pr, dict):
                continue
            p_frames = pr.get("frames")
            carrier = pr.get("carrier")
            if isinstance(p_frames, list) and len(p_frames) == len(times) and isinstance(carrier, str):
                props_on.setdefault(carrier, []).append((str(p_name), p_frames))

    def _emit_child_pose(lines_out, indent, pose_name, M):
        lines_out.append(f'{indent}<Item class="Pose">')
        lines_out.append(f"{indent} <Properties>")
        lines_out.append(f'{indent}  <string name="Name">{_xml_esc(pose_name)}</string>')
        lines_out.append(f"{indent}  {_cframe_xml(M)}")
        lines_out.append(f'{indent}  <float name="Weight">1</float>')
        lines_out.append(f'{indent}  <token name="EasingStyle">0</token>')
        lines_out.append(f'{indent}  <token name="EasingDirection">0</token>')
        lines_out.append(f"{indent} </Properties>")
        lines_out.append(f"{indent}</Item>")

    def _grip_matrix(g_frame, off=0.0):
        R_g = C.quat_mat(g_frame[:4])
        pos = np.array([float(g_frame[4]), float(g_frame[5]), float(g_frame[6])], dtype=float)
        if off > 0.0:
            y_axis = R_g[:, 1]
            pos = pos + off * y_axis
            pos = float(np.dot(y_axis, pos)) * y_axis
        M_g = np.eye(4, dtype=float)
        M_g[:3, :3] = R_g
        M_g[:3, 3] = pos
        return M_g

    lines = [
        '<roblox xmlns:xmime="http://www.w3.org/2005/05/xmlmime" version="4">',
        ' <Item class="KeyframeSequence">',
        "  <Properties>",
        f'   <string name="Name">{_xml_esc(name)}</string>',
        f'   <bool name="Loop">{loop_str}</bool>',
        f'   <token name="Priority">{prio_val}</token>',
        "  </Properties>",
    ]

    for i, t_val in enumerate(times):
        lines.append('  <Item class="Keyframe">')
        lines.append("   <Properties>")
        lines.append('    <string name="Name">Keyframe</string>')
        lines.append(f'    <float name="Time">{t_val:.6f}</float>')
        lines.append("   </Properties>")

        for mk in markers_by_frame.get(i, []):
            lines.append('   <Item class="KeyframeMarker">')
            lines.append("    <Properties>")
            lines.append(f'     <string name="Name">{_xml_esc(str(mk["name"]))}</string>')
            lines.append(f'     <string name="Value">{_xml_esc(str(mk.get("value", "")))}</string>')
            lines.append("    </Properties>")
            lines.append("   </Item>")

        # HumanoidRootPart (Weight=0 container) -> Torso -> limbs
        lines.append('   <Item class="Pose">')
        lines.append("    <Properties>")
        lines.append('     <string name="Name">HumanoidRootPart</string>')
        lines.append(f"     {_cframe_xml(id_mat)}")
        lines.append('     <float name="Weight">0</float>')
        lines.append("    </Properties>")

        tor_fr = (joints.get("Torso") or {}).get("frames")
        tor_frame = tor_fr[i] if (tor_fr and i < len(tor_fr)) else [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]
        if root_track is not None:
            rf = root_track[i]
            R_root = C.quat_mat(rf[:4])
            p_root = np.array([float(rf[4]), float(rf[5]), float(rf[6])], dtype=float)
            R_tor = C.quat_mat(tor_frame[:4])
            p_tor = np.array([float(tor_frame[4]), float(tor_frame[5]), float(tor_frame[6])], dtype=float)
            q_comp = C.mat_quat(R_root @ R_tor)
            p_comp = R_root @ p_tor + p_root
            tor_frame = [float(v) for v in q_comp] + [float(v) for v in p_comp]
        tor_M = _pose_transform_matrix(tor_frame, rig, "Torso") if (tor_fr and i < len(tor_fr)) or root_track is not None else id_mat
        lines.append('    <Item class="Pose">')
        lines.append("     <Properties>")
        lines.append('      <string name="Name">Torso</string>')
        lines.append(f"      {_cframe_xml(tor_M)}")
        lines.append('      <float name="Weight">1</float>')
        lines.append('      <token name="EasingStyle">0</token>')
        lines.append('      <token name="EasingDirection">0</token>')
        lines.append("     </Properties>")

        for part in child_parts:
            p_fr = joints[part]["frames"]
            p_M = _pose_transform_matrix(p_fr[i], rig, part) if i < len(p_fr) else id_mat
            lines.append('     <Item class="Pose">')
            lines.append("      <Properties>")
            lines.append(f'       <string name="Name">{_xml_esc(part)}</string>')
            lines.append(f"       {_cframe_xml(p_M)}")
            lines.append('       <float name="Weight">1</float>')
            lines.append('       <token name="EasingStyle">0</token>')
            lines.append('       <token name="EasingDirection">0</token>')
            lines.append("      </Properties>")
            handle_track = grip_track if part == "Right Arm" else (grip_left_track if part == "Left Arm" else None)
            if handle_track is not None:
                _emit_child_pose(lines, "      ", "Handle", _grip_matrix(handle_track[i], hand_off if part == "Right Arm" else 0.0))
            for pr_name, pr_frames in props_on.get(part, ()):
                _emit_child_pose(lines, "      ", pr_name, _grip_matrix(pr_frames[i], 0.0))
            lines.append("     </Item>")

        for pr_name, pr_frames in props_on.get("Torso", ()):
            _emit_child_pose(lines, "     ", pr_name, _grip_matrix(pr_frames[i], 0.0))

        lines.append("    </Item>")  # Torso
        for pr_name, pr_frames in props_on.get("HumanoidRootPart", ()):
            _emit_child_pose(lines, "    ", pr_name, _grip_matrix(pr_frames[i], 0.0))
        lines.append("   </Item>")   # HumanoidRootPart
        lines.append("  </Item>")     # Keyframe

    lines.append(" </Item>")
    lines.append("</roblox>")
    xml_text = "\n".join(lines) + "\n"

    # Self-verify well-formed XML before writing
    ET.fromstring(xml_text)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(xml_text)
    return {
        "rbxmx": out_path,
        "frames": len(times),
        "markers": len(markers or []),
        "sha256": _sha256_file(out_path),
    }


def _safe_rel(path, root):
    try:
        if os.path.commonpath([os.path.abspath(path), os.path.abspath(root)]) == os.path.abspath(root):
            return os.path.relpath(path, root).replace("\\", "/")
    except ValueError:
        pass
    return path.replace("\\", "/")


def export_studio_bundle(clip_path, out_dir, name=None, category="combat", root=ROOT):
    """Export `.glb`, Roblox Studio `.rbxmx` KeyframeSequence, and verified `.markers.json` bundle."""
    clip = C.load_clip(clip_path)
    if str(clip.get("rig") or "R6").upper() != "R6":
        raise ValueError(f"{clip_path}: expected R6 clip for studio bundle export, got {clip.get('rig')!r}")
    rig = _load_rig("r6", root=root)
    piece = str(name or clip.get("name") or os.path.splitext(os.path.basename(clip_path))[0])
    os.makedirs(out_dir, exist_ok=True)

    glb_path = os.path.join(out_dir, f"{piece}.glb")
    rbxmx_path = os.path.join(out_dir, f"{piece}.rbxmx")
    markers_path = os.path.join(out_dir, f"{piece}.markers.json")

    glb_info = glb(clip, rig, glb_path)
    markers = normalize_event_markers(clip, rig, category=category)
    dur = float((clip.get("times") or [0.0])[-1])
    mv = validate_event_markers(markers, dur, category=category)
    rbx_info = write_rbxmx(clip, rig, rbxmx_path, markers=markers)

    glb_sha = _sha256_file(glb_path)
    rbx_sha = rbx_info["sha256"]
    marker_doc = {
        "schema": 1,
        "piece": piece,
        "category": category,
        "fps": int(round(C.clip_fps(clip))),
        "frames": glb_info["frames"],
        "duration": round(dur, 6),
        "artifacts": {
            "glb": _safe_rel(glb_path, root),
            "glb_sha256": glb_sha,
            "rbxmx": _safe_rel(rbxmx_path, root),
            "rbxmx_sha256": rbx_sha,
        },
        "validation": mv,
        "markers": markers,
    }
    with open(markers_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(marker_doc, fh, indent=1)
        fh.write("\n")

    return {
        "schema": 1,
        "status": "pass" if mv["pass"] else "fail",
        "pass": mv["pass"],
        "piece": piece,
        "frames": glb_info["frames"],
        "duration": round(dur, 6),
        "nodes": glb_info["nodes"],
        "glb": _safe_rel(glb_path, root),
        "glb_sha256": glb_sha,
        "rbxmx": _safe_rel(rbxmx_path, root),
        "rbxmx_sha256": rbx_sha,
        "markers_json": _safe_rel(markers_path, root),
        "markers_sha256": _sha256_file(markers_path),
        "marker_validation": mv,
    }


def fbx(glb_path, fbx_path):
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:                 # (its own folder: two exports never share a script)
        script = os.path.join(tmp, "export_fbx.py")
        with open(script, "w", encoding="utf-8") as fh:
            fh.write(FBX_SCRIPT)
        try:
            p = subprocess.run([ML.BLENDER, "-b", "--factory-startup", "--python-exit-code", "2", "-P", script, "--",
                                os.path.abspath(glb_path), os.path.abspath(fbx_path)],
                               capture_output=True, text=True, encoding="utf-8", errors="replace")
        except OSError as e:
            return False, f"Blender could not run ({ML.BLENDER}): {e}"
    return p.returncode == 0 and "FBX_OK" in p.stdout and os.path.isfile(fbx_path), (p.stderr or p.stdout)[-800:]


def _flag_val(argv, flag, default=None):
    if flag not in argv:
        return default
    idx = argv.index(flag)
    if idx + 1 >= len(argv) or argv[idx + 1].startswith("--"):
        raise ValueError(f"{flag} requires a value")
    return argv[idx + 1]


def main(argv, root=ROOT):
    if len(argv) < 2:
        print(__doc__)
        return 2
    try:
        return _main_impl(argv, root=root)
    except ValueError as e:
        ML.emit("fail", f"export_clip: {e}", "supply a value after each flag")
        return 2


def _main_impl(argv, root=ROOT):
    src, out = argv[0], argv[1]
    if "--cutscene" in argv:
        # a planned cutscene (kit/anim/cutscene.py's scene.json): every actor's composed clip on one clock
        scene = json.load(open(src, encoding="utf-8"))
        acts = {nm: (C.load_clip(a["clip"]), a.get("look", "noob"), a.get("visible"))
                for nm, a in scene["actors"].items()}
        wrong = [nm for nm, v in acts.items() if v[0].get("rig") != "R6"]
        if wrong:
            ML.emit("fail", f"{src}: actor(s) {', '.join(wrong)} are not R6 clips", "re-plan the cutscene")
            return 1
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        info = glb_actors(acts, _load_rig("r6", root=root), out, scene.get("name", "Cutscene"), camera=scene.get("camera"),
                          fps=int(scene.get("fps") or 60))
        msg = f"{info['frames']} frames ({info['duration']:.2f} s), {len(acts)} actors, {len(info['nodes'])} nodes -> {out}"
        if "--gltf" in argv:
            msg += f" + {gltf_json(out, os.path.splitext(out)[0] + '.gltf')}"
        if "--fbx" in argv:
            fp = _flag_val(argv, "--fbx")
            ok, tail = fbx(out, fp)
            if not ok:
                ML.emit("fail", f"glb written ({msg}) but the FBX export failed: {tail}", "read Blender's output")
                return 1
            msg += f" + {fp}"
        ML.emit("pass", f"exported cutscene {scene.get('name')}: {msg}", "open it in Blender / any glTF viewer")
        return 0
    if "--studio-bundle" in argv:
        out_dir = _flag_val(argv, "--studio-bundle")
        cat = _flag_val(argv, "--category", "combat")
        nm = _flag_val(argv, "--name", None)
        rep = export_studio_bundle(src, out_dir, name=nm, category=cat, root=root)
        ML.emit(
            rep["status"],
            f"studio bundle {rep['piece']}: {rep['frames']}f, {rep['marker_validation']['count']} markers -> {out_dir}",
            "import .rbxmx in Roblox Studio or open .glb",
            bundle=rep,
        )
        return 0 if rep["pass"] else 1
    clip = C.load_clip(src)
    if clip.get("rig") != "R6":
        ML.emit("fail", f"{src} is a {clip.get('rig')} clip: export the R6 one (build/animations/<Name>.r6.clip.json)",
                "pass the .r6.clip.json")
        return 1
    # Validate all flag values upfront before writing any output files
    cat = _flag_val(argv, "--category", "combat") if ("--rbxmx" in argv or "--markers" in argv) else None
    rp = _flag_val(argv, "--rbxmx") if "--rbxmx" in argv else None
    mp = _flag_val(argv, "--markers") if "--markers" in argv else None
    fp = _flag_val(argv, "--fbx") if "--fbx" in argv else None
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    rig = _load_rig("r6", root=root)
    info = glb(clip, rig, out)
    msg = f"{info['frames']} frames ({info['duration']:.2f} s), nodes {', '.join(info['nodes'])} -> {out}"
    if "--gltf" in argv:
        msg += f" + {gltf_json(out, os.path.splitext(out)[0] + '.gltf')}"
    if rp is not None or mp is not None:
        mks = normalize_event_markers(clip, rig, category=cat)
        mv = validate_event_markers(mks, float(clip["times"][-1]), category=cat)
        if not mv["pass"]:
            ML.emit("fail", f"marker contract failed: {mv['failures']}", "fix clip events")
            return 1
        if rp is not None:
            write_rbxmx(clip, rig, rp, markers=mks)
            msg += f" + {rp}"
        if mp is not None:
            os.makedirs(os.path.dirname(os.path.abspath(mp)), exist_ok=True)
            with open(mp, "w", encoding="utf-8", newline="\n") as fh:
                json.dump({"schema": 1, "validation": mv, "markers": mks}, fh, indent=1)
                fh.write("\n")
            msg += f" + {mp}"
    if fp is not None:
        ok, tail = fbx(out, fp)
        if not ok:
            ML.emit("fail", f"glb written ({msg}) but the FBX export failed: {tail}", "read Blender's output")
            return 1
        msg += f" + {fp}"
    ML.emit("pass", f"exported {clip.get('name')}: {msg}", "open it in Blender / any glTF viewer")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
