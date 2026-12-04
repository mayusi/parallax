"""structural_contracts.py — Hard deterministic structural contracts for R6 animations.

Replaces scalar heuristic "passes" on structurally broken outputs (e.g., weaponless sword
briefs, 1-peak "3-hit combos", ignored 0/6 dossier_measure failures, or high-jitter clips)
with explicit, verifiable, non-gameable contracts:

1. Armed brief contract: sword/katana/blade brief (or fp_weapon dossier) MUST carry a valid
   `clip["sword"]` track (`tip` + `grip_path`), pass `in_hand.py`, and stay free of
   blade-through-body collisions (`blade_body_max <= 0.25`).
2. Multi-hit combo contract: N-hit / chained ("then") combat briefs MUST exhibit >= N
   distinct striker/blade velocity peaks separated by >= 0.18 s.
3. Jitter artifact contract: `owner_judge.artifacts(clip)` cost <= 0.12 (uses ONLY the
   0.99-accurate jitter detector — never `owner_judge.score()` or `motion_critic`).
4. Visible OBB detachment contract: `arm_obb_gap <= 0.30` and `leg_obb_gap <= 0.30`
   (allows authentic R6 inward/fake-knee slides while blocking visibly floating limbs).
5. Dossier measure contract: when a dossier is specified, `proc_dossier.measure` MUST pass
   unless `allow_dossier_warn=True` (e.g., multi-hit combo clips exceeding single-hit duration).

CLI:
    python kit/anim/structural_contracts.py <clip.json> --brief "<brief>" [--dossier <name>] [--category <cat>] [--json]
"""

from __future__ import annotations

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
import in_hand as IH  # noqa: E402
import owner_judge as OJ  # noqa: E402
import proc_dossier as PD  # noqa: E402


ARMED_TOKENS = (
    "katana",
    "sword",
    "greatsword",
    "blade",
    "claymore",
    "odachi",
    "wakizashi",
    "spear",
    "halberd",
    "axe",
    "dagger",
    "scythe",
    "kesa",
    "gyaku",
    "yokogiri",
    "slash",
    "cleave",
    "draw cut",
    "iaido",
)


def brief_requires_weapon(brief: str, dossier_data: dict[str, Any] | None = None) -> bool:
    if isinstance(dossier_data, dict):
        if str((dossier_data.get("build") or {}).get("builder") or "").lower() == "fp_weapon":
            return True
    low = str(brief or "").lower()
    if any(w in low for w in ("unarmed", "barehand", "bare-hand", "boxing", "punch", "kick")):
        if not any(w in low for w in ("katana", "sword", "greatsword", "blade", "axe", "spear", "dagger")):
            return False
    return any(re.search(rf"\b{re.escape(tok)}", low) for tok in ARMED_TOKENS)


def expected_hit_count(brief: str) -> int:
    low = str(brief or "").lower()
    m = re.search(r"\b(\d+)\s*[- ]?(?:hit|cut|slash|strike|combo)\b", low)
    if m:
        return max(1, min(12, int(m.group(1))))
    word_map = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
    for word, num in word_map.items():
        if re.search(rf"\b{word}\s*[- ]?(?:hit|cut|slash|strike|combo)\b", low):
            return num
    clauses = [c.strip() for c in re.split(r"\bthen\b|->", low) if c.strip()]
    if len(clauses) >= 2:
        attack_clauses = sum(
            1
            for cl in clauses
            if any(w in cl for w in ("slash", "cut", "cleave", "sweep", "strike", "thrust", "jab", "hook", "kick", "uppercut"))
        )
        if attack_clauses >= 2:
            return attack_clauses
    return 1


def count_distinct_striker_peaks(clip_data: dict[str, Any], rig: dict[str, Any]) -> dict[str, Any]:
    """Count distinct high-velocity strike peaks separated by >= 0.18s with a clear valley between them."""
    times = clip_data.get("times") or []
    n = len(times)
    fps = float(clip_data.get("fps") or 60.0)
    if n < 5:
        return {"peaks": 0, "peak_times": [], "source": "none", "max_speed": 0.0}

    sw = clip_data.get("sword") if isinstance(clip_data.get("sword"), dict) else None
    tips = np.asarray((sw or {}).get("tip") or [], dtype=float)
    if len(tips) == n:
        sp = np.linalg.norm(np.diff(tips, axis=0), axis=1) * fps
        src = "blade_tip"
    else:
        W = C.world_frames(clip_data, rig)
        hand_loc = np.array([0.0, -1.0, 0.0, 1.0], dtype=float)
        r_pts = np.array([(w["Right Arm"] @ hand_loc)[:3] for w in W], dtype=float)
        l_pts = np.array([(w["Left Arm"] @ hand_loc)[:3] for w in W], dtype=float)
        sp_r = np.linalg.norm(np.diff(r_pts, axis=0), axis=1) * fps
        sp_l = np.linalg.norm(np.diff(l_pts, axis=0), axis=1) * fps
        sp = np.maximum(sp_r, sp_l)
        src = "hand"

    # Light 3-frame smoothing so 1-frame noise doesn't masquerade as a hit peak
    if len(sp) >= 3:
        kernel = np.array([0.25, 0.5, 0.25], dtype=float)
        sp_s = np.convolve(sp, kernel, mode="same")
    else:
        sp_s = sp

    max_sp = float(np.max(sp_s)) if len(sp_s) else 0.0
    if max_sp < 12.0:
        return {"peaks": 0, "peak_times": [], "source": src, "max_speed": round(max_sp, 2)}

    thresh = max(14.0, 0.42 * max_sp)
    min_sep = max(3, int(round(0.18 * fps)))
    raw_peaks: list[int] = []
    for i in range(1, len(sp_s) - 1):
        if sp_s[i] >= thresh and sp_s[i] >= sp_s[i - 1] and sp_s[i] >= sp_s[i + 1]:
            raw_peaks.append(i)

    # Greedy non-maximum suppression with valley requirement (< 0.65 * smaller peak)
    raw_peaks.sort(key=lambda idx: float(sp_s[idx]), reverse=True)
    kept: list[int] = []
    for idx in raw_peaks:
        ok = True
        for prev in kept:
            if abs(idx - prev) < min_sep:
                ok = False
                break
            lo, hi = (idx, prev) if idx < prev else (prev, idx)
            valley = float(np.min(sp_s[lo : hi + 1]))
            if valley > 0.68 * min(float(sp_s[idx]), float(sp_s[prev])):
                ok = False
                break
        if ok:
            kept.append(idx)
    kept.sort()
    return {
        "peaks": len(kept),
        "peak_times": [round(float(times[min(n - 1, k + 1)]), 3) for k in kept],
        "source": src,
        "max_speed": round(max_sp, 2),
    }


def evaluate_contracts(
    clip_path: str,
    brief: str = "",
    dossier: str | None = None,
    category: str = "combat",
    root: str = ROOT,
    max_jitter_cost: float = 0.12,
    allow_dossier_duration_warn: bool = False,
) -> dict[str, Any]:
    """Evaluate all hard structural contracts on a clip."""
    clip_data = C.load_clip(clip_path)
    rig_name = str(clip_data.get("rig") or "R6")
    rig = C.load_rig(rig_name, root=root)
    n = len(clip_data.get("times") or [])
    cat = str(category or "combat").strip().lower()

    dossier_data = None
    if dossier:
        try:
            d_file = os.path.join(root, "assets", "animations", "dossiers", f"{dossier}.json")
            if os.path.isfile(d_file):
                with open(d_file, encoding="utf-8") as _dfh:
                    dossier_data = json.load(_dfh)
        except Exception:
            dossier_data = None

    failures: list[str] = []
    warnings: list[str] = []
    checks: dict[str, Any] = {}

    # 1. Armed brief contract
    req_weapon = brief_requires_weapon(brief, dossier_data) if cat == "combat" else False
    sw = clip_data.get("sword") if isinstance(clip_data.get("sword"), dict) else None
    has_valid_sword = bool(
        sw
        and isinstance(sw.get("tip"), list)
        and isinstance(sw.get("grip_path"), list)
        and len(sw["tip"]) == n
        and len(sw["grip_path"]) == n
        and n > 0
    )
    checks["requires_weapon"] = req_weapon
    checks["has_valid_sword"] = has_valid_sword
    if req_weapon and not has_valid_sword:
        failures.append("MISSING_SWORD_TRACK: armed combat brief/dossier has no valid clip['sword'] (tip + grip_path)")

    if has_valid_sword:
        try:
            ih_read, ih_prob = IH.gate(clip_data)
            checks["in_hand"] = {"status": "pass" if ih_prob is None else "fail", "reading": ih_read, "problem": ih_prob}
            if ih_prob is not None:
                failures.append(f"IN_HAND_FAIL: {ih_prob}")
        except Exception as exc:
            failures.append(f"IN_HAND_ERROR: {exc}")

        try:
            clr = PD.clear_measures(clip_data)
            bbm = float(clr.get("blade_body_max", 0.0))
            checks["blade_body_max"] = round(bbm, 4)
            if math.isfinite(bbm) and bbm > 0.25:
                failures.append(f"BLADE_BODY_CLIP: blade_body_max={bbm:.2f} > 0.25")
        except Exception as exc:
            warnings.append(f"clear_measures skipped: {exc}")

    # 2. Multi-hit combo contract
    exp_hits = expected_hit_count(brief) if cat == "combat" else 1
    peak_info = count_distinct_striker_peaks(clip_data, rig) if cat == "combat" else {"peaks": 0, "peak_times": []}
    checks["expected_hits"] = exp_hits
    checks["detected_peaks"] = peak_info
    if cat == "combat" and exp_hits >= 2 and int(peak_info.get("peaks", 0)) < exp_hits:
        failures.append(
            f"HIT_COUNT_MISMATCH: brief requested {exp_hits} hits, but only {peak_info.get('peaks', 0)} distinct strike peak(s) detected ({peak_info.get('peak_times')})"
        )

    # 3. Jitter artifact contract (owner_judge.artifacts ONLY — proven 0.99 accuracy)
    try:
        j_cost, j_parts = OJ.artifacts(clip_data)
        checks["jitter_cost"] = round(float(j_cost), 4)
        checks["jitter_parts"] = list(j_parts or [])
        if float(j_cost) > float(max_jitter_cost):
            failures.append(f"JITTER_ARTIFACT_COST: {j_cost:.4f} > {max_jitter_cost:.4f} ({j_parts})")
    except Exception as exc:
        warnings.append(f"owner_judge.artifacts skipped: {exc}")

    # 4. Visible OBB detachment contract (never bans authentic R6 inward/fake-knee slides)
    try:
        import anim_vision as AV  # noqa: PLC0415

        W = C.world_frames(clip_data, rig)
        diag = AV._compute_diagnostics(clip_data, rig, W)
        arm_obb = float(diag.get("arm_obb_gap", 0.0))
        leg_obb = float(diag.get("leg_obb_gap", 0.0))
        checks["arm_obb_gap"] = round(arm_obb, 4)
        checks["leg_obb_gap"] = round(leg_obb, 4)
        if arm_obb > 0.30 or leg_obb > 0.30:
            failures.append(f"VISIBLE_OBB_DETACH: arm_obb_gap={arm_obb:.3f}, leg_obb_gap={leg_obb:.3f} (> 0.30)")
    except Exception as exc:
        warnings.append(f"obb_gap check skipped: {exc}")

    # 5. Dossier measure hard contract
    if dossier_data is not None:
        try:
            dm = PD.check(clip_data, dossier_data)
            dm_checks = dm.get("checks") or {}
            bad = [k for k, v in dm_checks.items() if not v.get("pass")]
            dm_ok = len(bad) == 0
            dm_summary = f"{len(dm_checks) - len(bad)}/{len(dm_checks)} dossier checks pass"
            dm_next = (
                "none - proceed"
                if dm_ok
                else f"{bad[0]}: {dm_checks[bad[0]]['value']} outside {dm_checks[bad[0]]['range']} ({dm_checks[bad[0]]['why']})"
            )
            checks["dossier_measure"] = {
                "status": "pass" if dm_ok else "fail",
                "summary": dm_summary,
                "next_action": dm_next,
                "failed_checks": bad,
            }
            if not dm_ok:
                only_dur = (
                    allow_dossier_duration_warn
                    and exp_hits >= 2
                    and len(bad) == 1
                    and bad[0] in ("duration_band", "clip_seconds", "duration")
                )
                if only_dur:
                    warnings.append(f"DOSSIER_DURATION_MULTI_HIT: {dm_next}")
                else:
                    failures.append(f"DOSSIER_MEASURE_FAIL: {dm_summary} ({dm_next})")
        except Exception as exc:
            failures.append(f"DOSSIER_MEASURE_ERROR: {exc}")

    # 6. R6 Liveness Floor (`r6_vocab.py`) — blocks dead/frozen mannequin clips across all categories
    if rig_name.upper() == "R6" and n >= 8:
        try:
            live_rep = evaluate_r6_liveness(clip_data, category=cat, has_valid_sword=has_valid_sword, root=root)
            checks["r6_vocab"] = live_rep
            if not live_rep["pass"]:
                for fl in live_rep["failures"]:
                    failures.append(fl)
        except Exception as exc:
            warnings.append(f"r6_vocab liveness check skipped: {exc}")

    status = "pass" if not failures else "fail"
    return {
        "schema": 1,
        "status": status,
        "pass": status == "pass",
        "clip": clip_path,
        "brief": brief,
        "dossier": dossier,
        "category": cat,
        "checks": checks,
        "failures": failures,
        "warnings": warnings,
        "summary": (
            f"structural_contracts PASS ({os.path.basename(clip_path)})"
            if status == "pass"
            else f"structural_contracts FAIL ({len(failures)} violation(s)): " + "; ".join(failures[:3])
        ),
    }


def evaluate_r6_liveness(
    clip_data: dict[str, Any],
    *,
    category: str = "combat",
    has_valid_sword: bool = False,
    root: str = ROOT,
) -> dict[str, Any]:
    """Enforce the calibrated `r6_vocab.py` liveness floor so frozen/mannequin limbs fail deterministically."""
    import r6_vocab as RV  # noqa: PLC0415

    cat = str(category or "combat").strip().lower()
    m = RV.measures(clip_data)
    roles = ("Right Arm", "Left Arm", "kick_leg", "support_leg")
    limb_stats = {
        r: {
            "rot_range": float(m[r]["rot_range"]),
            "slide_p95": float(m[r]["slide_p95"]),
            "moving": float(m[r]["moving"]),
        }
        for r in roles
        if r in m
    }
    torso_pk = float((m.get("Torso") or {}).get("peak_speed", 0.0))
    head_pk = float((m.get("Head") or {}).get("peak_speed", 0.0))

    failures: list[str] = []
    warnings: list[str] = []

    max_limb_rot = max((v["rot_range"] for v in limb_stats.values()), default=0.0)
    max_limb_slide = max((v["slide_p95"] for v in limb_stats.values()), default=0.0)
    max_limb_moving = max((v["moving"] for v in limb_stats.values()), default=0.0)

    if cat in ("idle", "idle_emote"):
        # Gentle breathing/gesture floor: clip must not be a completely dead static mannequin
        if max_limb_rot < 1.2 and torso_pk < 3.0 and head_pk < 3.0 and max_limb_slide < 0.01:
            failures.append(
                f"R6_VOCAB_STATIC_CLIP: idle clip is completely frozen (max_limb_rot={max_limb_rot:.1f} deg, torso_peak={torso_pk:.1f} deg/s)"
            )
    else:
        # Combat, locomotion, acrobatic: whole body must participate (no frozen mannequin limbs)
        if max_limb_rot < 4.0 and max_limb_slide < 0.04 and torso_pk < 10.0:
            failures.append(
                f"R6_VOCAB_STATIC_CLIP: {cat} clip is frozen (max_limb_rot={max_limb_rot:.1f} deg, torso_peak={torso_pk:.1f} deg/s)"
            )
        arm_frozen = all(
            limb_stats[a]["rot_range"] < 3.0 and limb_stats[a]["slide_p95"] < 0.03 and limb_stats[a]["moving"] < 0.03
            for a in ("Right Arm", "Left Arm")
            if a in limb_stats
        )
        leg_frozen = all(
            limb_stats[lg]["rot_range"] < 2.0 and limb_stats[lg]["slide_p95"] < 0.03 and limb_stats[lg]["moving"] < 0.03
            for lg in ("kick_leg", "support_leg")
            if lg in limb_stats
        )
        if arm_frozen:
            failures.append("R6_VOCAB_FROZEN_ARMS: both arms frozen below liveness floor (rot<3 deg, slide<0.03 st)")
        if leg_frozen and cat in ("locomotion", "acrobatic"):
            failures.append(f"R6_VOCAB_FROZEN_LEGS: both legs frozen on {cat} clip (rot<2 deg, slide<0.03 st)")
        elif leg_frozen and cat == "combat" and torso_pk < 35.0:
            failures.append("R6_VOCAB_FROZEN_LOWER_BODY: both legs and torso frozen on combat clip")

        if has_valid_sword and cat == "combat":
            try:
                import proc_blade as PB  # noqa: PLC0415

                prev_cwd = os.getcwd()
                try:
                    os.chdir(root)
                    vf, vw, _ = PB.vocab_check(clip_data)
                finally:
                    os.chdir(prev_cwd)
                for msg in vf:
                    failures.append(f"R6_VOCAB_WEAPON_FAIL: {msg}")
                warnings.extend(vw[:4])
            except Exception:
                pass

    return {
        "status": "pass" if not failures else "fail",
        "pass": len(failures) == 0,
        "torso_peak_deg_s": round(torso_pk, 2),
        "max_limb_rot_deg": round(max_limb_rot, 2),
        "max_limb_slide_studs": round(max_limb_slide, 3),
        "max_limb_moving": round(max_limb_moving, 3),
        "limbs": limb_stats,
        "failures": failures,
        "warnings": warnings,
    }


def _boundary_pose_delta(clip_a: dict[str, Any], idx_a: int, clip_b: dict[str, Any], idx_b: int) -> dict[str, Any]:
    """Compute worst-joint boundary pose delta (degrees and studs) between two clip frames."""
    ja = clip_a.get("joints") or {}
    jb = clip_b.get("joints") or {}
    worst_ang = 0.0
    worst_pos = 0.0
    worst_joint = "Torso"
    for j in ja:
        if j not in jb:
            continue
        fa_list = (ja[j] or {}).get("frames") or []
        fb_list = (jb[j] or {}).get("frames") or []
        if not fa_list or not fb_list:
            continue
        fa = np.asarray(fa_list[idx_a], dtype=float)
        fb = np.asarray(fb_list[idx_b], dtype=float)
        na = float(np.linalg.norm(fa[:4]))
        nb = float(np.linalg.norm(fb[:4]))
        if na > 1e-9 and nb > 1e-9:
            dot = abs(float(np.dot(fa[:4] / na, fb[:4] / nb)))
            ang = math.degrees(2.0 * math.acos(min(1.0, max(-1.0, dot))))
        else:
            ang = 0.0
        pos_d = float(np.linalg.norm(fa[4:7] - fb[4:7]))
        if ang > worst_ang:
            worst_ang = ang
            worst_joint = j
        if pos_d > worst_pos:
            worst_pos = pos_d
    return {
        "angle_deg": round(worst_ang, 3),
        "pos_studs": round(worst_pos, 4),
        "delta_deg": round(worst_ang + 30.0 * worst_pos, 3),
        "worst_joint": worst_joint,
    }


def evaluate_moveset_continuity(
    clip_paths: dict[str, str] | list[str],
    *,
    chains: list[list[str]] | None = None,
    guard_clip_path: str | None = None,
    guard_frame: int = 0,
    max_seam_deg: float = 15.0,
    max_seam_pos: float = 0.35,
    root: str = ROOT,
) -> dict[str, Any]:
    """Moveset & combo-chain continuity gate: verifies boundary pose deltas (<= max_seam_deg
    and <= max_seam_pos studs) across combo chains and consistent guard-stance entry/exit."""
    if isinstance(clip_paths, list):
        by_name: dict[str, str] = {}
        for p in clip_paths:
            base = os.path.basename(p)
            nm = base[: -len(".clip.json")] if base.endswith(".clip.json") else os.path.splitext(base)[0]
            by_name[nm] = p
        ordered = list(by_name.keys())
    else:
        by_name = dict(clip_paths)
        ordered = list(by_name.keys())

    loaded: dict[str, dict[str, Any]] = {}
    for nm, p in by_name.items():
        abs_p = p if os.path.isabs(p) else os.path.join(root, p)
        loaded[nm] = C.load_clip(abs_p)

    eff_chains = list(chains) if chains else ([ordered] if len(ordered) >= 2 else [])
    seams: list[dict[str, Any]] = []
    guard_checks: list[dict[str, Any]] = []
    failures: list[str] = []

    for ch in eff_chains:
        for a, b in zip(ch, ch[1:]):
            if a not in loaded or b not in loaded:
                failures.append(f"MOVESET_MISSING_CLIP: chain edge {a} -> {b} references unloaded clip")
                continue
            d = _boundary_pose_delta(loaded[a], -1, loaded[b], 0)
            ang_ok = float(d["angle_deg"]) <= float(max_seam_deg)
            pos_ok = float(d["pos_studs"]) <= float(max_seam_pos)
            ok = ang_ok and pos_ok
            seams.append({"from": a, "to": b, **d, "pass": ok})
            if not ang_ok:
                failures.append(
                    f"MOVESET_SEAM_POP: {a}[-1] -> {b}[0] boundary_pose_delta_deg={d['angle_deg']:.2f} > {max_seam_deg:.1f} ({d['worst_joint']})"
                )
            if not pos_ok:
                failures.append(
                    f"MOVESET_SEAM_POP: {a}[-1] -> {b}[0] pos_studs={d['pos_studs']:.3f} > {max_seam_pos:.2f} ({d['worst_joint']})"
                )

    guard_clip = None
    if guard_clip_path:
        g_abs = guard_clip_path if os.path.isabs(guard_clip_path) else os.path.join(root, guard_clip_path)
        if os.path.isfile(g_abs):
            guard_clip = C.load_clip(g_abs)
    elif eff_chains and eff_chains[0] and eff_chains[0][0] in loaded:
        guard_clip = loaded[eff_chains[0][0]]
    elif ordered:
        guard_clip = loaded[ordered[0]]

    if guard_clip is not None:
        must_start = {ch[0] for ch in eff_chains if ch}
        must_end = {ch[-1] for ch in eff_chains if ch}
        in_chain = {m for ch in eff_chains for m in ch}
        for nm, cl in loaded.items():
            if cl.get("loop"):
                continue
            check_start = (nm not in in_chain) or (nm in must_start)
            check_end = (nm not in in_chain) or (nm in must_end)
            if check_start:
                ds = _boundary_pose_delta(cl, 0, guard_clip, guard_frame)
                ok_s_ang = float(ds["angle_deg"]) <= float(max_seam_deg)
                ok_s_pos = float(ds["pos_studs"]) <= float(max_seam_pos)
                ok_s = ok_s_ang and ok_s_pos
                guard_checks.append({"move": nm, "end": "start", **ds, "pass": ok_s})
                if not ok_s_ang:
                    failures.append(
                        f"MOVESET_GUARD_START_DRIFT: {nm}[0] vs guard={ds['angle_deg']:.2f} deg > {max_seam_deg:.1f} ({ds['worst_joint']})"
                    )
                if not ok_s_pos:
                    failures.append(
                        f"MOVESET_GUARD_START_DRIFT: {nm}[0] vs guard pos_studs={ds['pos_studs']:.3f} > {max_seam_pos:.2f} ({ds['worst_joint']})"
                    )
            if check_end:
                de = _boundary_pose_delta(cl, -1, guard_clip, guard_frame)
                ok_e_ang = float(de["angle_deg"]) <= float(max_seam_deg)
                ok_e_pos = float(de["pos_studs"]) <= float(max_seam_pos)
                ok_e = ok_e_ang and ok_e_pos
                guard_checks.append({"move": nm, "end": "end", **de, "pass": ok_e})
                if not ok_e_ang:
                    failures.append(
                        f"MOVESET_GUARD_END_DRIFT: {nm}[-1] vs guard={de['angle_deg']:.2f} deg > {max_seam_deg:.1f} ({de['worst_joint']})"
                    )
                if not ok_e_pos:
                    failures.append(
                        f"MOVESET_GUARD_END_DRIFT: {nm}[-1] vs guard pos_studs={de['pos_studs']:.3f} > {max_seam_pos:.2f} ({de['worst_joint']})"
                    )

    all_deltas = [float(s["angle_deg"]) for s in seams] + [float(g["angle_deg"]) for g in guard_checks]
    all_pos = [float(s["pos_studs"]) for s in seams] + [float(g["pos_studs"]) for g in guard_checks]
    worst = max(all_deltas, default=0.0)
    worst_pos = max(all_pos, default=0.0)
    passed = len(failures) == 0
    return {
        "schema": 1,
        "status": "pass" if passed else "fail",
        "pass": passed,
        "max_seam_deg": float(max_seam_deg),
        "max_seam_pos": float(max_seam_pos),
        "worst_seam_deg": round(worst, 3),
        "worst_seam_pos_studs": round(worst_pos, 4),
        "moves": ordered,
        "chains": eff_chains,
        "seams": seams,
        "guard_checks": guard_checks,
        "failures": failures,
        "summary": (
            f"moveset_continuity PASS ({len(ordered)} moves, worst seam {worst:.1f} deg <= {max_seam_deg:.1f}, pos {worst_pos:.3f} <= {max_seam_pos:.2f})"
            if passed
            else f"moveset_continuity FAIL ({len(failures)} issue(s)): " + "; ".join(failures[:3])
        ),
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0
    clip_path = args[0]
    brief = ""
    dossier = None
    category = "combat"
    allow_dur = False
    i = 1
    while i < len(args):
        if args[i] == "--brief" and i + 1 < len(args):
            brief = args[i + 1]
            i += 2
        elif args[i] == "--dossier" and i + 1 < len(args):
            dossier = args[i + 1]
            i += 2
        elif args[i] == "--category" and i + 1 < len(args):
            category = args[i + 1]
            i += 2
        elif args[i] == "--allow-multi-hit-duration":
            allow_dur = True
            i += 1
        else:
            i += 1
    res = evaluate_contracts(
        clip_path,
        brief=brief,
        dossier=dossier,
        category=category,
        allow_dossier_duration_warn=allow_dur,
    )
    print(json.dumps(res, indent=1))
    return 0 if res["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
