"""verdict_feedback.py — Turn the owner's real verdict words into named faults and concrete builder edits.

Closes the #1 gap between human critique and the next build:
  `kit verdict anim X 3 "legs look like stilts, falls over at the end"`
  -> parsed_faults: ["stilts", "off_balance", "bad_ending"]
  -> edits: {"crouch_delta": -0.14, "stance_width_delta": 0.24, "enforce_aframe_balance": True, "clean_ending": True}
  -> automatically applied by `action_director.direct_move` and `make_orchestrator` on the next build!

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


def apply_edits_to_pose_spec(pose_spec: dict[str, Any], edits: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Apply parsed owner-verdict edits directly onto an R6/R15 controller pose_spec."""
    if not edits:
        return pose_spec, []
    spec = copy.deepcopy(pose_spec)
    applied: list[str] = []
    keys = spec.get("keys")
    if not isinstance(keys, list) or not keys:
        return spec, applied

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
        # Ensure final key settles back toward balanced neutral guard posture cleanly
        k_end = copy.deepcopy(keys[0])
        last_k = keys[-1]
        if "f" in last_k:
            k_end["f"] = round(float(last_k["f"]) + max(6.0, float(edits.get("settle_hold_s", 0.16)) * float(spec.get("fps", 60))), 2)
        elif "t" in last_k:
            k_end["t"] = round(float(last_k["t"]) + float(edits.get("settle_hold_s", 0.16)), 4)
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
    if pitch_cap is not None:
        applied.append(f"clamp_torso_pitch_deg={pitch_cap}")
    if smooth_ease:
        applied.append(f"smooth_ease={smooth_ease}")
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
    speed_s = float(edits.get("speed_scale") or 1.0)
    pitch_cap = edits.get("clamp_torso_pitch_deg")
    stance_d = float(edits.get("stance_width_delta") or 0.0)

    for b in beats:
        torso = b.get("torso")
        if isinstance(torso, dict):
            if crouch_d != 0.0 and "crouch" in torso:
                # proc_blade crouch is positive depth (e.g. 0.32); negative crouch_delta means deeper crouch
                torso["crouch"] = round(min(0.48, max(0.18, float(torso["crouch"]) + abs(crouch_d))), 3)
            if turn_s != 1.0 and "yaw" in torso:
                torso["yaw"] = round(max(-65.0, min(65.0, float(torso["yaw"]) * turn_s)), 2)
            if pitch_cap is not None and "pitch" in torso:
                cap = float(pitch_cap)
                torso["pitch"] = round(max(-cap * 0.45, min(cap, float(torso["pitch"]))), 2)
        if speed_s != 1.0 and speed_s > 0.2 and "t" in b and float(b["t"]) > 0.0:
            b["t"] = round(float(b["t"]) / speed_s, 4)

    if speed_s != 1.0 and speed_s > 0.2 and "end" in g:
        g["end"] = round(float(g["end"]) / speed_s, 4)

    if stance_d != 0.0 and isinstance(g.get("feet"), dict):
        for leg, steps in g["feet"].items():
            if not isinstance(steps, list):
                continue
            sx = -1.0 if leg == "Left Leg" else 1.0
            for st in steps:
                if isinstance(st, dict) and isinstance(st.get("at"), list) and len(st["at"]) >= 2:
                    st["at"][0] = round(float(st["at"][0]) + sx * 0.35 * stance_d, 3)

    if crouch_d != 0.0:
        applied.append(f"gesture_crouch_delta={crouch_d}")
    if turn_s != 1.0:
        applied.append(f"gesture_yaw_scale={turn_s}")
    if pitch_cap is not None:
        applied.append(f"gesture_pitch_cap={pitch_cap}")
    if speed_s != 1.0:
        applied.append(f"gesture_speed_scale={speed_s}")
    if stance_d != 0.0:
        applied.append(f"gesture_stance_delta={stance_d}")
    return g, applied


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0
    if args[0] == "parse" and len(args) >= 2:
        print(json.dumps(parse_verdict_words(" ".join(args[1:])), indent=1))
        return 0
    if args[0] == "for-piece" and len(args) >= 2:
        print(json.dumps(edits_for_piece(args[1], root=ROOT), indent=1))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
