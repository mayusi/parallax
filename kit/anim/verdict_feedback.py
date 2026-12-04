"""verdict_feedback.py — Turn the owner's real verdict words into named faults and concrete builder edits.

Closes the #1 gap between human critique and the next build:
  `kit verdict anim X 3 "legs look like stilts, falls over at the end"`
  -> parsed_faults: ["stilts", "off_balance", "bad_ending"]
  -> edits: {"crouch_delta": -0.14, "stance_width_delta": 0.24, "enforce_aframe_balance": True, "clean_ending": True}
  -> automatically applied across ALL 5 builders (`direct`/`action_director`, `proc_blade`/`gesture_synth`,
     `proc_strike`, `proc_kick`, `proc_react`) via `apply_edits_for_route(route, payload, edits)`.

CLI:
    python kit/anim/verdict_feedback.py parse "legs look like stilts, arms only"
    python kit/anim/verdict_feedback.py for-piece <PieceName>
"""
from __future__ import annotations

import copy
import json
import os
import re
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import motion_core as MC  # noqa: E402

REJECTED_REL = os.path.join("assets", "animations", "calibration", "rejected_routes.json")
VERDICTS_REL = os.path.join("assets", "animations", "verdicts.json")

# Pattern table grounded in real owner critique vocabulary -> (fault_id, numeric builder edits)
FAULT_LEXICON: tuple[tuple[str, str, dict[str, Any]], ...] = (
    (
        "stilts",
        r"\b(stilts?|straight\s+legs?|stiff\s+legs?|leg\s+work\s+(?:is\s+)?(?:horrible|bad|awful)|legs?\s+(?:look|are)\s+(?:bad|stiff|weird))\b",
        {"crouch_delta": -0.14, "stance_width_delta": 0.24, "enforce_aframe_balance": True},
    ),
    (
        "off_balance",
        r"\b(fall(?:s|ing)?\s+(?:down|over|back)|off[- ]balance|tip(?:s|ping)?\s+over|would\s+fall|leaning\s+too\s+far)\b",
        {"enforce_aframe_balance": True, "stance_width_delta": 0.28, "clamp_torso_pitch_deg": 18.0},
    ),
    (
        "arm_only",
        r"\b(arms?\s+only|only\s+arms?|no\s+torso|robot(?:ic)?\s+arm|stiff\s+body|upper\s+body\s+frozen)\b",
        {"torso_turn_scale": 1.32, "torso_lean_delta": 6.0, "crouch_delta": -0.08},
    ),
    (
        "floaty",
        r"\b(floaty|weightless|no\s+weight|too\s+slow|sluggish|drifting|zero\s+impact)\b",
        {"speed_scale": 1.18, "snap_strike_ease": "cubic_out", "hitstop_frames": 2},
    ),
    (
        "too_fast",
        r"\b(too\s+fast|teleport(?:s|ing)?|snaps?\s+too\s+hard|blinky|unreadable\s+speed)\b",
        {"speed_scale": 0.84, "smooth_ease": "cubic_inout"},
    ),
    (
        "bad_ending",
        r"\b(stupid\s+end|bad\s+end(?:ing)?|awkward\s+end|abrupt\s+end|doesn.?t\s+recover|broken\s+end)\b",
        {"clean_ending": True, "settle_hold_s": 0.16},
    ),
    (
        "foot_skate",
        r"\b(feet\s+slid(?:e|ing)|foot\s+slid(?:e|ing)|skat(?:e|ing)|ice\s+skating|slipping)\b",
        {"lock_planted_feet": True},
    ),
    (
        "pokey_arc",
        r"\b(pok(?:e|ey|ing)|straight\s+out|blade\s+flops?|narrow\s+slash|weak\s+slash|weird\s+slash|poses?\s+don.?t\s+make\s+sense)\b",
        {"blade_arc_scale": 1.25, "torso_turn_scale": 1.22, "enforce_aframe_balance": True},
    ),
    (
        "jitter",
        r"\b(jitter(?:y)?|shak(?:y|ing)|vibrat(?:e|ing)|pop(?:s|ping)?|twitch(?:y|ing)?)\b",
        {"smooth_ease": "cubic_inout", "polish_smooth_passes": 2},
    ),
)


def parse_verdict_words(words: str) -> dict[str, Any]:
    """Parse free-text owner critique into named faults and merged numeric builder edits."""
    low = str(words or "").strip().lower()
    faults: list[str] = []
    edits: dict[str, Any] = {}
    if not low:
        return {"words": "", "faults": faults, "edits": edits}

    for fid, pattern, patch in FAULT_LEXICON:
        if re.search(pattern, low):
            if fid not in faults:
                faults.append(fid)
            for k, v in patch.items():
                if isinstance(v, bool):
                    edits[k] = edits.get(k, False) or v
                elif isinstance(v, (int, float)):
                    if k.endswith("_scale"):
                        edits[k] = round(float(edits.get(k, 1.0)) * float(v), 3)
                    elif k == "clamp_torso_pitch_deg":
                        edits[k] = min(float(edits.get(k, v)), float(v))
                    elif k.endswith("_delta"):
                        # Keep strongest magnitude without double-stacking wildly
                        cur = float(edits.get(k, 0.0))
                        edits[k] = round(v if abs(v) > abs(cur) else cur, 3)
                    else:
                        edits[k] = max(edits.get(k, v), v)
                else:
                    edits[k] = v
    return {"words": str(words or "").strip(), "faults": faults, "edits": edits}


def edits_for_piece(name: str, *, root: str = ROOT) -> dict[str, Any]:
    """Read past low-score critiques for `name` (or its family) and return merged actionable edits."""
    target_low = str(name or "").strip().lower()
    fam = re.sub(r"[\d_]+$", "", target_low)
    matched_words: list[str] = []

    rej_p = os.path.join(root, REJECTED_REL)
    if os.path.isfile(rej_p):
        try:
            rows = json.load(open(rej_p, encoding="utf-8")).get("rejected") or []
            for r in rows:
                p_low = str(r.get("piece") or "").strip().lower()
                if p_low == target_low or (fam and len(fam) >= 4 and p_low.startswith(fam)):
                    w = str(r.get("words") or "").strip()
                    if w:
                        matched_words.append(w)
        except (OSError, ValueError):
            pass

    ver_p = os.path.join(root, VERDICTS_REL)
    if os.path.isfile(ver_p):
        try:
            vdoc = json.load(open(ver_p, encoding="utf-8"))
            for row in vdoc.get("pieces") or vdoc.get("verdicts") or []:
                if not isinstance(row, dict):
                    continue
                p_low = str(row.get("piece") or row.get("name") or "").strip().lower()
                sc = row.get("score")
                if sc is not None and float(sc) <= 5.0 and (p_low == target_low or (fam and len(fam) >= 4 and p_low.startswith(fam))):
                    w = str(row.get("words") or row.get("notes") or "").strip()
                    if w:
                        matched_words.append(w)
        except (OSError, ValueError):
            pass

    combined = " ; ".join(matched_words)
    parsed = parse_verdict_words(combined)
    return {
        "piece": name,
        "matched_critiques": matched_words,
        "faults": parsed["faults"],
        "edits": parsed["edits"],
    }


def _apply_edits_to_key_list(
    keys: list[dict[str, Any]],
    edits: dict[str, Any],
    fps: float,
) -> list[str]:
    """Mutate a pose_spec key list in-place with parsed verdict edits and return applied labels."""
    applied: list[str] = []
    if not keys:
        return applied

    crouch_d = float(edits.get("crouch_delta") or 0.0)
    stance_d = float(edits.get("stance_width_delta") or 0.0)
    turn_s = float(edits.get("torso_turn_scale") or 1.0)
    lean_d = float(edits.get("torso_lean_delta") or 0.0)
    speed_s = float(edits.get("speed_scale") or 1.0)
    pitch_cap = edits.get("clamp_torso_pitch_deg")
    aframe = bool(edits.get("enforce_aframe_balance"))
    lock_feet = bool(edits.get("lock_planted_feet"))
    smooth_ease = edits.get("smooth_ease")
    clean_end = bool(edits.get("clean_ending"))

    for idx, k in enumerate(keys):
        body = k.get("body")
        if isinstance(body, dict):
            pos = body.get("pos")
            if isinstance(pos, list) and len(pos) >= 3 and crouch_d != 0.0 and 0 < idx < len(keys) - 1:
                pos[1] = round(max(-0.58, float(pos[1]) + crouch_d), 3)
            if turn_s != 1.0 and "turn" in body:
                body["turn"] = round(max(-65.0, min(65.0, float(body["turn"]) * turn_s)), 2)
            if lean_d != 0.0 and 0 < idx < len(keys) - 1:
                body["lean"] = round(float(body.get("lean", 0.0)) + lean_d, 2)
            if pitch_cap is not None and "lean" in body:
                cap = float(pitch_cap)
                body["lean"] = round(max(-cap * 0.45, min(cap, float(body["lean"]))), 2)

        if stance_d != 0.0 or aframe:
            bz = float((body or {}).get("pos", [0.0, 0.0, 0.0])[2]) if isinstance(body, dict) else 0.0
            rf = k.get("right_foot")
            lf = k.get("left_foot")
            if isinstance(lf, dict) and isinstance(lf.get("at"), list) and len(lf["at"]) >= 2:
                lf["at"][0] = round(min(-0.52, float(lf["at"][0]) - 0.35 * stance_d), 3)
                if aframe and float(lf.get("lift", 0.0)) <= 0.02:
                    lf["at"][1] = round(max(float(lf["at"][1]), bz + 0.44), 3)
            if isinstance(rf, dict) and isinstance(rf.get("at"), list) and len(rf["at"]) >= 2:
                rf["at"][0] = round(max(0.54, float(rf["at"][0]) + 0.35 * stance_d), 3)
                if aframe and float(rf.get("lift", 0.0)) <= 0.02:
                    rf["at"][1] = round(min(float(rf["at"][1]), bz - 0.44), 3)

        if smooth_ease and isinstance(smooth_ease, str):
            k["ease"] = smooth_ease

    if lock_feet and len(keys) >= 2 and "left_foot" in keys[0] and "right_foot" in keys[0]:
        l0 = list(keys[0]["left_foot"]["at"])
        r0 = list(keys[0]["right_foot"]["at"])
        for k in keys[1:]:
            if isinstance(k.get("left_foot"), dict) and float(k["left_foot"].get("lift", 0.0)) <= 0.01:
                k["left_foot"]["at"] = list(l0)
            if isinstance(k.get("right_foot"), dict) and float(k["right_foot"].get("lift", 0.0)) <= 0.01:
                k["right_foot"]["at"] = list(r0)
        applied.append("lock_planted_feet")

    if speed_s != 1.0 and speed_s > 0.2:
        for k in keys:
            if "f" in k:
                k["f"] = round(float(k["f"]) / speed_s, 3)
            elif "t" in k:
                k["t"] = round(float(k["t"]) / speed_s, 4)
        applied.append(f"speed_scale={speed_s}")

    if clean_end and len(keys) >= 2:
        k_end = copy.deepcopy(keys[0])
        last_k = keys[-1]
        settle_s = float(edits.get("settle_hold_s", 0.16))
        if "f" in last_k:
            k_end["f"] = round(float(last_k["f"]) + max(6.0, settle_s * fps), 2)
        elif "t" in last_k:
            k_end["t"] = round(float(last_k["t"]) + settle_s, 4)
        k_end["ease"] = "cubic_inout"
        keys.append(k_end)
        applied.append("clean_ending")

    if crouch_d != 0.0:
        applied.append(f"crouch_delta={crouch_d}")
    if stance_d != 0.0:
        applied.append(f"stance_width_delta={stance_d}")
    if aframe:
        applied.append("enforce_aframe_balance")
    if turn_s != 1.0:
        applied.append(f"torso_turn_scale={turn_s}")
    if lean_d != 0.0:
        applied.append(f"torso_lean_delta={lean_d}")
    if pitch_cap is not None:
        applied.append(f"clamp_torso_pitch_deg={pitch_cap}")
    if smooth_ease:
        applied.append(f"smooth_ease={smooth_ease}")
    return applied


def apply_edits_to_pose_spec(pose_spec: dict[str, Any], edits: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Apply parsed owner-verdict edits directly onto an R6/R15 controller pose_spec."""
    if not edits or not isinstance(pose_spec, dict):
        return pose_spec, []
    spec = copy.deepcopy(pose_spec)
    fps = MC.clip_fps(spec)
    applied: list[str] = []

    stages = spec.get("stages")
    if isinstance(stages, list) and len(stages) >= 2:
        for st in stages:
            if isinstance(st, dict) and isinstance(st.get("keys"), list):
                for lbl in _apply_edits_to_key_list(st["keys"], edits, MC.clip_fps(st, default=fps)):
                    if lbl not in applied:
                        applied.append(lbl)

    keys = spec.get("keys")
    if isinstance(keys, list) and keys:
        for lbl in _apply_edits_to_key_list(keys, edits, fps):
            if lbl not in applied:
                applied.append(lbl)
    return spec, applied


def apply_edits_to_gesture(gesture: dict[str, Any], edits: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Apply parsed owner-verdict edits directly onto a `proc_blade` / `gesture_synth` gesture dict."""
    if not edits or not isinstance(gesture, dict):
        return gesture, []
    g = copy.deepcopy(gesture)
    beats = g.get("beats")
    if not isinstance(beats, list) or not beats:
        return g, []

    applied: list[str] = []
    crouch_d = float(edits.get("crouch_delta") or 0.0)
    turn_s = float(edits.get("torso_turn_scale") or 1.0)
    lean_d = float(edits.get("torso_lean_delta") or 0.0)
    speed_s = float(edits.get("speed_scale") or 1.0)
    pitch_cap = edits.get("clamp_torso_pitch_deg")
    stance_d = float(edits.get("stance_width_delta") or 0.0)
    aframe = bool(edits.get("enforce_aframe_balance"))
    lock_feet = bool(edits.get("lock_planted_feet"))
    arc_s = float(edits.get("blade_arc_scale") or 1.0)
    clean_end = bool(edits.get("clean_ending"))

    for idx, b in enumerate(beats):
        torso = b.get("torso")
        if isinstance(torso, dict):
            if crouch_d != 0.0 and "crouch" in torso:
                # proc_blade crouch is positive depth (e.g. 0.32); negative crouch_delta means deeper crouch
                torso["crouch"] = round(min(0.48, max(0.18, float(torso["crouch"]) + abs(crouch_d))), 3)
            if turn_s != 1.0 and "yaw" in torso:
                torso["yaw"] = round(max(-65.0, min(65.0, float(torso["yaw"]) * turn_s)), 2)
            if lean_d != 0.0 and "pitch" in torso and 0 < idx < len(beats) - 1:
                torso["pitch"] = round(max(-20.0, min(32.0, float(torso["pitch"]) + lean_d)), 2)
            if pitch_cap is not None and "pitch" in torso:
                cap = float(pitch_cap)
                torso["pitch"] = round(max(-cap * 0.45, min(cap, float(torso["pitch"]))), 2)
        if arc_s != 1.0 and isinstance(b.get("sword"), dict) and isinstance(b["sword"].get("blade"), list) and len(b["sword"]["blade"]) >= 3:
            bv = list(b["sword"]["blade"])
            bv[0] = float(bv[0]) * arc_s
            bv[1] = float(bv[1]) * (0.5 + 0.5 * arc_s)
            b["sword"]["blade"] = [round(float(v), 4) for v in MC.unit_vec(bv, fallback=b["sword"]["blade"])]
        if speed_s != 1.0 and speed_s > 0.2 and "t" in b and float(b["t"]) > 0.0:
            b["t"] = round(float(b["t"]) / speed_s, 4)

    if speed_s != 1.0 and speed_s > 0.2:
        if "end" in g:
            g["end"] = round(float(g["end"]) / speed_s, 4)
        if isinstance(g.get("feet"), dict):
            for steps in g["feet"].values():
                if isinstance(steps, list):
                    for st in steps:
                        if isinstance(st, dict) and "t" in st and float(st["t"]) > 0.0:
                            st["t"] = round(float(st["t"]) / speed_s, 4)

    if (stance_d != 0.0 or aframe) and isinstance(g.get("feet"), dict):
        for leg, steps in g["feet"].items():
            if not isinstance(steps, list):
                continue
            sx = -1.0 if leg == "Left Leg" else 1.0
            for st in steps:
                if isinstance(st, dict) and isinstance(st.get("at"), list) and len(st["at"]) >= 2:
                    if stance_d != 0.0:
                        st["at"][0] = round(float(st["at"][0]) + sx * 0.35 * stance_d, 3)
                    if aframe and abs(float(st["at"][0])) < 0.60:
                        st["at"][0] = round(sx * 0.64, 3)

    if lock_feet and isinstance(g.get("feet"), dict):
        g["footwork"] = "planted"
        for steps in g["feet"].values():
            if isinstance(steps, list) and len(steps) >= 2 and isinstance(steps[0].get("at"), list):
                anchor = list(steps[0]["at"])
                for st in steps[1:]:
                    if isinstance(st, dict) and float(st.get("lift", 0.0)) <= 0.01:
                        st["at"] = list(anchor)
        applied.append("gesture_lock_planted_feet")

    if clean_end and len(beats) >= 2:
        settle_s = float(edits.get("settle_hold_s", 0.16))
        last_t = float(g.get("end", beats[-1].get("t", 0.0)))
        new_end = round(last_t + settle_s, 4)
        end_beat = copy.deepcopy(beats[0])
        end_beat["name"] = "verdict_settle_end"
        end_beat["t"] = new_end
        end_beat["seg"] = "settle"
        end_beat["phase"] = "rest"
        end_beat["stiff"] = 1.6
        beats.append(end_beat)
        g["end"] = new_end
        g["recovery"] = "back"
        applied.append("gesture_clean_ending")

    if crouch_d != 0.0:
        applied.append(f"gesture_crouch_delta={crouch_d}")
    if turn_s != 1.0:
        applied.append(f"gesture_yaw_scale={turn_s}")
    if lean_d != 0.0:
        applied.append(f"gesture_pitch_delta={lean_d}")
    if pitch_cap is not None:
        applied.append(f"gesture_pitch_cap={pitch_cap}")
    if speed_s != 1.0:
        applied.append(f"gesture_speed_scale={speed_s}")
    if stance_d != 0.0:
        applied.append(f"gesture_stance_delta={stance_d}")
    if aframe:
        applied.append("gesture_enforce_aframe_balance")
    if arc_s != 1.0:
        applied.append(f"gesture_blade_arc_scale={arc_s}")
    return g, applied


def apply_edits_to_strike_params(params: dict[str, Any], edits: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Apply parsed owner-verdict edits onto `proc_strike` move dict `m` OR Laban slider dict `s`.

    Supports:
      - Move dict `{"keys": [...], "events": [...], "feet": [...], "lag": ...}`
      - Slider dict `{"time": 0.0, "weight": 0.0, "space": 0.0, "flow": 0.0, ...}`
      - Combined dict `{"move": m, "sliders": s}`
    """
    if not edits or not isinstance(params, dict):
        return params, []
    out = copy.deepcopy(params)
    applied: list[str] = []

    if isinstance(out.get("move"), dict):
        out["move"], sub = apply_edits_to_strike_params(out["move"], edits)
        applied.extend(sub)
    if isinstance(out.get("sliders"), dict):
        out["sliders"], sub = apply_edits_to_strike_params(out["sliders"], edits)
        applied.extend(sub)
    if "move" in out or "sliders" in out:
        return out, applied

    crouch_d = float(edits.get("crouch_delta") or 0.0)
    turn_s = float(edits.get("torso_turn_scale") or 1.0)
    lean_d = float(edits.get("torso_lean_delta") or 0.0)
    speed_s = float(edits.get("speed_scale") or 1.0)
    pitch_cap = edits.get("clamp_torso_pitch_deg")
    aframe = bool(edits.get("enforce_aframe_balance"))
    lock_feet = bool(edits.get("lock_planted_feet"))
    arc_s = float(edits.get("blade_arc_scale") or 1.0)
    smooth_passes = int(edits.get("polish_smooth_passes") or 0)
    smooth_ease = edits.get("smooth_ease")
    clean_end = bool(edits.get("clean_ending"))

    if isinstance(out.get("keys"), list) and out["keys"]:
        keys = out["keys"]
        if speed_s != 1.0 and speed_s > 0.2:
            old = [float(k["t"]) for k in keys]
            new = [old[0]]
            for a, b in zip(old, old[1:]):
                new.append(new[-1] + (b - a) / speed_s)
            for k, nt in zip(keys, new):
                k["t"] = round(nt, 4)
            for e in out.get("events") or []:
                if isinstance(e, dict) and "t" in e:
                    e["t"] = round(MC.retime_piecewise(float(e["t"]), old, new), 4)
            for fk in out.get("feet") or []:
                if isinstance(fk, dict) and "t" in fk:
                    fk["t"] = round(MC.retime_piecewise(float(fk["t"]), old, new), 4)
            if out.get("block_keys"):
                out["block_keys"] = [round(MC.retime_piecewise(float(x), old, new), 4) for x in out["block_keys"]]
            if isinstance(out.get("beats"), dict):
                out["beats"] = {
                    nm: [round(MC.retime_piecewise(float(a), old, new), 4), round(MC.retime_piecewise(float(b), old, new), 4)]
                    for nm, (a, b) in out["beats"].items()
                }
            applied.append(f"strike_speed_scale={speed_s}")

        for idx, k in enumerate(keys):
            if crouch_d != 0.0 and 0 < idx < len(keys) - 1:
                cur_c = float(k.get("crouch", 0.22))
                k["crouch"] = round(min(0.55, max(0.0, cur_c + abs(crouch_d))), 3)
            if turn_s != 1.0 and "yaw" in k:
                k["yaw"] = round(max(-120.0, min(120.0, float(k["yaw"]) * turn_s)), 2)
            if lean_d != 0.0 and "pitch" in k and 0 < idx < len(keys) - 1:
                # strike.py pitch is negative when leaning forward
                k["pitch"] = round(float(k["pitch"]) - abs(lean_d), 2)
            if pitch_cap is not None and "pitch" in k:
                cap = float(pitch_cap)
                k["pitch"] = round(max(-cap, min(cap * 0.45, float(k["pitch"]))), 2)
            if (smooth_passes > 0 or smooth_ease) and k.get("overshoot"):
                k["overshoot"] = round(float(k["overshoot"]) * 0.65, 3)

        if lock_feet and isinstance(out.get("feet"), list) and len(out["feet"]) >= 2:
            f0 = copy.deepcopy(out["feet"][0])
            for fk in out["feet"][1:]:
                if isinstance(fk, dict) and not fk.get("lift"):
                    for side_k in ("left", "right", "at"):
                        if side_k in f0 and side_k in fk:
                            fk[side_k] = copy.deepcopy(f0[side_k])
            applied.append("strike_lock_planted_feet")

        if smooth_passes > 0 or smooth_ease:
            if "lag" in out:
                out["lag"] = round(max(0.0, float(out["lag"]) * 0.75), 4)
            applied.append("strike_smooth_damping")

        if clean_end and len(keys) >= 2:
            settle_s = float(edits.get("settle_hold_s", 0.16))
            k_end = copy.deepcopy(keys[0])
            k_end["t"] = round(float(keys[-1]["t"]) + settle_s, 4)
            keys.append(k_end)
            applied.append("strike_clean_ending")

        if crouch_d != 0.0:
            applied.append(f"strike_crouch_delta={crouch_d}")
        if turn_s != 1.0:
            applied.append(f"strike_yaw_scale={turn_s}")
        if lean_d != 0.0:
            applied.append(f"strike_lean_delta={lean_d}")
        if pitch_cap is not None:
            applied.append(f"strike_pitch_cap={pitch_cap}")
        if aframe:
            applied.append("strike_enforce_aframe_balance")
        return out, applied

    # Laban slider dict path (`{"time", "weight", "space", "flow", ...}`)
    def _clamp_slider(val: float) -> float:
        return round(max(-1.0, min(1.0, float(val))), 3)

    if speed_s != 1.0 and speed_s > 0.2:
        delta_t = (speed_s - 1.0) * 1.8
        out["time"] = _clamp_slider(float(out.get("time", 0.0)) + delta_t)
        applied.append(f"strike_slider_time={out['time']}")
    if crouch_d != 0.0 or lean_d != 0.0:
        bump_w = abs(crouch_d) * 2.2 + abs(lean_d) * 0.03
        out["weight"] = _clamp_slider(float(out.get("weight", 0.0)) + bump_w)
        applied.append(f"strike_slider_weight={out['weight']}")
    if turn_s != 1.0 or arc_s != 1.0:
        bump_s = max(turn_s - 1.0, arc_s - 1.0) * 1.4
        out["space"] = _clamp_slider(float(out.get("space", 0.0)) + bump_s)
        applied.append(f"strike_slider_space={out['space']}")
    if smooth_passes > 0 or smooth_ease:
        out["flow"] = _clamp_slider(float(out.get("flow", 0.0)) - 0.25)
        applied.append(f"strike_slider_flow={out['flow']}")
    if aframe or pitch_cap is not None or clean_end or lock_feet:
        out["verdict_edits"] = dict(edits)
        applied.append("strike_forwarded_verdict_edits")
    return out, applied


def apply_edits_to_kick_params(params: dict[str, Any], edits: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Apply parsed owner-verdict edits onto `proc_kick` build dict `b`, dossier `d`, or kick param dict."""
    if not edits or not isinstance(params, dict):
        return params, []
    out = copy.deepcopy(params)
    # Allow passing a full dossier dict directly
    if isinstance(out.get("build"), dict) and "keys" not in out:
        out["build"], applied = apply_edits_to_kick_params(out["build"], edits)
        return out, applied

    applied: list[str] = []
    crouch_d = float(edits.get("crouch_delta") or 0.0)
    turn_s = float(edits.get("torso_turn_scale") or 1.0)
    lean_d = float(edits.get("torso_lean_delta") or 0.0)
    speed_s = float(edits.get("speed_scale") or 1.0)
    pitch_cap = edits.get("clamp_torso_pitch_deg")
    aframe = bool(edits.get("enforce_aframe_balance"))
    lock_feet = bool(edits.get("lock_planted_feet"))
    smooth_passes = int(edits.get("polish_smooth_passes") or 0)
    smooth_ease = edits.get("smooth_ease")
    clean_end = bool(edits.get("clean_ending"))

    keys = out.get("keys")
    if isinstance(keys, list) and keys:
        if speed_s != 1.0 and speed_s > 0.2:
            old = [float(k["t"]) for k in keys]
            new = [old[0]]
            for a, b in zip(old, old[1:]):
                new.append(new[-1] + (b - a) / speed_s)
            for k, nt in zip(keys, new):
                k["t"] = round(nt, 4)
            applied.append(f"kick_speed_scale={speed_s}")

        for idx, k in enumerate(keys):
            if crouch_d != 0.0 and "dip" in k:
                k["dip"] = round(min(0.55, max(0.0, float(k["dip"]) + abs(crouch_d) * 0.65)), 3)
            if turn_s != 1.0 and "yaw" in k:
                k["yaw"] = round(max(-175.0, min(175.0, float(k["yaw"]) * turn_s)), 2)
            if lean_d != 0.0 and 0 < idx < len(keys) - 1:
                k["pitch"] = round(float(k.get("pitch", 0.0)) + lean_d * 0.6, 2)
            if pitch_cap is not None:
                cap = float(pitch_cap)
                if "pitch" in k:
                    k["pitch"] = round(max(-cap, min(cap, float(k["pitch"]))), 2)
                if "lean" in k:
                    k["lean"] = round(max(-cap * 1.4, min(cap * 1.4, float(k["lean"]))), 2)
            if aframe and "lean" in k:
                k["lean"] = round(max(-26.0, min(26.0, float(k["lean"]))), 2)
            if lock_feet and k.get("name") in ("guard", "land", "settle") and "toe" in k:
                k["toe"] = 0.0

        if clean_end and len(keys) >= 2:
            settle_s = float(edits.get("settle_hold_s", 0.16))
            k_end = copy.deepcopy(keys[0])
            k_end["name"] = "settle"
            k_end["t"] = round(float(keys[-1]["t"]) + settle_s, 4)
            k_end["stiff"] = max(1.2, float(k_end.get("stiff", 1.0)))
            keys.append(k_end)
            applied.append("kick_clean_ending")

        if crouch_d != 0.0:
            applied.append(f"kick_dip_delta={crouch_d}")
        if turn_s != 1.0:
            applied.append(f"kick_yaw_scale={turn_s}")
        if lean_d != 0.0:
            applied.append(f"kick_pitch_delta={lean_d}")
        if pitch_cap is not None:
            applied.append(f"kick_pitch_cap={pitch_cap}")
        if lock_feet:
            applied.append("kick_lock_planted_feet")

    if aframe:
        cur_ps = float(out.get("pivot_share", 0.7))
        out["pivot_share"] = round(max(0.5, min(0.85, cur_ps)), 3)
        applied.append("kick_enforce_aframe_balance")

    if smooth_passes > 0 or smooth_ease:
        follow = dict(out.get("follow") or {})
        for j in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"):
            if j in follow:
                follow[j] = round(max(0.1, float(follow[j]) * 0.8), 3)
        if follow:
            out["follow"] = follow
        if out.get("polish") is False:
            out["polish"] = True
        applied.append("kick_smooth_follow")

    return out, applied


def apply_edits_to_react_params(params: dict[str, Any], edits: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Apply parsed owner-verdict edits onto `proc_react` hit dict, build dict `b`, or dossier `d`."""
    if not edits or not isinstance(params, dict):
        return params, []
    out = copy.deepcopy(params)
    if isinstance(out.get("build"), dict) and "hit" not in out:
        out["build"], applied = apply_edits_to_react_params(out["build"], edits)
        return out, applied

    applied: list[str] = []
    speed_s = float(edits.get("speed_scale") or 1.0)
    turn_s = float(edits.get("torso_turn_scale") or 1.0)
    pitch_cap = edits.get("clamp_torso_pitch_deg")
    aframe = bool(edits.get("enforce_aframe_balance"))
    lock_feet = bool(edits.get("lock_planted_feet"))
    smooth_passes = int(edits.get("polish_smooth_passes") or 0)
    smooth_ease = edits.get("smooth_ease")
    clean_end = bool(edits.get("clean_ending"))

    # Operate on nested `hit` if this is a build dict, otherwise treat `out` directly as a hit dict
    is_build = isinstance(out.get("hit"), dict)
    hit = out["hit"] if is_build else out

    if speed_s != 1.0 and speed_s > 0.2:
        if "speed" in hit:
            hit["speed"] = round(max(4.0, min(20.0, float(hit["speed"]) * speed_s)), 3)
        else:
            hit["speed"] = round(11.0 * speed_s, 3)
        if "dur" in hit:
            hit["dur"] = round(max(0.06, min(0.35, float(hit["dur"]) / speed_s)), 4)
        applied.append(f"react_speed_scale={speed_s}")

    if aframe or pitch_cap is not None:
        if "speed" in hit:
            hit["speed"] = round(min(float(hit["speed"]), 11.5), 3)
        if "spin" in hit:
            hit["spin"] = round(max(-2.2, min(2.2, float(hit["spin"]))), 3)
        hit["w_joint"] = round(max(float(hit.get("w_joint", 14.0)), 16.5), 2)
        applied.append("react_balance_stiffness")

    if turn_s != 1.0:
        cur_spin = float(hit.get("spin", 2.0))
        hit["spin"] = round(max(-4.5, min(4.5, cur_spin * turn_s)), 3)
        applied.append(f"react_spin_scale={turn_s}")

    if smooth_passes > 0 or smooth_ease:
        hit["w_joint"] = round(max(float(hit.get("w_joint", 14.0)), 16.0), 2)
        if "dur" in hit:
            hit["dur"] = round(min(0.30, float(hit["dur"]) * 1.15), 4)
        if is_build and not out.get("polish"):
            out["polish"] = True
        applied.append("react_smooth_damping")

    if clean_end and is_build:
        settle_s = float(edits.get("settle_hold_s", 0.16))
        out["seconds"] = round(float(out.get("seconds", 2.4)) + settle_s, 3)
        applied.append("react_clean_ending")

    if lock_feet:
        if is_build:
            out["pin_feet"] = True
        else:
            out["pin_feet"] = True
        applied.append("react_lock_planted_feet")

    return out, applied


ROUTE_APPLIERS = {
    "direct": apply_edits_to_pose_spec,
    "action_director": apply_edits_to_pose_spec,
    "pose_spec": apply_edits_to_pose_spec,
    "proc_blade": apply_edits_to_gesture,
    "gesture": apply_edits_to_gesture,
    "gesture_synth": apply_edits_to_gesture,
    "fp_weapon": apply_edits_to_gesture,
    "proc_strike": apply_edits_to_strike_params,
    "strike": apply_edits_to_strike_params,
    "proc_kick": apply_edits_to_kick_params,
    "kick": apply_edits_to_kick_params,
    "proc_react": apply_edits_to_react_params,
    "react": apply_edits_to_react_params,
}


def apply_edits_for_route(
    route: str,
    payload: dict[str, Any],
    edits: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    """Unified verdict-edit dispatcher across all 5 Parallax animation builders."""
    key = str(route or "").strip().lower()
    fn = ROUTE_APPLIERS.get(key)
    if fn is None:
        valid = ", ".join(sorted(ROUTE_APPLIERS))
        raise ValueError(f"verdict_feedback: unknown route {route!r} (expected one of {valid})")
    if not edits:
        return payload, []
    return fn(payload, edits)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0
    if args[0] == "parse" and len(args) >= 2:
        print(json.dumps(parse_verdict_words(" ".join(args[1:]))))
        return 0
    if args[0] == "for-piece" and len(args) >= 2:
        print(json.dumps(edits_for_piece(args[1], root=ROOT)))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
