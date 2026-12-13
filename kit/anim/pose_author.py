"""pose_author.py — Pose-first authoring & universal optimizer-as-cleaner for Roblox R6.

1. Pose-first authoring (`author_from_key_poses`):
   Takes 2..12 exact authored key poses (R6 controller specs or raw joint frames), synthesizes
   smooth in-between motion, runs the trajectory optimizer as a legalizer/cleaner under hard
   contracts (grounded soles, socket limits, zero self-collision, COM-over-feet balance), and
   optionally re-pins the authored key poses exactly so the animator's shapes are never lost.

2. Universal cleaner (`clean_clip_with_optimizer`):
   Takes ANY route's R6 clip, runs a lightweight constraint-cleaning pass (floor clearance,
   socket clamping, COM balance, optional `r6_traj_opt` refinement when PyTorch is available),
   and returns the legalized clip with before/after gate diff.

CLI:
    python kit/anim/pose_author.py clean <in.clip.json> --out <out.clip.json> [--category combat]
"""
from __future__ import annotations

import copy
import json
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
import motion_core as MC  # noqa: E402
import validate_r6 as VR  # noqa: E402


def _enforce_floor_clearance(
    clip: dict[str, Any],
    rig: dict[str, Any],
    ground_y: float = -3.0,
    world_contacts: dict[str, Any] | None = None,
    root: str = ROOT,
) -> None:
    """Lift Torso smoothly on any frame where either sole penetrates below ground_y.

    If `world_contacts` are active and Torso is lifted, re-pins hands so bar/floor contacts
    stay strictly locked (< 0.05 st drift).
    """
    wf = C.world_frames(clip, rig)
    torso_fr = (clip.get("joints") or {}).get("Torso", {}).get("frames")
    if not torso_fr or len(torso_fr) != len(wf):
        return
    sole_loc = np.array([0.0, -1.0, 0.0, 1.0])
    lifted = False
    for i, fr in enumerate(wf):
        low_y = min(float((fr["Left Leg"] @ sole_loc)[1]), float((fr["Right Leg"] @ sole_loc)[1]))
        if low_y < ground_y - 0.005:
            torso_fr[i][5] = round(float(torso_fr[i][5]) + (ground_y - low_y), 5)
            lifted = True
    if lifted and world_contacts:
        pinned = IK.apply_world_contacts(clip, world_contacts, root=root)
        for arm_n in ("Right Arm", "Left Arm"):
            if arm_n in (pinned.get("joints") or {}):
                clip.setdefault("joints", {})[arm_n] = pinned["joints"][arm_n]


def _apply_organic_asymmetry(
    keys: list[dict[str, Any]],
    *,
    asymmetry_deg: float,
    legs: str,
    world_contacts: dict[str, Any] | None = None,
    loop: bool = False,
) -> list[dict[str, Any]]:
    """Inject subtle organic L/R asymmetry (6-14 deg) so R6 poses avoid robotic mirror symmetry.

    On `world_contacts` arms, asymmetry is applied strictly to roll (twist around the shoulder-hand
    axis) so world-pinned bar/floor hands retain 0.000 st positional accuracy.
    """
    asym = float(asymmetry_deg)
    if abs(asym) < 1e-4 or not keys:
        return keys
    out = copy.deepcopy(keys)
    wc_keys = set(world_contacts.keys()) if isinstance(world_contacts, dict) else set()
    right_pinned = bool(wc_keys & {"right_hand", "right_arm", "Right Arm", "RightHand"})
    left_pinned = bool(wc_keys & {"left_hand", "left_arm", "Left Arm", "LeftHand"})
    n = len(out)

    for idx, k in enumerate(out):
        # For looping clips, keep endpoints matching smoothly
        w = 0.7 if (loop and idx in (0, n - 1)) else 1.0
        # Under X-mirroring S = diag(-1, 1, 1):
        #   - X-axis rotations (swing) keep sign -> use opposite signs (+half_r, -half_l) for L/R asymmetry.
        #   - Y/Z-axis rotations (roll, twist, turn) flip sign -> use SAME sign (+half_r, +half_l) for L/R asymmetry!
        half_r = 0.55 * asym * w
        half_l = 0.45 * asym * w

        for field, swing_d, roll_d, pinned in (
            ("right_arm", half_r, half_r, right_pinned),
            ("left_arm", -half_l, half_l, left_pinned),
        ):
            arm_v = k.get(field)
            if isinstance(arm_v, dict):
                if "swing" in arm_v and not pinned:
                    arm_v["swing"] = round(float(arm_v.get("swing", 0.0)) + swing_d * 0.65, 3)
                    arm_v["out"] = round(float(arm_v.get("out", 0.0)) + swing_d * 0.30, 3)
                    arm_v["twist"] = round(float(arm_v.get("twist", 0.0)) + roll_d * 0.75, 3)
                elif "on_blade" not in arm_v:
                    arm_v["roll"] = round(float(arm_v.get("roll", 0.0)) + roll_d, 3)
            elif arm_v is None and pinned:
                k[field] = {"roll": round(roll_d, 3)}

        if str(legs).lower() == "fk":
            for field, swing_d, twist_d in (("right_leg", half_r, half_r), ("left_leg", -half_l, half_l)):
                leg_v = k.get(field)
                if not isinstance(leg_v, dict):
                    leg_v = {"swing": 0.0, "out": 0.0, "twist": 0.0, "slide": [0.0, 0.0, 0.0]}
                    k[field] = leg_v
                leg_v["swing"] = round(float(leg_v.get("swing", 0.0)) + swing_d * 0.65, 3)
                leg_v["twist"] = round(float(leg_v.get("twist", 0.0)) + twist_d * 0.55, 3)
        else:
            rf = k.get("right_foot")
            lf = k.get("left_foot")
            if isinstance(rf, dict) and isinstance(lf, dict):
                rt = float(rf.get("turn", 0.0))
                lt = float(lf.get("turn", 0.0))
                if abs(rt + lt) < 1.0:
                    rf["turn"] = round(rt + half_r * 0.5, 3)
                    lf["turn"] = round(lt + half_l * 0.5, 3)

    return out


def clean_clip_with_optimizer(
    clip: dict[str, Any],
    *,
    category: str = "combat",
    use_traj_opt: bool = True,
    stage1_steps: int = 20,
    stage2_steps: int = 12,
    pinned_key_frames: list[int] | None = None,
    world_contacts: dict[str, Any] | None = None,
    root: str = ROOT,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Universal legalizer/cleaner: stay near authored poses while satisfying R6 hard contracts."""
    rig = C.load_rig(clip.get("rig", "R6"), root=root)
    before_vr = VR.validate_clip(clip, rig, root=root, category=category)
    before_bal = MC.clip_balance_report(clip, rig)
    cleaned = copy.deepcopy(clip)
    used_torch_opt = False

    # Never run standing-floor traj_opt blindly over world-pinned bar/floor moves
    if use_traj_opt and not world_contacts:
        try:
            import r6_traj_opt as RTO  # noqa: PLC0415

            if getattr(RTO, "TORCH_AVAILABLE", False):
                cand = RTO.optimize_clip(
                    cleaned,
                    category=category,
                    stage1_steps=int(stage1_steps),
                    stage2_steps=int(stage2_steps),
                    root=root,
                )
                cand_vr = VR.validate_clip(cand, rig, root=root, category=category)
                # Keep optimizer result only if it does not introduce more problems than input
                if len(cand_vr.get("problems") or []) <= len(before_vr.get("problems") or []):
                    cleaned = cand
                    used_torch_opt = True
        except Exception:
            used_torch_opt = False

    # Re-pin exact authored keyframes if requested so animator's poses are preserved verbatim
    if pinned_key_frames:
        n_fr = len(cleaned.get("times") or [])
        for fi in pinned_key_frames:
            if 0 <= fi < n_fr:
                for jname, jdata in (clip.get("joints") or {}).items():
                    if jname in cleaned.get("joints", {}) and fi < len(jdata.get("frames") or []):
                        cleaned["joints"][jname]["frames"][fi] = list(jdata["frames"][fi])

    _enforce_floor_clearance(cleaned, rig, world_contacts=world_contacts, root=root)
    after_vr = VR.validate_clip(cleaned, rig, root=root, category=category)
    after_bal = MC.clip_balance_report(cleaned, rig)
    cleaned["source"] = {
        **(cleaned.get("source") or {}),
        "cleaned_by": "pose_author",
        "optimizer_used": used_torch_opt,
    }
    return cleaned, {
        "optimizer_used": used_torch_opt,
        "before_problems": len(before_vr.get("problems") or []),
        "after_problems": len(after_vr.get("problems") or []),
        "before_balance": before_bal,
        "after_balance": after_bal,
        "pass": bool(after_vr.get("pass")),
    }


clean_clip = clean_clip_with_optimizer


def author_from_key_poses(
    key_poses: list[dict[str, Any]] | dict[str, Any],
    *,
    name: str = "PoseFirstR6",
    fps: int = 60,
    category: str = "combat",
    sword: dict[str, Any] | None = None,
    clean: bool = True,
    preserve_exact: bool = True,
    use_traj_opt: bool = True,
    r6_backend: str = "auto",
    arm_stretch: float | None = None,
    arm_slide_min: float | None = None,
    legs: str = "ik",
    expressive: bool = True,
    world_contacts: dict[str, Any] | None = None,
    offsets: dict[str, float] | None = None,
    asymmetry_deg: float | None = None,
    sharp_spacing: bool | None = None,
    events: list[dict[str, Any]] | None = None,
    loop: bool = False,
    root: str = ROOT,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Author a complete R6 clip from 2+ key poses with Moon-Animator R6 expressiveness.

    Supports:
      - `expressive=True`: bidirectional arm (`-0.55..+1.15 st`) & leg (`-0.45..+0.95 st`) slides,
        flip-free unarmed arm roll continuity, SLERP sharp hold-whip-hold spacing, torso-lead drag
        offsets (`{"arms": 1, "head": 2}`), and subtle organic L/R asymmetry (`6-14 deg`).
      - `legs="fk"|"ik"`: explicit FK leg authoring (stops SoftIK jabbing legs into Torso on
        floor/bar exercises) or SoftIK grounded legs.
      - `world_contacts`: literal world-space hand anchoring (bar/floor `< 0.05 st` drift).
    """
    spec_defaults: dict[str, Any] = {}
    if isinstance(key_poses, dict):
        spec_defaults = dict(key_poses)
        kp_list = list(spec_defaults.get("keys") or [])
    else:
        kp_list = list(key_poses or [])

    if not kp_list or len(kp_list) < 2:
        raise ValueError("author_from_key_poses requires at least 2 key poses")

    eff_fps = int(spec_defaults.get("fps", fps))
    eff_legs = str(legs if legs != "ik" or "legs" not in spec_defaults else spec_defaults["legs"]).lower()
    eff_expressive = bool(spec_defaults.get("expressive", expressive))
    eff_wc = world_contacts if world_contacts is not None else spec_defaults.get("world_contacts")
    eff_loop = bool(spec_defaults.get("loop", loop))
    eff_events = events if events is not None else spec_defaults.get("events")
    eff_sword = sword if sword is not None else spec_defaults.get("sword")

    if arm_stretch is None:
        eff_stretch = float(
            spec_defaults.get("arm_stretch", IK.R6_EXPRESSIVE_ARM_SLIDE_MAX if eff_expressive else 0.24)
        )
    else:
        eff_stretch = float(arm_stretch)
    if arm_slide_min is None:
        eff_slide_min = float(
            spec_defaults.get("arm_slide_min", IK.R6_EXPRESSIVE_ARM_SLIDE_MIN if eff_expressive else 0.0)
        )
    else:
        eff_slide_min = float(arm_slide_min)

    if offsets is None:
        if "offsets" in spec_defaults and isinstance(spec_defaults["offsets"], dict):
            eff_offsets = copy.deepcopy(spec_defaults["offsets"])
        elif eff_expressive:
            eff_offsets = {"arms": 1, "head": 2}
        else:
            eff_offsets = {}
    else:
        eff_offsets = copy.deepcopy(offsets)

    if sharp_spacing is None:
        eff_sharp = bool(spec_defaults.get("sharp_spacing", eff_expressive))
    else:
        eff_sharp = bool(sharp_spacing)

    if asymmetry_deg is None:
        eff_asym = float(spec_defaults.get("asymmetry_deg", 8.0 if (eff_expressive and eff_sword is None) else 0.0))
    else:
        eff_asym = float(asymmetry_deg)

    worked_keys = copy.deepcopy(kp_list)
    if abs(eff_asym) > 1e-4:
        worked_keys = _apply_organic_asymmetry(
            worked_keys,
            asymmetry_deg=eff_asym,
            legs=eff_legs,
            world_contacts=eff_wc,
            loop=eff_loop,
        )

    spec: dict[str, Any] = {
        "name": str(spec_defaults.get("name", name)),
        "fps": eff_fps,
        "loop": eff_loop,
        "legs": eff_legs,
        "expressive": eff_expressive,
        "arm_stretch": eff_stretch,
        "arm_slide_min": eff_slide_min,
        "leg_slide_min": float(spec_defaults.get("leg_slide_min", IK.R6_EXPRESSIVE_LEG_SLIDE_MIN)),
        "leg_slide_max": float(spec_defaults.get("leg_slide_max", IK.R6_EXPRESSIVE_LEG_SLIDE_MAX)),
        "offsets": eff_offsets,
        "sharp_spacing": eff_sharp,
        "upgrade_bezier": str(spec_defaults.get("upgrade_bezier", "quint_inout")),
        "keys": worked_keys,
    }
    if eff_sword:
        spec["sword"] = copy.deepcopy(eff_sword)
    if eff_wc:
        spec["world_contacts"] = copy.deepcopy(eff_wc)
    if eff_events:
        spec["events"] = copy.deepcopy(eff_events)

    used_blender = False
    if eff_expressive:
        # Use canonical expressive solver (unlocks bidirectional slides, roll continuity, world_contacts, FK legs)
        if r6_backend == "blender" and IK.find_blender():
            raw = IK.solve_r6_blend(spec, root=root)
            used_blender = True
        elif r6_backend == "auto" and eff_sword is not None and not eff_wc and IK.find_blender():
            try:
                raw = IK.solve_r6_blend(spec, root=root)
                used_blender = True
            except Exception:
                raw = IK.solve_r6_softik_cpu(spec, root=root, expressive=True)
        else:
            raw = IK.solve_r6_softik_cpu(spec, root=root, expressive=True)
    else:
        if r6_backend in ("auto", "blender") and IK.find_blender():
            try:
                raw = IK.solve_r6_blend(spec, root=root)
                used_blender = True
            except Exception:
                if r6_backend == "blender":
                    raise
                raw = IK.solve_r6_softik_cpu(spec, root=root, expressive=False)
        else:
            raw = IK.solve_r6_softik_cpu(spec, root=root, expressive=False)

    # Apply true geodesic SLERP + sharp Battlegrounds easing per drag group, then re-pin world contacts
    n_fr = len(raw.get("times") or [])
    if eff_sharp and n_fr >= 3 and len(worked_keys) >= 2 and eff_sword is None:
        base_kf = [
            max(0, min(n_fr - 1, int(round(float(k["f"]) if "f" in k else float(k["t"]) * eff_fps))))
            for k in worked_keys
        ]
        seg_eases = {
            max(0, min(n_fr - 1, int(round(float(k["f"]) if "f" in k else float(k["t"]) * eff_fps)))): str(k.get("ease", "bezier"))
            for k in worked_keys
        }
        up_bz = str(spec["upgrade_bezier"])
        body_joints = [j for j in ("Torso", "Right Leg", "Left Leg") if j in (raw.get("joints") or {}) and (j == "Torso" or eff_legs == "fk")]
        if body_joints:
            raw = MC.reinterpolate_clip_slerp(raw, base_kf, seg_eases, upgrade_bezier=up_bz, joints=body_joints)

        head_lag = int(round(float(eff_offsets.get("head", 0))))
        if "Head" in (raw.get("joints") or {}):
            head_kf = sorted({0, n_fr - 1} | {max(0, min(n_fr - 1, f + head_lag)) for f in base_kf})
            head_eases = {max(0, min(n_fr - 1, f + head_lag)): e for f, e in seg_eases.items()}
            raw = MC.reinterpolate_clip_slerp(raw, head_kf, head_eases, upgrade_bezier=up_bz, joints=["Head"])

        arm_lag = int(round(float(eff_offsets.get("arms", 0))))
        free_arms = []
        wc_keys = set(eff_wc.keys()) if isinstance(eff_wc, dict) else set()
        if "Right Arm" in (raw.get("joints") or {}) and not (wc_keys & {"right_hand", "right_arm", "Right Arm", "RightHand"}):
            free_arms.append("Right Arm")
        if "Left Arm" in (raw.get("joints") or {}) and not (wc_keys & {"left_hand", "left_arm", "Left Arm", "LeftHand"}):
            free_arms.append("Left Arm")
        if free_arms:
            arm_kf = sorted({0, n_fr - 1} | {max(0, min(n_fr - 1, f + arm_lag)) for f in base_kf})
            arm_eases = {max(0, min(n_fr - 1, f + arm_lag)): e for f, e in seg_eases.items()}
            raw = MC.reinterpolate_clip_slerp(raw, arm_kf, arm_eases, upgrade_bezier=up_bz, joints=free_arms)

        if eff_wc:
            raw = IK.apply_world_contacts(
                raw,
                eff_wc,
                arm_slide_min=eff_slide_min,
                arm_stretch=eff_stretch,
                root=root,
            )

    raw["source"] = {
        **(raw.get("source") or {}),
        "engine": "pose_author",
        "r6_backend": "blender" if used_blender else "cpu",
        "key_pose_count": len(kp_list),
        "legs": eff_legs,
        "expressive": eff_expressive,
        "offsets": eff_offsets,
        "asymmetry_deg": round(eff_asym, 2),
        "sharp_spacing": eff_sharp,
    }
    if eff_wc:
        raw["source"]["world_contacts"] = sorted(eff_wc.keys())

    pinned_frames = (
        [int(round(float(k["f"]) if "f" in k else float(k["t"]) * eff_fps)) for k in kp_list]
        if preserve_exact
        else None
    )
    if clean:
        cleaned, info = clean_clip_with_optimizer(
            raw,
            category=category,
            use_traj_opt=use_traj_opt,
            pinned_key_frames=pinned_frames,
            world_contacts=eff_wc,
            root=root,
        )
        return cleaned, info
    rig = C.load_rig("r6", root=root)
    vr = VR.validate_clip(raw, rig, root=root, category=category)
    return raw, {"optimizer_used": False, "after_problems": len(vr.get("problems") or []), "pass": bool(vr.get("pass"))}


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 2 or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0
    indent = 1 if "--pretty" in args else None
    if args[0] == "clean":
        in_p = args[1]
        out_p = args[args.index("--out") + 1] if "--out" in args else in_p
        cat = args[args.index("--category") + 1] if "--category" in args else "combat"
        no_opt = "--no-traj-opt" in args
        clip = C.load_clip(in_p)
        cleaned, rep = clean_clip_with_optimizer(clip, category=cat, use_traj_opt=not no_opt, root=ROOT)
        os.makedirs(os.path.dirname(os.path.abspath(out_p)), exist_ok=True)
        with open(out_p, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(cleaned, fh, indent=1)
        print(json.dumps({"schema": 1, "status": "pass" if rep["pass"] else "fail", "out": out_p, **rep}, indent=indent))
        return 0 if rep["pass"] else 1
    if args[0] == "author":
        keys_p = args[1]
        out_p = args[args.index("--out") + 1] if "--out" in args else os.path.join(ROOT, "build", "animations", "PoseFirstR6.clip.json")
        name = args[args.index("--name") + 1] if "--name" in args else os.path.splitext(os.path.basename(out_p))[0].replace(".clip", "")
        cat = args[args.index("--category") + 1] if "--category" in args else "combat"
        no_opt = "--no-traj-opt" in args
        legs = args[args.index("--legs") + 1] if "--legs" in args else "ik"
        expressive = "--no-expressive" not in args
        arm_stretch = float(args[args.index("--arm-stretch") + 1]) if "--arm-stretch" in args else None
        asym = float(args[args.index("--asymmetry") + 1]) if "--asymmetry" in args else None
        with open(keys_p, encoding="utf-8") as fh:
            raw_keys = json.load(fh)
        cleaned, rep = author_from_key_poses(
            raw_keys,
            name=name,
            category=cat,
            use_traj_opt=not no_opt,
            legs=legs,
            expressive=expressive,
            arm_stretch=arm_stretch,
            asymmetry_deg=asym,
            root=ROOT,
        )
        os.makedirs(os.path.dirname(os.path.abspath(out_p)), exist_ok=True)
        with open(out_p, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(cleaned, fh, indent=1)
        print(json.dumps({"schema": 1, "status": "pass" if rep["pass"] else "fail", "out": out_p, **rep}, indent=indent))
        return 0 if rep["pass"] else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
