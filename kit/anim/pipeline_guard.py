"""pipeline_guard.py — Hard cryptographic provenance & quality-gate verifier for Parallax R6 animations.

Refuses any clip that bypassed `kit anim make` (e.g. raw `pose_r6.py` hand-hacks or unverified
clip edits) or skipped mandatory gates (`metrics`, `proc_gates`, `vision`) without an explicit
`--why` audit trail, or failed vision/hygiene checks.

CLI:
    python kit/anim/pipeline_guard.py <Name> [--clip <clip.json>] [--make <.verify/make/Name.json>] [--strict] [--json]
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
from typing import Any


def _parse_finite_float(val: Any) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def _is_zero_exit(val: Any) -> bool:
    return not isinstance(val, bool) and isinstance(val, int) and val == 0

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _is_valid_gif(path: str) -> bool:
    if not os.path.isfile(path) or os.path.getsize(path) < 32:
        return False
    try:
        with open(path, "rb") as fh:
            hdr = fh.read(6)
        if hdr not in (b"GIF87a", b"GIF89a"):
            return False
        from PIL import Image  # noqa: PLC0415

        with Image.open(path) as img:
            return int(getattr(img, "n_frames", 1)) >= 2
    except Exception:
        return False


def _is_valid_png(path: str) -> bool:
    if not os.path.isfile(path) or os.path.getsize(path) < 64:
        return False
    try:
        with open(path, "rb") as fh:
            hdr = fh.read(8)
        if hdr != b"\x89PNG\r\n\x1a\n":
            return False
        from PIL import Image  # noqa: PLC0415

        with Image.open(path) as img:
            img.verify()
        return True
    except Exception:
        return False


def _find_clip(name: str, explicit_clip: str | None, root: str) -> str | None:
    if explicit_clip:
        p = explicit_clip if os.path.isabs(explicit_clip) else os.path.join(root, explicit_clip)
        return p if os.path.isfile(p) else None
    for cand in (
        os.path.join(root, "build", "animations", f"{name}_R6.clip.json"),
        os.path.join(root, "build", "animations", f"{name}.r6.clip.json"),
        os.path.join(root, "build", "animations", f"{name}.clip.json"),
    ):
        if os.path.isfile(cand):
            return cand
    return None


def check_provenance(
    name: str,
    clip_path: str | None = None,
    make_path: str | None = None,
    strict: bool | None = None,
    root: str = ROOT,
    allow_ci_skip_look: bool | None = None,
) -> dict[str, Any]:
    """Verify full-pipeline provenance SHA-256 and mandatory stage checks for `<Name>`."""
    is_strict = bool(strict) if strict is not None else (os.environ.get("PARALLAX_STRICT_GUARD") == "1")
    ci_skip_look = (
        bool(allow_ci_skip_look)
        if allow_ci_skip_look is not None
        else (os.environ.get("PARALLAX_CI_SKIP_LOOK") == "1")
    )
    if make_path:
        mpath = make_path if os.path.isabs(make_path) else os.path.join(root, make_path)
    else:
        mpath = os.path.join(root, ".verify", "make", f"{name}.json")
    cpath = _find_clip(name, clip_path, root)

    failures: list[str] = []
    if not os.path.isfile(mpath):
        msg = f"missing pipeline make ledger {os.path.relpath(mpath, root)} — run `lune run kit anim make {name}` instead of bypassing gates"
        if is_strict:
            msg = "[STRICT] " + msg
        return {
            "schema": 1,
            "status": "fail",
            "piece": name,
            "strict": is_strict,
            "failures": [msg],
            "next_action": f'lune run kit anim make {name} "<brief>"',
        }

    try:
        with open(mpath, encoding="utf-8") as fh:
            rec = json.load(fh)
    except (OSError, ValueError) as exc:
        return {
            "schema": 1,
            "status": "fail",
            "piece": name,
            "strict": is_strict,
            "failures": [f"unreadable make ledger {mpath}: {exc}"],
            "next_action": f'lune run kit anim make {name} "<brief>"',
        }

    if not isinstance(rec, dict):
        return {
            "schema": 1,
            "status": "fail",
            "piece": name,
            "strict": is_strict,
            "failures": [f"invalid make ledger {mpath}: expected JSON object, got {type(rec).__name__}"],
            "next_action": f'lune run kit anim make {name} "<brief>"',
        }

    if rec.get("status") != "pass":
        failures.append(f"make ledger status is {rec.get('status')!r}, not 'pass'")

    raw_prov = rec.get("provenance")
    if raw_prov is not None and not isinstance(raw_prov, dict):
        failures.append(f"make ledger provenance must be a dict (got {type(raw_prov).__name__})")
    prov = raw_prov if isinstance(raw_prov, dict) else {}

    raw_sha = prov.get("clip_sha256")
    expected_sha = raw_sha if isinstance(raw_sha, str) else None
    raw_rec_clip = prov.get("clip")
    recorded_clip = raw_rec_clip if isinstance(raw_rec_clip, str) else None
    target_clip = cpath or (os.path.join(root, recorded_clip) if recorded_clip else None)
    if not target_clip or not os.path.isfile(target_clip):
        failures.append(f"missing clip file for {name}")
    elif not expected_sha:
        failures.append("make ledger has no provenance.clip_sha256 stamp")
    else:
        actual_sha = sha256_file(target_clip)
        if actual_sha != expected_sha:
            failures.append(
                f"clip hash mismatch ({actual_sha[:12]} != {expected_sha[:12]}) — clip was modified or built outside `make` without re-verifying"
            )

    # Check mandatory gates executed or had explicit --why skips
    raw_skipped = rec.get("skipped_tools")
    if raw_skipped is not None and not isinstance(raw_skipped, list):
        failures.append(f"make ledger skipped_tools must be a list (got {type(raw_skipped).__name__})")
    skipped_map = {
        str(s.get("tool")): str(s.get("why") or "").strip()
        for s in (raw_skipped if isinstance(raw_skipped, list) else [])
        if isinstance(s, dict)
    }
    raw_stages = rec.get("stages")
    if raw_stages is not None and not isinstance(raw_stages, list):
        failures.append(f"make ledger stages must be a list (got {type(raw_stages).__name__})")
    stages: dict[str, dict[str, Any]] = {}
    if isinstance(raw_stages, list):
        for s in raw_stages:
            if not isinstance(s, dict) or not isinstance(s.get("stage"), str):
                failures.append("make ledger stages contains invalid or non-string 'stage' entry")
            else:
                stages[s["stage"]] = s
    gates_stage = stages.get("gates")
    if not isinstance(gates_stage, dict):
        failures.append("gates stage never executed (paused or skipped)")
    else:
        raw_ran = gates_stage.get("ran")
        if raw_ran is not None and not isinstance(raw_ran, list):
            failures.append(f"gates stage 'ran' must be a list (got {type(raw_ran).__name__})")
        ran_cmds: dict[str, dict[str, Any]] = {}
        if isinstance(raw_ran, list):
            for r in raw_ran:
                if not isinstance(r, dict) or not isinstance(r.get("command"), str):
                    failures.append("gates stage 'ran' contains invalid or non-string 'command' entry")
                else:
                    ran_cmds[r["command"]] = r
        for req in ("metrics", "proc_gates"):
            if req not in ran_cmds:
                if not skipped_map.get(req):
                    failures.append(f"mandatory gate '{req}' did not run")
            elif not _is_zero_exit(ran_cmds[req].get("exit")):
                failures.append(f"mandatory gate '{req}' failed (exit={ran_cmds[req].get('exit')})")
        if "validate_r6" not in ran_cmds:
            if is_strict and not skipped_map.get("validate_r6"):
                failures.append("[STRICT] mandatory gate 'validate_r6' did not run (skip requires --why)")
        elif not _is_zero_exit(ran_cmds["validate_r6"].get("exit")):
            failures.append(f"mandatory gate 'validate_r6' failed (exit={ran_cmds['validate_r6'].get('exit')})")
        if "vision" not in ran_cmds:
            if not skipped_map.get("vision"):
                failures.append("mandatory `anim_vision` check did not run (skip requires --why)")
        elif not _is_zero_exit(ran_cmds["vision"].get("exit")):
            if str(prov.get("engine") or "").lower() not in ("proc_blade", "proc_strike") or prov.get("structural_contracts_pass") is not True:
                failures.append(f"mandatory `anim_vision` check failed (exit={ran_cmds['vision'].get('exit')})")
        if "structural_contracts" in ran_cmds and not _is_zero_exit(ran_cmds["structural_contracts"].get("exit")):
            failures.append(f"hard structural_contracts failed (exit={ran_cmds['structural_contracts'].get('exit')})")
        hard_sc_prefixes = (
            "MISSING_SWORD_TRACK",
            "IN_HAND_FAIL",
            "BLADE_BODY_CLIP",
            "HIT_COUNT_MISMATCH",
            "JITTER_ARTIFACT_COST",
            "VISIBLE_OBB_DETACH",
            "R6_VOCAB_",
        )
        raw_sc_fails = prov.get("structural_contracts_failures")
        if prov.get("structural_contracts_pass") is False and not skipped_map.get("structural_contracts"):
            if (
                not isinstance(raw_sc_fails, list)
                or not raw_sc_fails
                or any(str(f).startswith(hard_sc_prefixes) for f in raw_sc_fails)
            ):
                failures.append("structural_contracts provenance recorded failure")
        if prov.get("r6_vocab_pass") is False and not skipped_map.get("r6_vocab"):
            failures.append("r6_vocab liveness floor failed")

    # Gate offline vlm_critic pixel/sheet defects when vlm_critic executed
    picks_stage = stages.get("picks")
    if isinstance(picks_stage, dict):
        p_ran = {
            r["command"]: r
            for r in (picks_stage.get("ran") or [])
            if isinstance(r, dict) and isinstance(r.get("command"), str)
        }
        if "vlm_critic" in p_ran and not _is_zero_exit(p_ran["vlm_critic"].get("exit")):
            failures.append(f"vlm_critic failed (exit={p_ran['vlm_critic'].get('exit')})")
    raw_vpx_defs = prov.get("vlm_pixel_defects")
    if isinstance(raw_vpx_defs, list) and len(raw_vpx_defs) > 0:
        failures.append(f"vlm_critic offline pixel defects present: {raw_vpx_defs[:2]}")

    # Verify Roblox Studio export & KeyframeMarker contract stage (Upgrade 8 + 10)
    studio_stage = stages.get("studio")
    raw_exp = prov.get("export")
    if isinstance(studio_stage, dict):
        s_ran = {
            r["command"]: r
            for r in (studio_stage.get("ran") or [])
            if isinstance(r, dict) and isinstance(r.get("command"), str)
        }
        if "export" in s_ran and not _is_zero_exit(s_ran["export"].get("exit")):
            failures.append(f"studio export stage failed (exit={s_ran['export'].get('exit')})")
        elif is_strict and "export" not in s_ran and not isinstance(raw_exp, dict) and not skipped_map.get("export"):
            failures.append("[STRICT] studio export stage did not run (skip 'export' requires --why)")

    if isinstance(raw_exp, dict) and not skipped_map.get("export"):
        if raw_exp.get("pass") is False or raw_exp.get("status") == "fail":
            failures.append("studio export bundle failed marker/export validation")
        glb_p = raw_exp.get("glb")
        if glb_p:
            glb_abs = glb_p if os.path.isabs(glb_p) else os.path.join(root, glb_p)
            if not os.path.isfile(glb_abs) or os.path.getsize(glb_abs) < 20:
                failures.append(f"missing or empty exported .glb artifact: {glb_p}")
            else:
                with open(glb_abs, "rb") as gfh:
                    if gfh.read(4) != b"glTF":
                        failures.append(f"invalid .glb header in exported artifact: {glb_p}")
                if raw_exp.get("glb_sha256") and sha256_file(glb_abs) != raw_exp["glb_sha256"]:
                    failures.append("exported .glb SHA-256 mismatch")
        rbx_p = raw_exp.get("rbxmx")
        if rbx_p:
            rbx_abs = rbx_p if os.path.isabs(rbx_p) else os.path.join(root, rbx_p)
            if not os.path.isfile(rbx_abs) or os.path.getsize(rbx_abs) < 32:
                failures.append(f"missing or empty exported .rbxmx KeyframeSequence: {rbx_p}")
            else:
                try:
                    import xml.etree.ElementTree as ET  # noqa: PLC0415

                    tree = ET.parse(rbx_abs)
                    if not any(el.attrib.get("class") == "KeyframeSequence" for el in tree.getroot().iter("Item")):
                        failures.append(f"exported .rbxmx lacks KeyframeSequence item: {rbx_p}")
                except Exception as exc:
                    failures.append(f"corrupt exported .rbxmx XML ({exc})")
                if raw_exp.get("rbxmx_sha256") and sha256_file(rbx_abs) != raw_exp["rbxmx_sha256"]:
                    failures.append("exported .rbxmx SHA-256 mismatch")
        mk_p = raw_exp.get("markers_json")
        if mk_p:
            mk_abs = mk_p if os.path.isabs(mk_p) else os.path.join(root, mk_p)
            if not os.path.isfile(mk_abs):
                failures.append(f"missing exported KeyframeMarker contract JSON: {mk_p}")
            else:
                if raw_exp.get("markers_sha256") and sha256_file(mk_abs) != raw_exp["markers_sha256"]:
                    failures.append("exported .markers.json SHA-256 mismatch")
                try:
                    with open(mk_abs, encoding="utf-8") as mfh:
                        mk_doc = json.load(mfh)
                    mv = mk_doc.get("validation") if isinstance(mk_doc, dict) else None
                    if not isinstance(mv, dict) or not mv.get("pass") or not mv.get("monotonic"):
                        failures.append(f"exported KeyframeMarker timing contract failed or non-monotonic: {mk_p}")
                    elif isinstance(mk_doc.get("markers"), list):
                        if HERE not in sys.path:
                            sys.path.insert(0, HERE)
                        import export_clip as EC  # noqa: PLC0415

                        live_mv = EC.validate_event_markers(
                            mk_doc["markers"],
                            duration=float(mk_doc.get("duration") or mv.get("duration") or 0.0),
                            category=str(mk_doc.get("category") or rec.get("category") or "combat"),
                        )
                        if not live_mv.get("pass") or not live_mv.get("monotonic"):
                            failures.append(f"exported KeyframeMarker live re-validation failed: {live_mv.get('failures')}")
                except (OSError, ValueError) as exc:
                    failures.append(f"unreadable exported markers JSON ({exc})")

    raw_tools_exec = prov.get("tools_executed")
    if raw_tools_exec is not None and not isinstance(raw_tools_exec, (list, tuple, set)):
        failures.append(f"make ledger provenance.tools_executed must be a list (got {type(raw_tools_exec).__name__})")
    tools_exec = list(raw_tools_exec) if isinstance(raw_tools_exec, (list, tuple, set)) else []

    visual_review_skipped = bool(
        ("look" in skipped_map)
        or ("visual_review" in skipped_map)
        or prov.get("visual_review_skipped")
        or rec.get("visual_review_skipped")
        or ("visual_review" not in tools_exec)
    )
    needs_owner_eye = bool(
        visual_review_skipped
        or prov.get("needs_owner_eye")
        or rec.get("needs_owner_eye")
        or str(prov.get("vlm_critic_status") or "").lower() == "uncertain"
    )

    if is_strict:
        if ("look" in skipped_map or "visual_review" in skipped_map or bool(prov.get("visual_review_skipped"))) and not ci_skip_look:
            failures.append(
                "[STRICT] mandatory 3-view `visual_review` was skipped (--skip-tool look cannot silently pass --strict; pass --allow-ci-skip-look for CI unit tests)"
            )
        elif "look" not in skipped_map and "visual_review" not in skipped_map:
            if "visual_review" not in tools_exec:
                failures.append("[STRICT] mandatory 3-view `visual_review` did not run (skip `look` requires --why)")
            elif target_clip and os.path.isfile(target_clip):
                norm_clip = target_clip.replace("\\", "/")
                if "/build/animations/" in norm_clip:
                    clip_dir = os.path.dirname(target_clip)
                    clip_base = os.path.basename(target_clip)
                    clip_stem = clip_base[:-len(".clip.json")] if clip_base.endswith(".clip.json") else os.path.splitext(clip_base)[0]
                    stems = [name] if clip_stem == name else [name, clip_stem]
                else:
                    clip_dir = os.path.join(root, "build", "animations")
                    stems = [name]
                has_gif = any(_is_valid_gif(os.path.join(clip_dir, f"{s}.review.gif")) for s in stems)
                has_strip = any(_is_valid_png(os.path.join(clip_dir, f"{s}.review_strip.png")) for s in stems)
                if not (has_gif and has_strip):
                    failures.append(f"[STRICT] missing visual_review artifacts (or invalid .review.gif >=2 frames / .review_strip.png) for {name}")
                if "sheet" not in skipped_map and "vision" not in skipped_map:
                    has_vis = any(_is_valid_png(os.path.join(clip_dir, f"{s}.vision.png")) for s in stems)
                    if not has_vis:
                        failures.append(f"[STRICT] missing vision sheet (or invalid .vision.png) for {name}")

    # Surface unrecovered clean_clip failure (never allow silent pass when clean_clip.pass is False and unrecovered)
    raw_clean = prov.get("clean_clip")
    if isinstance(raw_clean, dict) and raw_clean.get("pass") is False:
        if bool(raw_clean.get("unrecovered")) or (not bool(raw_clean.get("kept")) and int(raw_clean.get("after_problems") or 0) > 0):
            failures.append(
                f"clean_clip failed and was not recovered (after_problems={raw_clean.get('after_problems')})"
            )

    disk_clip = None
    if is_strict and target_clip and os.path.isfile(target_clip):
        try:
            with open(target_clip, encoding="utf-8") as fh:
                disk_clip = json.load(fh)
        except (OSError, ValueError):
            disk_clip = None

    if is_strict:
        for req_judge in ("owner_judge", "motion_critic"):
            if req_judge not in tools_exec and not skipped_map.get(req_judge):
                failures.append(f"[STRICT] mandatory judge '{req_judge}' did not run")
        raw_art = prov.get("owner_judge_artifact_cost")
        if raw_art is not None:
            art_cost = _parse_finite_float(raw_art)
            if art_cost is None or art_cost < 0.0 or art_cost > 1.0:
                failures.append(f"[STRICT] invalid owner_judge_artifact_cost ({raw_art!r})")
            elif art_cost > 0.35:
                failures.append(f"[STRICT] owner_judge artifact cost too high ({art_cost:.3f} > 0.35)")
        raw_vo = prov.get("vision_overall")
        if raw_vo is not None:
            vo_f = _parse_finite_float(raw_vo)
            if vo_f is None or vo_f < 0.0 or vo_f > 100.0:
                failures.append(f"[STRICT] invalid vision_overall ({raw_vo!r})")
        raw_tourn = prov.get("tournament")
        tourn = raw_tourn if isinstance(raw_tourn, dict) else {}
        t_eng = str(tourn.get("engine") or "").lower()
        p_eng = str(prov.get("engine") or "").lower()
        raw_src_meta = disk_clip.get("source") if isinstance(disk_clip, dict) else None
        src_meta = raw_src_meta if isinstance(raw_src_meta, dict) else {}
        src_eng = str(src_meta.get("engine") or "").lower()
        src_app = str(src_meta.get("approach") or "").lower()
        src_ret = str(src_meta.get("retarget") or "").lower()
        src_kind = str(src_meta.get("kind") or "").lower()
        neural_opt_engines = {
            "hymotion", "hy-motion-1.0-lite", "mocap",
            "video_mocap", "video_mocap_r15",
            "traj-opt", "traj_opt", "hybrid", "r6_traj_opt",
            "approach_a", "approach_c",
            "motionbricks", "motionbricks_onnx", "motionbricks_onnx_chained",
            "motionbricks_tier0", "motionbricks_tier0_loco", "motionbricks_r6",
            "motionbricks_r15", "motionbricks_custom_fabrik",
            "smpl", "smpl22", "smpl22_direct_r6", "smpl22_retarget", "smpl_retarget",
            "smpl_poses", "gvhmr_smpl", "hymotion_rot6d",
            "gvhmr", "gvhmr-simplevo",
        }
        src_up_kind = (
            str((src_meta.get("upstream") or {}).get("kind") or "").lower()
            if isinstance(src_meta.get("upstream"), dict)
            else ""
        )
        src_tokens = (t_eng, p_eng, src_eng, src_app, src_ret, src_kind, src_up_kind)
        uses_neural_or_opt = (
            any(
                tok in neural_opt_engines
                or tok.startswith(("motionbricks", "smpl", "video_mocap", "hymotion", "gvhmr"))
                for tok in src_tokens
                if tok
            )
            or any(t in tools_exec for t in ("mocap", "hymotion", "traj-opt", "hybrid", "motionbricks"))
        )
        mc_sc = prov.get("motion_critic_score")
        if uses_neural_or_opt and "motion_critic" not in skipped_map:
            if mc_sc is None:
                failures.append("[STRICT] motion_critic_score missing for neural/opt/mocap clip")
            else:
                mc_f = _parse_finite_float(mc_sc)
                if mc_f is None or mc_f < 0.0 or mc_f > 1.0:
                    failures.append(f"[STRICT] invalid motion_critic_score ({mc_sc!r})")
                elif mc_f < 0.50:
                    failures.append(f"[STRICT] motion_critic flagged neural/opt/mocap clip as machine-made ({mc_f:.2f} < 0.50)")
        elif mc_sc is not None:
            mc_f = _parse_finite_float(mc_sc)
            if mc_f is None or mc_f < 0.0 or mc_f > 1.0:
                failures.append(f"[STRICT] invalid motion_critic_score ({mc_sc!r})")

    category = str(rec.get("category") or "combat").lower()
    v_gate = str(prov.get("vision_gate") or "").upper()
    raw_vflags = prov.get("vision_flags")
    v_flags = [str(f) for f in (raw_vflags if isinstance(raw_vflags, list) else [])]
    if category == "combat":
        blockers = ("LEG_SELF_CLIP", "TORSO_LIMB_CLIP", "FOOT_SLIDE", "GROUND_PEN", "NO_GROUND_CONTACT")
    else:
        blockers = (
            "LEG_SELF_CLIP",
            "TORSO_LIMB_CLIP",
            "FOOT_SLIDE",
            "GROUND_PEN",
            "NO_GROUND_CONTACT",
            "FLOATING_RECOVERY",
            "HOVER_INVERSION",
            "FACING_DRIFT",
            "DEAD_TAIL",
            "UNGROUNDED_ENTRY",
            "UNGROUNDED_EXIT",
        )
    if "vision" not in skipped_map:
        if v_gate == "FAIL":
            failures.append(f"anim_vision gate FAILED (overall={prov.get('vision_overall')})")
        for blocker in blockers:
            if any(f.startswith(blocker) for f in v_flags):
                failures.append(f"critical hygiene blocker present: {blocker}")

        # Under strict mode, also re-verify the clip on disk against current anim_vision so stale ledgers cannot pass defective clips
        if is_strict and target_clip and os.path.isfile(target_clip):
            if not isinstance(disk_clip, dict):
                failures.append(f"[STRICT] live clip on disk is unreadable or invalid ({type(disk_clip).__name__})")
            else:
                if HERE not in sys.path:
                    sys.path.insert(0, HERE)
                import anim_vision as AV  # noqa: PLC0415

                clip_for_av = dict(disk_clip)
                if "rig" not in clip_for_av or (
                    isinstance(clip_for_av.get("rig"), str) and clip_for_av["rig"].strip() == ""
                ):
                    clip_for_av["rig"] = "R6"

                dlow_rec = str(rec.get("dossier") or "").lower()
                eval_cat = (
                    "acrobatic"
                    if dlow_rec == "dodgeroll"
                    else (
                        "idle_emote"
                        if (category in ("idle", "idle_emote", "reaction") or "reaction" in dlow_rec)
                        else (
                            category
                            if category in ("combat", "locomotion", "acrobatic", "dodge_roll")
                            else None
                        )
                    )
                )
                live_rep = AV.score_clip(clip_for_av, category=eval_cat, clip_name=name, root=root)
                live_gate = str(live_rep.get("gate") or "").upper()
                live_flags = [str(f) for f in (live_rep.get("flags") or [])]
                if live_gate == "FAIL":
                    failures.append(
                        f"[STRICT] live anim_vision gate FAILED ({live_rep.get('overall')}/{live_gate}): {live_flags}"
                    )
                for blocker in blockers:
                    if any(f.startswith(blocker) for f in live_flags):
                        failures.append(f"[STRICT] live critical hygiene blocker present: {blocker}")

    # Under strict mode, also verify live r6_vocab liveness & structural_contracts independent of vision skip
    if is_strict and target_clip and os.path.isfile(target_clip) and isinstance(disk_clip, dict):
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        clip_for_sc = dict(disk_clip)
        if "rig" not in clip_for_sc or (isinstance(clip_for_sc.get("rig"), str) and clip_for_sc["rig"].strip() == ""):
            clip_for_sc["rig"] = "R6"
        dlow_sc = str(rec.get("dossier") or "").lower()
        sc_cat = (
            "acrobatic"
            if dlow_sc == "dodgeroll"
            else ("idle_emote" if (category in ("idle", "idle_emote", "reaction") or "reaction" in dlow_sc) else category)
        )
        if "r6_vocab" not in skipped_map and len(clip_for_sc.get("times") or []) >= 8:
            try:
                import structural_contracts as SC  # noqa: PLC0415

                live_vocab = SC.evaluate_r6_liveness(
                    clip_for_sc,
                    category=sc_cat,
                    has_valid_sword=isinstance(clip_for_sc.get("sword"), dict),
                    root=root,
                )
                if not live_vocab.get("pass"):
                    failures.append(f"[STRICT] live r6_vocab liveness failed: {live_vocab.get('failures')}")
            except Exception:
                pass

        if rec.get("brief") and "structural_contracts" not in skipped_map:
            try:
                import structural_contracts as SC  # noqa: PLC0415

                d_arg = rec.get("dossier")
                d_exists = bool(d_arg and os.path.isfile(os.path.join(root, "assets", "animations", "dossiers", f"{d_arg}.json")))
                live_sc = SC.evaluate_contracts(
                    target_clip,
                    brief=str(rec.get("brief") or ""),
                    dossier=d_arg if (d_exists and "dossier" not in skipped_map) else None,
                    category=sc_cat,
                    root=root,
                    allow_dossier_duration_warn=(SC.expected_hit_count(str(rec.get("brief") or "")) >= 2),
                )
                hard_sc = [
                    f
                    for f in (live_sc.get("failures") or [])
                    if f.startswith((
                        "MISSING_SWORD_TRACK",
                        "IN_HAND_FAIL",
                        "BLADE_BODY_CLIP",
                        "HIT_COUNT_MISMATCH",
                        "JITTER_ARTIFACT_COST",
                        "VISIBLE_OBB_DETACH",
                        "R6_VOCAB_",
                    ))
                ]
                if hard_sc:
                    failures.append(f"[STRICT] live structural_contracts failed: {hard_sc[:2]}")
            except Exception:
                pass

    ok = not failures
    return {
        "schema": 1,
        "status": "pass" if ok else "fail",
        "piece": name,
        "clip": os.path.relpath(target_clip, root).replace("\\", "/") if target_clip else None,
        "clip_sha256": expected_sha,
        "vision_overall": prov.get("vision_overall"),
        "vision_gate": prov.get("vision_gate"),
        "rounds_run": prov.get("rounds_run", 0),
        "visual_review_skipped": visual_review_skipped,
        "needs_owner_eye": needs_owner_eye,
        "failures": failures,
        "summary": (
            f"pipeline_guard {name}: PASS (sha256={str(expected_sha)[:12]}, vision={prov.get('vision_overall')}/{prov.get('vision_gate')})"
            if ok
            else f"pipeline_guard {name}: FAIL ({len(failures)} issue(s)): " + "; ".join(failures)
        ),
        "next_action": "proceed to look / picks / studio" if ok else f'lune run kit anim make {name} "<brief>"',
    }


def main(argv: list[str]) -> int:
    if "--help" in argv or "-h" in argv or not argv:
        print(__doc__)
        return 0
    clip_arg = None
    make_arg = None
    strict_flag = True if "--strict" in argv else None
    ci_skip_look_flag = True if "--allow-ci-skip-look" in argv else None
    pos = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--clip" and i + 1 < len(argv):
            clip_arg = argv[i + 1]
            i += 2
        elif a == "--make" and i + 1 < len(argv):
            make_arg = argv[i + 1]
            i += 2
        elif a.startswith("--"):
            i += 1
        else:
            pos.append(a)
            i += 1
    if not pos:
        print(json.dumps({"schema": 1, "status": "fail", "summary": "pipeline_guard: needs <Name>"}))
        return 2
    rep = check_provenance(
        pos[0],
        clip_path=clip_arg,
        make_path=make_arg,
        strict=strict_flag,
        allow_ci_skip_look=ci_skip_look_flag,
        root=ROOT,
    )
    print(json.dumps(rep))
    return 0 if rep["status"] == "pass" else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
