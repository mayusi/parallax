"""pose_bank.py — Searchable R6 Pose Bank & Timing Skeleton Extractor.

Preserves the existing loved-library pose bank API (`build`, `load`, `phases`, `describe`,
`yaw_pitch_roll`, `end_of`) used by `craft.py`, `learn_compose.py`, and `rebuild_data.py`,
while adding:
  1. Workspace clip indexing (`index_clips`) across `assets/animations/` and `build/animations/`.
  2. Geometric + metadata/tag search (`query("low guard, blade right", top_k=5)` and `query_by_pose`).
  3. Pure-rhythm timing skeleton extraction (`extract_timing_skeleton(clip)`), lifting ONLY
     wind-up / strike / hold-hitstop / recovery ratios and event offsets without copying pose look.

CLI (single-line JSON verdict on stdout):
    python kit/anim/pose_bank.py index [--out <bank.json>] [--dirs <dir1,dir2>]
    python kit/anim/pose_bank.py query "<text query>" [--top-k 5] [--bank <bank.json>]
    python kit/anim/pose_bank.py skeleton <clip.json> [--out <skeleton.json>]
    python kit/anim/pose_bank.py build
    python kit/anim/pose_bank.py stats
"""

from __future__ import annotations

from collections import Counter
import glob
import json
import math
import os
import re
import sys
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402
import motion_core as MC  # noqa: E402

LIB = os.path.join("_artifacts", "r6lib")
BANK = os.path.join(LIB, "pose_bank.json")
SEARCH_BANK = os.path.join("build", "animations", "pose_bank_index.json")
PICKS = os.path.join("assets", "animations", "library", "owner_picks.json")
ARM_END = np.array([0.0, -1.0, 0.0])

_R6_REQUIRED_JOINTS = ("Torso", "Right Arm", "Left Arm", "Right Leg", "Left Leg")


# ---------------------------------------------------------------------------
# Existing Pose Bank Core (preserved for craft.py / learn_compose.py / rebuild_data.py)
# ---------------------------------------------------------------------------

def yaw_pitch_roll(m):
    """the torso's heading (deg, + = turned to its right), forward lean (+ = bent forward) and roll"""
    R = np.asarray(m)[:3, :3]
    f = R @ np.array([0.0, 0.0, -1.0])
    yaw = math.degrees(math.atan2(-f[0], -f[2]))
    pitch = math.degrees(math.asin(max(-1.0, min(1.0, -f[1]))))
    right = R @ np.array([1.0, 0.0, 0.0])
    roll = math.degrees(math.asin(max(-1.0, min(1.0, -right[1]))))
    return -yaw, pitch, roll


def end_of(w, part):
    m = np.asarray(w[part])
    return m[:3, :3] @ ARM_END + m[:3, 3]


def phases(c, rig):
    W = C.world_frames(c, rig)
    fps = MC.clip_fps(c, default=30.0)
    arms = [p for p in ("Right Arm", "Left Arm") if p in W[0]]
    if not arms or len(W) < 4:
        return None, None
    P = np.array([[end_of(w, p) for p in arms] for w in W])          # frames x arms x 3
    s = np.linalg.norm(np.diff(P, axis=0), axis=2).max(axis=1) * fps  # the fastest arm's speed per frame step
    k = int(np.argmax(s))
    g = P[0]
    pause = [i for i in range(1, len(s) - 1) if s[i] <= s[i - 1] and s[i] <= s[i + 1]]
    before = [i for i in pause if i < k] or [max(0, k - 3)]
    wind = max(before, key=lambda i: float(np.linalg.norm(P[i] - g)))
    after = [i for i in pause if i > k] or [min(len(W) - 1, k + 3)]
    follow = after[0]
    return W, {"guard": 0, "wind": wind, "strike": k + 1, "follow": follow, "end": len(W) - 1}


def describe(c, W, i, rig):
    w, w0 = W[i], W[0]
    t, t0 = np.asarray(w["Torso"]), np.asarray(w0["Torso"])
    y, p, r = yaw_pitch_roll(t)
    y0, p0, r0 = yaw_pitch_roll(t0)
    Rt = t[:3, :3]
    d: dict[str, Any] = {
        "turn": round((y - y0 + 180) % 360 - 180, 1),
        "lean": round(p, 1),
        "roll": round(r, 1),
        "hip": round(float(t[1, 3] - t0[1, 3]), 3),
    }
    hl = {}
    for p_ in ("Right Arm", "Left Arm"):
        if p_ in w:
            hl[p_] = [round(float(v), 3) for v in Rt.T @ (end_of(w, p_) - t[:3, 3])]
    d["hands_local"] = hl
    if len(hl) == 2:
        d["hands_gap"] = round(float(np.linalg.norm(np.array(hl["Right Arm"]) - np.array(hl["Left Arm"]))), 3)
    feet = {}
    for p_ in ("Right Leg", "Left Leg"):
        if p_ in w:
            e = end_of(w, p_)
            feet[p_] = [round(float(e[0]), 3), round(float(e[1]), 3), round(float(e[2]), 3)]
    d["feet"] = feet
    d["dirs"] = {
        p_: [round(float(v), 4) for v in Rt.T @ (np.asarray(w[p_])[:3, :3] @ ARM_END)]
        for p_ in ("Right Arm", "Left Arm", "Right Leg", "Left Leg")
        if p_ in w
    }
    if len(feet) == 2:
        a, b = np.array(feet["Right Leg"]), np.array(feet["Left Leg"])
        d["width"] = round(float(np.linalg.norm((a - b)[[0, 2]])), 3)
    d["joints"] = {j: [round(float(v), 5) for v in c["joints"][j]["frames"][i]] for j in c["joints"]}
    return d


def build():
    rig = C.load_rig("r6", root=ROOT)
    picks = json.load(open(PICKS, encoding="utf-8"))["picks"]
    bank, n = [], 0
    for r in picks:
        if r["verdict"] != "love" or r["laggy"] or r["kind"] == "dance":
            continue
        path = os.path.join(LIB, "clips", f"{r['id']}.clip.json")
        if not os.path.isfile(path):
            continue
        c = json.load(open(path, encoding="utf-8"))
        W, ph = phases(c, rig)
        if not ph:
            continue
        n += 1
        fps = MC.clip_fps(c, default=30.0)
        for name, i in ph.items():
            e = describe(c, W, i, rig)
            e.update({
                "clip": r["id"],
                "name": r["name"],
                "pack": r["pack"],
                "kind": r["kind"],
                "phase": name,
                "frame": i,
                "t": round(i / fps, 4),
                "duration": round(float(c["times"][-1]), 4),
                "has_legs": "Right Leg" in c["joints"] and "Left Leg" in c["joints"],
            })
            bank.append(e)
    os.makedirs(LIB, exist_ok=True)
    with open(BANK, "w", encoding="utf-8") as fh:
        json.dump({"clips": n, "poses": bank}, fh)
    return n, bank


def load():
    return json.load(open(BANK, encoding="utf-8"))["poses"]


# ---------------------------------------------------------------------------
# Section 4: Searchable Workspace R6 Pose Bank
# ---------------------------------------------------------------------------

def _tokenize(text: str) -> list[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(text or ""))
    spaced = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", spaced)
    return [tok for tok in re.findall(r"[a-z0-9]+", spaced.lower()) if len(tok) >= 2]


def _geometric_features_and_tags(
    clip_data: dict[str, Any],
    W: list[dict[str, np.ndarray]],
    idx: int,
    phase: str,
    desc: dict[str, Any],
) -> tuple[list[float], list[str], dict[str, Any]]:
    """Compute a fixed-length geometric pose vector + semantic pose tags for indexing & query matching."""
    w = W[idx]
    torso = np.asarray(w["Torso"], dtype=float)
    Rt = torso[:3, :3]
    tp = torso[:3, 3]

    rh_loc = np.asarray(desc.get("hands_local", {}).get("Right Arm", [1.5, -1.0, 0.0]), dtype=float)
    lh_loc = np.asarray(desc.get("hands_local", {}).get("Left Arm", [-1.5, -1.0, 0.0]), dtype=float)
    mean_hand_y = float(0.5 * (rh_loc[1] + lh_loc[1]))
    max_hand_y = float(max(rh_loc[1], lh_loc[1]))
    hand_side_x = float(0.5 * (rh_loc[0] + lh_loc[0]))
    hands_gap = float(desc.get("hands_gap", np.linalg.norm(rh_loc - lh_loc)))
    width = float(desc.get("width", 1.0))
    hip = float(desc.get("hip", 0.0))
    turn = float(desc.get("turn", 0.0))
    lean = float(desc.get("lean", 0.0))

    feet = desc.get("feet") or {}
    r_lift = float(feet.get("Right Leg", [0.5, -3.0, 0.0])[1] + 3.0)
    l_lift = float(feet.get("Left Leg", [-0.5, -3.0, 0.0])[1] + 3.0)
    max_foot_lift = max(r_lift, l_lift)

    # Weapon / blade local geometry if armed
    sw = clip_data.get("sword") if isinstance(clip_data.get("sword"), dict) else None
    has_blade = bool(sw and isinstance(sw.get("tip"), list) and len(sw["tip"]) > idx)
    blade_local = np.zeros(3, dtype=float)
    if has_blade:
        tip_w = np.asarray(sw["tip"][idx], dtype=float)
        blade_local = Rt.T @ (tip_w - tp)

    # Fixed 14-D geometric feature vector (all dimensionless / normalized scales)
    vec = [
        round(turn / 90.0, 4),
        round(lean / 45.0, 4),
        round(hip / 1.5, 4),
        round(width / 3.0, 4),
        round(rh_loc[0] / 2.5, 4),
        round(rh_loc[1] / 2.5, 4),
        round(rh_loc[2] / 2.5, 4),
        round(lh_loc[0] / 2.5, 4),
        round(lh_loc[1] / 2.5, 4),
        round(lh_loc[2] / 2.5, 4),
        round(hands_gap / 3.0, 4),
        round(max_foot_lift / 2.0, 4),
        1.0 if has_blade else 0.0,
        round(float(blade_local[0]) / 4.0, 4) if has_blade else 0.0,
    ]

    tags: set[str] = {phase}
    if phase == "guard":
        tags.add("ready")
        tags.add("stance")
    if phase == "wind":
        tags.update({"windup", "anticipation", "coil"})
    if phase == "follow":
        tags.update({"followthrough", "recovery"})

    # Height / guard level tags
    if mean_hand_y < 0.0 or (has_blade and blade_local[1] < 0.2):
        tags.add("low")
    elif max_hand_y > 1.1 or (has_blade and blade_local[1] > 1.5):
        tags.update({"high", "overhead"})
    else:
        tags.add("mid")

    # Lateral / side tags (character +X is right, -X is left)
    if has_blade:
        tags.update({"blade", "sword", "armed", "weapon"})
        if blade_local[0] >= 0.25 or rh_loc[0] >= 0.5:
            tags.add("right")
        if blade_local[0] <= -0.25 or rh_loc[0] <= -0.25:
            tags.add("left")
        if blade_local[1] < 0.35:
            tags.add("low")
        if blade_local[1] > 1.4:
            tags.update({"high", "overhead"})
    else:
        tags.add("unarmed")
        if hand_side_x >= 0.25 or rh_loc[0] > abs(lh_loc[0]) + 0.3:
            tags.add("right")
        if hand_side_x <= -0.25 or lh_loc[0] < -abs(rh_loc[0]) - 0.3:
            tags.add("left")

    if hands_gap <= 1.2:
        tags.update({"twohand", "grip"})
    if width >= 1.8:
        tags.update({"wide", "lunge"})
    if hip <= -0.25 or torso[1, 3] <= -0.25:
        tags.add("crouch")
    if lean >= 12.0:
        tags.add("lean")
    if max_foot_lift >= 0.6:
        tags.update({"kick", "airborne" if min(r_lift, l_lift) >= 0.5 else "step"})

    # Incorporate clip name & source metadata tokens
    name_str = str(clip_data.get("name") or "")
    src = clip_data.get("source") if isinstance(clip_data.get("source"), dict) else {}
    meta_str = f"{name_str} {src.get('prompt', '')} {src.get('archetype', '')} {src.get('kind', '')}"
    for tok in _tokenize(meta_str):
        tags.add(tok)

    geom_summary = {
        "has_blade": has_blade,
        "blade_local": [round(float(v), 3) for v in blade_local],
        "mean_hand_y": round(mean_hand_y, 3),
        "max_hand_y": round(max_hand_y, 3),
        "hand_side_x": round(hand_side_x, 3),
        "width": round(width, 3),
        "hip": round(hip, 3),
        "turn": round(turn, 1),
        "lean": round(lean, 1),
        "max_foot_lift": round(max_foot_lift, 3),
    }
    return vec, sorted(tags), geom_summary


def _discover_clip_paths(dirs: list[str] | None, root: str) -> list[str]:
    search_dirs = dirs if dirs is not None else [
        os.path.join(root, "assets", "animations"),
        os.path.join(root, "build", "animations"),
    ]
    found: list[str] = []
    seen: set[str] = set()
    for d in search_dirs:
        abs_d = d if os.path.isabs(d) else os.path.join(root, d)
        if not os.path.isdir(abs_d):
            continue
        for p in sorted(glob.glob(os.path.join(abs_d, "**", "*.clip.json"), recursive=True)):
            ap = os.path.abspath(p)
            if ap not in seen:
                seen.add(ap)
                found.append(ap)
    return found


def index_clips(
    dirs: list[str] | None = None,
    *,
    out_path: str | None = None,
    root: str = ROOT,
    max_clips: int | None = None,
) -> dict[str, Any]:
    """Index all real R6 clips in ``assets/animations/`` and ``build/animations/`` into a searchable pose bank."""
    rig = C.load_rig("r6", root=root)
    paths = _discover_clip_paths(dirs, root)
    if max_clips is not None:
        paths = paths[: int(max_clips)]

    entries: list[dict[str, Any]] = []
    indexed_clips = 0
    skipped = 0

    for path in paths:
        try:
            clip_data = C.load_clip(path)
        except Exception:
            skipped += 1
            continue
        if not isinstance(clip_data, dict):
            skipped += 1
            continue
        if str(clip_data.get("rig", "R6")).upper() != "R6":
            skipped += 1
            continue
        joints = clip_data.get("joints") or {}
        if not all(j in joints and joints[j].get("frames") for j in _R6_REQUIRED_JOINTS):
            skipped += 1
            continue
        times = clip_data.get("times") or []
        if len(times) < 4:
            skipped += 1
            continue

        try:
            W, ph = phases(clip_data, rig)
        except Exception:
            skipped += 1
            continue
        if not W or not ph:
            skipped += 1
            continue

        indexed_clips += 1
        fps = MC.clip_fps(clip_data)
        clip_name = str(clip_data.get("name") or os.path.basename(path).replace(".clip.json", ""))
        rel_path = os.path.relpath(path, root).replace("\\", "/")

        # Collect phase frames + midpoints for rich coverage without duplicates
        frame_roles: dict[int, str] = {}
        for role, f_idx in ph.items():
            fi = max(0, min(len(W) - 1, int(f_idx)))
            if fi not in frame_roles:
                frame_roles[fi] = role
        for fi, role in sorted(frame_roles.items()):
            desc = describe(clip_data, W, fi, rig)
            vec, tags, geom = _geometric_features_and_tags(clip_data, W, fi, role, desc)
            t_val = float(times[fi]) if fi < len(times) else round(fi / max(fps, 1e-6), 4)
            entries.append({
                "clip_name": clip_name,
                "clip_path": rel_path,
                "frame_idx": int(fi),
                "t": round(t_val, 4),
                "fps": round(fps, 3),
                "phase": role,
                "tags": tags,
                "feature_vec": vec,
                "geom": geom,
                "pose_dict": desc["joints"],
                "descriptors": {
                    "turn": desc["turn"],
                    "lean": desc["lean"],
                    "roll": desc["roll"],
                    "hip": desc["hip"],
                    "width": desc.get("width", 0.0),
                    "hands_local": desc.get("hands_local", {}),
                    "hands_gap": desc.get("hands_gap", 0.0),
                },
            })

    bank_obj = {
        "schema": 1,
        "clips_indexed": indexed_clips,
        "clips_skipped": skipped,
        "pose_count": len(entries),
        "poses": entries,
    }
    if out_path:
        abs_out = out_path if os.path.isabs(out_path) else os.path.join(root, out_path)
        os.makedirs(os.path.dirname(abs_out), exist_ok=True)
        with open(abs_out, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(bank_obj, fh)
    return bank_obj


def _score_pose_entry(entry: dict[str, Any], q_tokens: set[str], q_lower: str) -> float:
    """Compute [0, 1] similarity combining geometric pose cues and metadata/tag overlap."""
    tags = set(entry.get("tags") or [])
    name_tokens = set(_tokenize(entry.get("clip_name", "")))
    geom = entry.get("geom") or {}

    # 1. Semantic tag & metadata overlap
    all_toks = tags | name_tokens
    if q_tokens:
        direct_hits = sum(1.0 for tok in q_tokens if tok in all_toks)
        prefix_hits = sum(0.5 for tok in q_tokens if tok not in all_toks and any(t.startswith(tok) or tok.startswith(t) for t in all_toks))
        tag_score = min(1.0, (direct_hits + prefix_hits) / len(q_tokens))
    else:
        tag_score = 0.5

    # 2. Geometric preference score parsed from query cues
    geom_checks: list[float] = []
    has_blade = bool(geom.get("has_blade"))
    blade_loc = geom.get("blade_local") or [0.0, 0.0, 0.0]
    mean_hy = float(geom.get("mean_hand_y", 0.0))
    max_hy = float(geom.get("max_hand_y", 0.0))
    side_x = float(geom.get("hand_side_x", 0.0))
    width = float(geom.get("width", 1.0))
    hip = float(geom.get("hip", 0.0))
    foot_lift = float(geom.get("max_foot_lift", 0.0))
    phase = str(entry.get("phase", ""))

    if any(w in q_tokens for w in ("blade", "sword", "katana", "greatsword", "slash", "cut", "kesa")):
        geom_checks.append(1.0 if has_blade else 0.1)
    if any(w in q_tokens for w in ("unarmed", "boxing", "punch", "jab", "hook", "kick")):
        geom_checks.append(1.0 if not has_blade else 0.25)

    if "low" in q_tokens or "crouch" in q_tokens or "gedan" in q_tokens:
        # Lower hands/blade & hip drop score higher
        h_ref = float(blade_loc[1]) if has_blade else mean_hy
        geom_checks.append(float(math.exp(-max(0.0, h_ref - 0.15) ** 2 / 1.8)))
    if "high" in q_tokens or "overhead" in q_tokens or "jodan" in q_tokens:
        h_ref = float(blade_loc[1]) if has_blade else max_hy
        geom_checks.append(float(1.0 / (1.0 + math.exp(-(h_ref - 0.7) * 2.0))))

    if "right" in q_tokens:
        x_ref = float(blade_loc[0]) if has_blade else side_x
        geom_checks.append(float(1.0 / (1.0 + math.exp(-x_ref * 2.0))))
    if "left" in q_tokens:
        x_ref = float(blade_loc[0]) if has_blade else side_x
        geom_checks.append(float(1.0 / (1.0 + math.exp(x_ref * 2.0))))

    if "guard" in q_tokens or "ready" in q_tokens or "idle" in q_tokens:
        geom_checks.append(1.0 if phase == "guard" else (0.55 if phase == "end" else 0.2))
    if "windup" in q_tokens or "wind" in q_tokens or "coil" in q_tokens or "anticipation" in q_tokens:
        geom_checks.append(1.0 if phase == "wind" else 0.25)
    if "strike" in q_tokens or "hit" in q_tokens or "impact" in q_tokens:
        geom_checks.append(1.0 if phase == "strike" else 0.25)
    if "follow" in q_tokens or "recovery" in q_tokens:
        geom_checks.append(1.0 if phase == "follow" else 0.25)

    if "wide" in q_tokens or "lunge" in q_tokens:
        geom_checks.append(min(1.0, width / 2.2))
    if "kick" in q_tokens or "airborne" in q_tokens or "flip" in q_tokens:
        geom_checks.append(min(1.0, foot_lift / 1.2))
    if "crouch" in q_tokens:
        geom_checks.append(min(1.0, max(0.0, -hip) / 0.5 + 0.2))

    if "low guard" in q_lower and phase == "guard" and mean_hy <= 0.4:
        geom_checks.append(1.0)

    geom_score = float(np.mean(geom_checks)) if geom_checks else 0.5
    combined = 0.55 * geom_score + 0.45 * tag_score
    return round(float(max(0.0, min(1.0, combined))), 4)


def query(
    text_query: str,
    *,
    top_k: int = 5,
    bank: dict[str, Any] | list[dict[str, Any]] | str | None = None,
    dirs: list[str] | None = None,
    root: str = ROOT,
) -> list[dict[str, Any]]:
    """Search indexed R6 poses by natural-language pose/tag/geometry query -> top-K matches."""
    if isinstance(bank, str):
        with open(bank, encoding="utf-8") as fh:
            loaded = json.load(fh)
        entries = loaded.get("poses", []) if isinstance(loaded, dict) else loaded
    elif isinstance(bank, dict):
        entries = bank.get("poses", [])
    elif isinstance(bank, list):
        entries = bank
    else:
        entries = index_clips(dirs=dirs, root=root)["poses"]

    q_lower = str(text_query or "").strip().lower()
    q_tokens = set(_tokenize(q_lower))
    scored: list[tuple[float, dict[str, Any]]] = []
    for e in entries:
        sim = _score_pose_entry(e, q_tokens, q_lower)
        scored.append((sim, e))
    scored.sort(key=lambda item: (-item[0], item[1].get("clip_name", ""), item[1].get("frame_idx", 0)))

    results: list[dict[str, Any]] = []
    for sim, e in scored[: max(1, int(top_k))]:
        results.append({
            "clip_name": e["clip_name"],
            "clip_path": e.get("clip_path", ""),
            "frame_idx": int(e["frame_idx"]),
            "t": float(e["t"]),
            "similarity": float(sim),
            "phase": e.get("phase", ""),
            "tags": e.get("tags", []),
            "pose_dict": e["pose_dict"],
            "descriptors": e.get("descriptors", {}),
        })
    return results


def query_by_pose(
    pose_dict: dict[str, list[float]],
    *,
    top_k: int = 5,
    bank: dict[str, Any] | list[dict[str, Any]] | None = None,
    dirs: list[str] | None = None,
    root: str = ROOT,
) -> list[dict[str, Any]]:
    """Find top-K geometrically closest poses in the bank given a raw R6 ``pose_dict``."""
    if isinstance(bank, dict):
        entries = bank.get("poses", [])
    elif isinstance(bank, list):
        entries = bank
    else:
        entries = index_clips(dirs=dirs, root=root)["poses"]

    scored: list[tuple[float, dict[str, Any]]] = []
    for e in entries:
        cand = e.get("pose_dict") or {}
        ang_diffs: list[float] = []
        pos_diffs: list[float] = []
        for j, qf in pose_dict.items():
            if j in cand and len(qf) >= 7 and len(cand[j]) >= 7:
                ang_diffs.append(C.quat_angle(qf[:4], cand[j][:4]))
                pos_diffs.append(float(np.linalg.norm(np.asarray(qf[4:7]) - np.asarray(cand[j][4:7]))))
        if not ang_diffs:
            continue
        mean_deg = float(np.mean(ang_diffs))
        mean_pos = float(np.mean(pos_diffs))
        sim = math.exp(-(mean_deg / 45.0) - (mean_pos / 1.5))
        scored.append((round(sim, 4), e))
    scored.sort(key=lambda item: -item[0])
    return [
        {
            "clip_name": e["clip_name"],
            "clip_path": e.get("clip_path", ""),
            "frame_idx": int(e["frame_idx"]),
            "t": float(e["t"]),
            "similarity": float(sim),
            "phase": e.get("phase", ""),
            "pose_dict": e["pose_dict"],
        }
        for sim, e in scored[: max(1, int(top_k))]
    ]


# ---------------------------------------------------------------------------
# Section 4: Pure-Rhythm Timing Skeleton Extractor
# ---------------------------------------------------------------------------

def extract_timing_skeleton(
    clip_or_path: str | dict[str, Any],
    *,
    root: str = ROOT,
) -> dict[str, Any]:
    """Lift ONLY rhythm (wind-up, strike, hold/hitstop, recovery ratios + event offsets) from a clip.

    Strictly strips all joint rotations, positions, and look geometry so mechanics/rhythm can
    be reused across new moves without copying look.
    """
    clip_data = C.load_clip(clip_or_path) if isinstance(clip_or_path, str) else clip_or_path
    rig = C.load_rig(clip_data.get("rig", "R6"), root=root)
    times = np.asarray(clip_data.get("times") or [], dtype=float)
    n = len(times)
    if n < 3:
        raise ValueError("Clip must contain at least 3 frames to extract a timing skeleton")

    fps = MC.clip_fps(clip_data)
    duration_s = float(times[-1] - times[0]) if times[-1] > times[0] else float((n - 1) / max(fps, 1e-6))
    duration_s = max(duration_s, 1e-6)

    # Compute striker velocity track (blade tip if armed, else fastest R6 limb tip)
    sw = clip_data.get("sword") if isinstance(clip_data.get("sword"), dict) else None
    if sw and isinstance(sw.get("tip"), list) and len(sw["tip"]) == n:
        pts = np.asarray(sw["tip"], dtype=float)
        striker = "BladeTip"
        spd = np.r_[0.0, np.linalg.norm(np.diff(pts, axis=0), axis=1)] * fps
    else:
        W = C.world_frames(clip_data, rig)
        limbs = [p for p in ("Right Arm", "Left Arm", "Right Leg", "Left Leg") if p in W[0]]
        best_spd = np.zeros(n, dtype=float)
        striker = limbs[0] if limbs else "Torso"
        for limb in limbs:
            pts = np.array([end_of(w, limb) for w in W], dtype=float)
            s = np.r_[0.0, np.linalg.norm(np.diff(pts, axis=0), axis=1)] * fps
            if float(s.max()) > float(best_spd.max()):
                best_spd = s
                striker = limb
        spd = best_spd

    peak_speed = float(spd.max())
    mean_speed = float(np.mean(spd))
    peak_idx = int(np.argmax(spd))

    # Anchor strike window around peak (or Hit event if present and near peak)
    hit_times = [
        float(ev["t"])
        for ev in (clip_data.get("events") or [])
        if isinstance(ev, dict) and str(ev.get("name", "")).lower() in C.HIT_NAMES and isinstance(ev.get("t"), (int, float))
    ]
    if hit_times:
        first_hit_idx = int(np.argmin(np.abs(times - hit_times[0])))
        if abs(first_hit_idx - peak_idx) <= max(3, int(round(0.25 * fps))):
            strike_center = peak_idx
        else:
            strike_center = first_hit_idx
    else:
        strike_center = peak_idx

    thresh = max(0.35 * peak_speed, 1e-4)
    strike_start = strike_center
    while strike_start > 1 and spd[strike_start - 1] >= thresh:
        strike_start -= 1
    strike_end = strike_center
    while strike_end < n - 1 and spd[strike_end + 1] >= thresh:
        strike_end += 1
    strike_start = max(1, min(strike_start, n - 2))
    strike_end = max(strike_start + 1, min(strike_end, n - 1))

    # Detect hitstop / hold dwell right after strike_end (speed drops below 20% of peak)
    hold_thresh = 0.22 * peak_speed
    hold_end = strike_end
    max_hold_idx = min(n - 1, strike_end + max(1, int(round(0.22 * fps))))
    while hold_end < max_hold_idx and spd[hold_end + 1] <= hold_thresh:
        hold_end += 1

    t0 = float(times[0])
    t_ws = float(times[strike_start] - t0)
    t_se = float(times[strike_end] - t0)
    t_he = float(times[hold_end] - t0)

    r_wind = round(t_ws / duration_s, 4)
    r_strike = round((t_se - t_ws) / duration_s, 4)
    r_hold = round((t_he - t_se) / duration_s, 4)
    r_rec = round(max(0.0, 1.0 - r_wind - r_strike - r_hold), 4)

    # Event offsets normalized to duration & relative to strike peak
    peak_t = float(times[peak_idx] - t0)
    event_offsets: list[dict[str, Any]] = []
    for ev in clip_data.get("events") or []:
        if not isinstance(ev, dict) or not isinstance(ev.get("t"), (int, float)):
            continue
        et = float(ev["t"]) - t0
        event_offsets.append({
            "name": str(ev.get("name", "Event")),
            "ratio": round(max(0.0, min(1.0, et / duration_s)), 4),
            "offset_s": round(et, 4),
            "offset_from_peak_s": round(et - peak_t, 4),
            **({"by": ev["by"]} if "by" in ev else {}),
        })

    contrast = round(peak_speed / max(mean_speed, 1e-4), 3)
    return {
        "schema": 1,
        "kind": "timing_skeleton",
        "source_clip": str(clip_data.get("name") or ""),
        "fps": round(fps, 3),
        "duration_s": round(duration_s, 4),
        "striker_channel": striker,
        "phase_ratios": {
            "windup": r_wind,
            "strike": r_strike,
            "hold_hitstop": r_hold,
            "recovery": r_rec,
        },
        "phase_windows_ratio": {
            "windup": [0.0, r_wind],
            "strike": [r_wind, round(r_wind + r_strike, 4)],
            "hold_hitstop": [round(r_wind + r_strike, 4), round(r_wind + r_strike + r_hold, 4)],
            "recovery": [round(r_wind + r_strike + r_hold, 4), 1.0],
        },
        "phase_durations_s": {
            "windup": round(t_ws, 4),
            "strike": round(t_se - t_ws, 4),
            "hold_hitstop": round(t_he - t_se, 4),
            "recovery": round(max(0.0, duration_s - t_he), 4),
        },
        "peak_ratio": round(peak_t / duration_s, 4),
        "cadence": {
            "speed_contrast": contrast,
            "anticipation_ease": "cubic_in" if contrast >= 2.5 else "bezier",
            "strike_ease": "cubic_out",
            "recovery_ease": "bezier",
        },
        "events": event_offsets,
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0

    def _opt(flag: str, default: str | None = None) -> str | None:
        if flag in args:
            i = args.index(flag)
            if i + 1 < len(args):
                return args[i + 1]
        return default

    cmd = args[0]
    try:
        if cmd == "build":
            n, bank = build()
            print(json.dumps({
                "schema": 1,
                "status": "pass",
                "pass": True,
                "clips": n,
                "poses": len(bank),
                "out": BANK,
                "summary": f"pose bank: {len(bank)} poses from {n} loved clips -> {BANK}",
                "next_action": "python kit/anim/pose_bank.py stats",
            }))
            return 0

        if cmd == "index":
            out_p = _opt("--out") or SEARCH_BANK
            dirs_opt = _opt("--dirs")
            dirs = [d.strip() for d in dirs_opt.split(",") if d.strip()] if dirs_opt else None
            max_c = int(_opt("--max-clips")) if _opt("--max-clips") else None
            res = index_clips(dirs=dirs, out_path=out_p, root=ROOT, max_clips=max_c)
            print(json.dumps({
                "schema": 1,
                "status": "pass" if res["pose_count"] > 0 else "fail",
                "pass": res["pose_count"] > 0,
                "clips_indexed": res["clips_indexed"],
                "clips_skipped": res["clips_skipped"],
                "pose_count": res["pose_count"],
                "out": out_p,
                "summary": f"pose_bank index: {res['pose_count']} poses across {res['clips_indexed']} clips -> {out_p}",
            }))
            return 0 if res["pose_count"] > 0 else 1

        if cmd == "query":
            if len(args) < 2:
                raise ValueError("query requires a text query string")
            q_str = args[1]
            top_k = int(_opt("--top-k", "5") or "5")
            bank_p = _opt("--bank")
            dirs_opt = _opt("--dirs")
            dirs = [d.strip() for d in dirs_opt.split(",") if d.strip()] if dirs_opt else None
            bank_arg: Any = bank_p if bank_p and os.path.isfile(bank_p) else None
            matches = query(q_str, top_k=top_k, bank=bank_arg, dirs=dirs, root=ROOT)
            compact = [
                {
                    "clip_name": m["clip_name"],
                    "frame_idx": m["frame_idx"],
                    "t": m["t"],
                    "similarity": m["similarity"],
                    "phase": m["phase"],
                    "tags": m["tags"][:8],
                }
                for m in matches
            ]
            print(json.dumps({
                "schema": 1,
                "status": "pass" if matches else "fail",
                "pass": bool(matches),
                "query": q_str,
                "count": len(matches),
                "matches": compact,
                "summary": (
                    f"pose_bank query '{q_str}': top={matches[0]['clip_name']}@{matches[0]['frame_idx']} ({matches[0]['similarity']:.2f})"
                    if matches
                    else f"pose_bank query '{q_str}': no matches"
                ),
            }))
            return 0 if matches else 1

        if cmd == "skeleton":
            if len(args) < 2:
                raise ValueError("skeleton requires <clip.json>")
            clip_p = args[1]
            out_p = _opt("--out")
            skel = extract_timing_skeleton(clip_p, root=ROOT)
            if out_p:
                abs_out = out_p if os.path.isabs(out_p) else os.path.join(ROOT, out_p)
                os.makedirs(os.path.dirname(abs_out), exist_ok=True)
                with open(abs_out, "w", encoding="utf-8", newline="\n") as fh:
                    json.dump(skel, fh, indent=2)
            print(json.dumps({
                "schema": 1,
                "status": "pass",
                "pass": True,
                "out": out_p,
                "skeleton": skel,
                "summary": (
                    f"timing_skeleton {skel['source_clip']}: "
                    f"wind={skel['phase_ratios']['windup']:.2f} strike={skel['phase_ratios']['strike']:.2f} "
                    f"hold={skel['phase_ratios']['hold_hitstop']:.2f} rec={skel['phase_ratios']['recovery']:.2f}"
                ),
            }))
            return 0

        if cmd == "stats":
            bank_entries = load()
            by_phase = dict(Counter(e["phase"] for e in bank_entries))
            by_kind = dict(Counter(e["kind"] for e in bank_entries))
            print(json.dumps({
                "schema": 1,
                "status": "pass",
                "pass": True,
                "poses": len(bank_entries),
                "by_phase": by_phase,
                "by_kind": by_kind,
                "summary": f"pose_bank stats: {len(bank_entries)} poses across {len(by_kind)} kinds",
            }))
            return 0

        raise ValueError(f"Unknown pose_bank subcommand: {cmd}")
    except Exception as exc:
        print(json.dumps({"schema": 1, "status": "fail", "pass": False, "error": str(exc), "summary": f"pose_bank {cmd} failed: {exc}"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
