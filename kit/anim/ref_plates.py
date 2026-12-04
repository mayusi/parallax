"""ref_plates.py — Dual-view (Side Profile + Rear-3/4 Player Camera) key-pose reference plates
and Video-to-Dossier extractor wrapping `footage_measure.py`.

Renders crisp side-by-side anatomical coaching diagrams (`SIDE PROFILE` + `PLAYER REAR 3/4`)
with measured angle/timing annotations from each dossier's `phases[]` into
`assets/animations/references/<dossier>/<phase>.png`, OR extracts real video stills + phase
timings via `--from-video <mp4_or_landmarks.json>` so `pose_sheet.png` displays real footage
beside the animation. Never copies loved clip poses verbatim.

CLI:
    python kit/anim/ref_plates.py sword_slash_set fast_lean_sprint [--view dual|side]
    python kit/anim/ref_plates.py --from-video <video.mp4|landmarks.json> --dossier <name>
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
from typing import Any

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))


# Purely schematic coaching angles (degrees in side profile facing right +X, up -Y on canvas)
SCHEMATICS: dict[str, dict[str, dict[str, Any]]] = {
    "sword_slash_set": {
        "guard": {"lean": 8, "drop": 0.10, "r_leg": 18, "l_leg": -18, "arm": 48, "blade": -25, "cue": "Chudan-no-kamae: staggered stance, tsuka 0.52 st grip"},
        "thought": {"lean": 10, "drop": 0.14, "r_leg": 20, "l_leg": -18, "arm": 42, "blade": -22, "cue": "Head locks target 3f ahead of torso coil"},
        "windup": {"lean": -12, "drop": 0.25, "r_leg": 32, "l_leg": -22, "arm": 145, "blade": 115, "cue": "Deep hip coil + lead foot lifts 0.30 st arc, blade high"},
        "launch": {"lean": 14, "drop": 0.35, "r_leg": 36, "l_leg": -28, "arm": 105, "blade": 68, "cue": "Torso snaps 2f ahead of arms as lead foot drives down"},
        "contact": {"lean": 22, "drop": 0.45, "r_leg": 34, "l_leg": -34, "arm": 28, "blade": -12, "cue": "HIT: lead foot planted, blade tip at peak velocity ahead"},
        "through": {"lean": 26, "drop": 0.48, "r_leg": 36, "l_leg": -38, "arm": -38, "blade": -65, "cue": "Committed follow-through (+0.6 st forward hilt clearance)"},
        "hold": {"lean": 22, "drop": 0.42, "r_leg": 32, "l_leg": -34, "arm": -32, "blade": -55, "cue": "Moving zanshin hold: readable silhouette, rear foot pivoted 69%"},
        "settle": {"lean": 10, "drop": 0.16, "r_leg": 18, "l_leg": -18, "arm": 44, "blade": -24, "cue": "Single-foot recovery back to poised chudan guard"},
    },
    "fast_lean_sprint": {
        "contact": {"lean": 27, "drop": 0.16, "r_leg": 58, "l_leg": -60, "arm": 65, "arm2": -45, "cue": "Lead strike +58..62 deg; cross-chest arm drive + natural forward gaze"},
        "down": {"lean": 28, "drop": 0.22, "r_leg": 14, "l_leg": -44, "arm": 26, "arm2": -22, "cue": "Pelvis absorbs cleanly; rear leg flush under pelvis, zero poke-through"},
        "passing": {"lean": 27, "drop": 0.17, "r_leg": -28, "l_leg": 40, "arm": -26, "arm2": 48, "cue": "High-knee up-forward R6 tuck (+0.30Y/-0.34Z); crisp +-15 deg torso twist"},
        "flight_mirror": {"lean": 26, "drop": 0.08, "r_leg": -62, "l_leg": 58, "arm": -45, "arm2": 65, "cue": "Mirrored airborne drive; cross-chest fist punch + seamless loop closure"},
    },
    "dodgeroll": {
        "dive_coil": {"lean": 58, "drop": 0.85, "r_leg": -25, "l_leg": -48, "arm": 82, "arm2": 60, "cue": "Diagonal shoulder dive & chin tuck; trailing leg drives forward"},
        "inverted_tuck_roll": {"lean": 165, "drop": 1.65, "r_leg": 35, "l_leg": 15, "arm": -30, "arm2": -45, "cue": "Tight inverted ground ball tuck on -3.0 floor (zero floating/splay)"},
        "recovery_stance": {"lean": 10, "drop": 0.15, "r_leg": 16, "l_leg": -16, "arm": 38, "arm2": -14, "cue": "Stepping-arc quintic settle onto grounded combat guard facing -Z"},
    },
    "acro_flips": {
        "ready": {"lean": 6, "drop": 0.08, "r_leg": 10, "l_leg": -10, "arm": 22, "arm2": 18, "cue": "Balanced athletic ready stance facing -Z with grounded soles"},
        "crouch": {"lean": 28, "drop": 0.55, "r_leg": 22, "l_leg": -20, "arm": -48, "arm2": -45, "cue": "Deep counter-movement crouch; arms swing back to load takeoff"},
        "takeoff": {"lean": -12, "drop": 0.0, "r_leg": -18, "l_leg": -22, "arm": 152, "arm2": 148, "cue": "Explosive upward drive; arms punch tall overhead lifting CoM"},
        "tuck_apex": {"lean": 168, "drop": 0.20, "r_leg": 45, "l_leg": 40, "arm": 35, "arm2": 30, "cue": "Compact airborne inverted tuck at apex; tight limbs, zero starfish splay"},
        "spot_open": {"lean": 36, "drop": 0.15, "r_leg": 28, "l_leg": 16, "arm": 65, "arm2": 55, "cue": "Un-tuck and spot landing; legs reach down toward -3.0 floor"},
        "land_squash": {"lean": 24, "drop": 0.50, "r_leg": 18, "l_leg": -14, "arm": 44, "arm2": 36, "cue": "Cushioned two-foot landing absorption on floor; zero ground pen"},
        "settle": {"lean": 8, "drop": 0.10, "r_leg": 12, "l_leg": -12, "arm": 24, "arm2": 20, "cue": "Clean upright athletic settle facing -Z with planted feet"},
    },
    "boxing_set": {
        "idle_weave": {"lean": 12, "drop": 0.18, "r_leg": -18, "l_leg": 18, "arm": 62, "arm2": 72, "cue": "Compact high boxing guard; chin tucked, fists protecting jaw"},
        "stalk_gait": {"lean": 16, "drop": 0.22, "r_leg": -22, "l_leg": 24, "arm": 66, "arm2": 76, "cue": "Forward boxing stalk step; elbows tight to ribs, eyes locked forward"},
        "jab_cross_open": {"lean": 20, "drop": 0.24, "r_leg": -26, "l_leg": 28, "arm": 92, "arm2": 58, "cue": "Snappy hip-driven jab/cross extension; rear guard hand stays high"},
        "slip_counter_combo": {"lean": 26, "drop": 0.34, "r_leg": -24, "l_leg": 26, "arm": 84, "arm2": 42, "yaw": 28, "cue": "Torso slips off centerline then whips counter hook from hip pivot"},
        "flurry_and_ko": {"lean": 28, "drop": 0.36, "r_leg": -30, "l_leg": 32, "arm": 98, "arm2": -22, "yaw": 36, "cue": "Committed finishing punch through target; grounded base and follow-through"},
    },
    "head_hook_reaction": {
        "stance": {"lean": 8, "drop": 0.12, "r_leg": -16, "l_leg": 16, "arm": 42, "arm2": 46, "cue": "Balanced combat stance before impact arrives"},
        "snap": {"lean": -16, "drop": 0.16, "r_leg": -18, "l_leg": 20, "arm": 28, "arm2": 55, "yaw": -34, "cue": "Sharp head/upper-torso whip away from hook impact; feet hold anchor"},
        "recoil": {"lean": -22, "drop": 0.28, "r_leg": -24, "l_leg": 28, "arm": 14, "arm2": 64, "yaw": -42, "cue": "Weight shifts onto rear heel absorbing impulse without losing balance"},
        "recover": {"lean": 10, "drop": 0.14, "r_leg": -16, "l_leg": 16, "arm": 44, "arm2": 48, "yaw": -6, "cue": "Regain eye-line and squared guard back toward threat"},
    },
    "idle_emote": {
        "stance_settle": {"lean": 4, "drop": 0.06, "r_leg": 10, "l_leg": -10, "arm": 14, "arm2": 12, "cue": "Grounded relaxed athletic stance; gentle breathing chest lift"},
        "weight_shift_raise": {"lean": 8, "drop": 0.10, "r_leg": 14, "l_leg": -12, "arm": 68, "arm2": 18, "yaw": 10, "cue": "Natural weight transfer onto lead hip as gesture arm lifts smoothly"},
        "gesture_apex_hold": {"lean": 6, "drop": 0.08, "r_leg": 14, "l_leg": -12, "arm": 115, "arm2": 22, "yaw": 12, "cue": "Readable expressive gesture apex with subtle alive hold (never frozen)"},
        "return_to_idle": {"lean": 4, "drop": 0.06, "r_leg": 10, "l_leg": -10, "arm": 16, "arm2": 14, "cue": "Smooth overlapping return to balanced grounded idle stance"},
    },
    "katana_kesa": {
        "kamae": {"lean": 8, "drop": 0.12, "r_leg": 18, "l_leg": -18, "arm": 48, "blade": -22, "cue": "Chudan-no-kamae guard; two-hand tsuka grip aimed toward opponent"},
        "furikaburi": {"lean": -12, "drop": 0.24, "r_leg": 30, "l_leg": -22, "arm": 146, "blade": 118, "cue": "High diagonal raise above right shoulder; deep hip coil and step"},
        "cut": {"lean": 24, "drop": 0.45, "r_leg": 36, "l_leg": -36, "arm": 24, "blade": -20, "cue": "Diagonal kesa cut through target; lead foot planted ahead of blade peak"},
        "zanshin": {"lean": 18, "drop": 0.34, "r_leg": 28, "l_leg": -28, "arm": -30, "blade": -52, "cue": "Committed follow-through hold with poised awareness and clean recovery"},
    },
    "roundhouse_kick": {
        "guard": {"lean": 8, "drop": 0.12, "r_leg": -16, "l_leg": 18, "arm": 56, "arm2": 62, "cue": "High martial guard; staggered feet ready to pivot"},
        "preparation": {"lean": -6, "drop": 0.18, "r_leg": -10, "l_leg": 22, "arm": 52, "arm2": 66, "yaw": -28, "cue": "Support foot opens & pivots; hips turn over as kicking knee chambers"},
        "swing (chamber + extension)": {"lean": -18, "drop": 0.14, "r_leg": 64, "l_leg": 6, "arm": 38, "arm2": 72, "yaw": -52, "cue": "Torso leans counter-balance while kicking hip whips through arc"},
        "contact": {"lean": -24, "drop": 0.12, "r_leg": 96, "l_leg": 4, "arm": -18, "arm2": 68, "yaw": -62, "cue": "Full high roundhouse extension on target; support sole stays planted"},
        "follow-through": {"lean": -16, "drop": 0.16, "r_leg": 72, "l_leg": 8, "arm": -24, "arm2": 60, "yaw": -46, "cue": "Controlled kick arc follow-through past centerline without over-spin"},
        "recoil": {"lean": -4, "drop": 0.18, "r_leg": 26, "l_leg": 12, "arm": 40, "arm2": 62, "yaw": -22, "cue": "Snap leg back into tight chamber before setting foot down"},
        "settle": {"lean": 8, "drop": 0.12, "r_leg": -16, "l_leg": 18, "arm": 56, "arm2": 62, "cue": "Grounded return to balanced fighting guard facing -Z"},
    },
}


def _draw_rear3q_panel(
    draw: ImageDraw.ImageDraw,
    x_off: int,
    pw: int,
    h: int,
    floor_y: int,
    spec: dict[str, Any],
    font_s: Any,
) -> None:
    """Draw the Rear-3/4 Player Camera coaching view showing torso twist, stance width, and swing arc."""
    draw.line([(x_off, 58), (x_off, h - 76)], fill=(58, 66, 82), width=2)
    draw.text((x_off + 16, 66), "PLAYER CAMERA (REAR 3/4)", fill=(165, 220, 255), font=font_s)

    # Perspective ground grid receding toward target (-Z up-right in rear 3/4)
    draw.line([(x_off + 24, floor_y), (x_off + pw - 24, floor_y)], fill=(110, 120, 138), width=3)
    cx = x_off + pw // 2
    vanish_x, vanish_y = cx + 40, floor_y - 175
    for dx in (-150, -75, 0, 75, 150):
        draw.line([(cx + dx, floor_y), (vanish_x + dx // 4, vanish_y)], fill=(36, 42, 54), width=1)

    drop = float(spec.get("drop", 0.15))
    lean = float(spec.get("lean", 10.0))
    # Estimate yaw twist from leg spread + arm angle for clear player-camera silhouette coaching
    r_leg_d = float(spec.get("r_leg", 16.0))
    l_leg_d = float(spec.get("l_leg", -16.0))
    yaw_hint = float(spec.get("yaw", (r_leg_d + l_leg_d) * 0.4 + (float(spec.get("arm", 30.0)) - 40.0) * 0.25))
    yaw_r = math.radians(max(-65.0, min(65.0, yaw_hint)))

    pelvis_y = floor_y - 128 + int(drop * 55)
    sh_y = pelvis_y - 102 + int(max(0.0, lean) * 0.45)
    sh_half = max(24, int(round(44 * math.cos(yaw_r * 0.65))))
    hip_half = 26

    # Target reticle ahead of player
    draw.ellipse([vanish_x - 10, vanish_y - 10, vanish_x + 10, vanish_y + 10], outline=(255, 120, 95), width=2)
    draw.line([(vanish_x - 15, vanish_y), (vanish_x + 15, vanish_y)], fill=(255, 120, 95), width=1)
    draw.line([(vanish_x, vanish_y - 15), (vanish_x, vanish_y + 15)], fill=(255, 120, 95), width=1)

    # Legs (staggered width + depth in rear-3/4 view)
    l_foot_x = cx - hip_half - int(math.sin(math.radians(l_leg_d)) * 22)
    l_foot_y = min(floor_y, floor_y - int(max(0.0, l_leg_d) * 0.4))
    r_foot_x = cx + hip_half + int(math.sin(math.radians(r_leg_d)) * 22)
    r_foot_y = min(floor_y, floor_y - int(max(0.0, r_leg_d) * 0.35))
    draw.line([(cx - hip_half, pelvis_y), (l_foot_x, l_foot_y)], fill=(115, 145, 82), width=20)
    draw.line([(cx + hip_half, pelvis_y), (r_foot_x, r_foot_y)], fill=(164, 198, 72), width=20)
    draw.ellipse([l_foot_x - 8, l_foot_y - 6, l_foot_x + 8, l_foot_y + 6], fill=(210, 232, 130))
    draw.ellipse([r_foot_x - 8, r_foot_y - 6, r_foot_x + 8, r_foot_y + 6], fill=(225, 245, 145))

    # Torso trapezoid (back view, twisted by yaw)
    sh_cx = cx + int(math.sin(yaw_r) * 18)
    poly = [
        (cx - hip_half - 8, pelvis_y),
        (cx + hip_half + 8, pelvis_y),
        (sh_cx + sh_half, sh_y),
        (sh_cx - sh_half, sh_y),
    ]
    draw.polygon(poly, fill=(38, 124, 196), outline=(85, 175, 245))
    # Spine centerline indicating twist
    draw.line([(cx, pelvis_y), (sh_cx, sh_y)], fill=(140, 215, 255), width=2)

    # Head
    draw.ellipse([sh_cx - 20, sh_y - 44, sh_cx + 20, sh_y - 4], fill=(242, 206, 62), outline=(255, 235, 130), width=2)

    # Arms + optional sweeping katana arc in player-camera view
    a1 = math.radians(float(spec.get("arm", 35.0)))
    r_sh_x, r_sh_y = sh_cx + sh_half, sh_y + 8
    l_sh_x, l_sh_y = sh_cx - sh_half, sh_y + 8
    r_hx = r_sh_x + int(math.cos(yaw_r) * 32 + math.sin(a1) * 48)
    r_hy = r_sh_y + int(math.cos(a1) * 68 - 10)
    a2 = math.radians(float(spec.get("arm2", spec.get("arm", 35.0) * 0.7)))
    l_hx = l_sh_x - int(math.cos(yaw_r) * 28 - math.sin(a2) * 32)
    l_hy = l_sh_y + int(math.cos(a2) * 64 - 8)
    draw.line([(l_sh_x, l_sh_y), (l_hx, l_hy)], fill=(205, 172, 52), width=14)
    draw.line([(r_sh_x, r_sh_y), (r_hx, r_hy)], fill=(242, 206, 62), width=16)

    if "blade" in spec:
        ba = math.radians(float(spec["blade"]))
        # Sweeping cut arc ribbon from shoulder-high right to low left in player view
        tx = r_hx + int(math.cos(ba - yaw_r * 0.5) * 125)
        ty = r_hy - int(math.sin(ba) * 115)
        draw.arc(
            [cx - 125, sh_y - 85, cx + 145, pelvis_y + 55],
            start=205,
            end=355,
            fill=(255, 185, 65),
            width=3,
        )
        draw.line([(r_hx, r_hy), (tx, ty)], fill=(235, 242, 255), width=6)
        draw.ellipse([tx - 6, ty - 6, tx + 6, ty + 6], fill=(255, 185, 65))


def _draw_plate(
    out_path: str,
    dossier_name: str,
    phase: dict[str, Any],
    spec: dict[str, Any],
    dual_view: bool = True,
) -> None:
    pw = 512
    w = pw * 2 if dual_view else pw
    h = 512
    img = Image.new("RGB", (w, h), (22, 25, 32))
    draw = ImageDraw.Draw(img)
    font_b = ImageFont.truetype(r"C:\Windows\Fonts\arialbd.ttf", 20) if os.path.exists(r"C:\Windows\Fonts\arialbd.ttf") else ImageFont.load_default()
    font_s = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 15) if os.path.exists(r"C:\Windows\Fonts\arial.ttf") else ImageFont.load_default()

    # Header band
    draw.rectangle([0, 0, w, 58], fill=(32, 37, 48))
    gs = phase.get("game_s") or [0.0, 0.0]
    mode_tag = "DUAL-VIEW REF PLATE" if dual_view else "REF PLATE"
    draw.text((16, 10), f"{mode_tag}: {dossier_name} / {phase['name'].upper()}", fill=(240, 244, 252), font=font_b)
    draw.text((16, 36), f"game_s: {gs[0]:.2f}..{gs[1]:.2f}s | lean {spec['lean']:+d} deg | drop {spec['drop']:.2f} st", fill=(150, 200, 255), font=font_s)

    # Left panel: Side profile
    draw.text((16, 66), "SIDE PROFILE", fill=(165, 220, 255), font=font_s)
    floor_y = 405
    draw.line([(24, floor_y), (pw - 24, floor_y)], fill=(110, 120, 138), width=3)
    for gx in range(64, pw - 32, 64):
        draw.line([(gx, 86), (gx, floor_y)], fill=(34, 39, 50), width=1)

    # Kinematic figure (facing right +X)
    cx = 235
    pelvis_y = floor_y - 135 + int(spec["drop"] * 65)
    lean_r = math.radians(spec["lean"])
    torso_len = 105
    sh_x = cx + int(math.sin(lean_r) * torso_len)
    sh_y = pelvis_y - int(math.cos(lean_r) * torso_len)
    hd_x = sh_x + int(math.sin(lean_r * 0.4) * 38)
    hd_y = sh_y - int(math.cos(lean_r * 0.4) * 38)

    # CoM drop line
    draw.line([(cx, pelvis_y), (cx, floor_y)], fill=(95, 220, 145), width=2)
    draw.ellipse([cx - 5, floor_y - 5, cx + 5, floor_y + 5], fill=(95, 220, 145))

    # Legs (lead green, trail olive)
    leg_len = 132
    for key, col in (("l_leg", (110, 135, 78)), ("r_leg", (164, 198, 72))):
        ang = math.radians(spec[key])
        fx = cx + int(math.sin(ang) * leg_len)
        fy = min(floor_y, pelvis_y + int(math.cos(ang) * leg_len))
        draw.line([(cx, pelvis_y), (fx, fy)], fill=col, width=18)
        draw.ellipse([fx - 9, fy - 9, fx + 9, fy + 9], fill=(215, 235, 130))

    # Torso & head
    draw.line([(cx, pelvis_y), (sh_x, sh_y)], fill=(38, 124, 196), width=34)
    draw.ellipse([hd_x - 22, hd_y - 22, hd_x + 22, hd_y + 22], fill=(242, 206, 62), outline=(255, 235, 130), width=2)

    # Arms (+ optional katana blade)
    arm_len = 96
    if "arm2" in spec:
        a2 = math.radians(spec["arm2"])
        hx2 = sh_x + int(math.sin(a2) * arm_len)
        hy2 = sh_y + int(math.cos(a2) * arm_len)
        draw.line([(sh_x, sh_y), (hx2, hy2)], fill=(195, 162, 48), width=14)
    a1 = math.radians(spec["arm"])
    hx = sh_x + int(math.sin(a1) * arm_len)
    hy = sh_y + int(math.cos(a1) * arm_len)
    draw.line([(sh_x, sh_y), (hx, hy)], fill=(242, 206, 62), width=16)
    draw.ellipse([hx - 8, hy - 8, hx + 8, hy + 8], fill=(255, 240, 160))

    if "blade" in spec:
        ba = math.radians(spec["blade"])
        blen = 175
        tx = hx + int(math.cos(ba) * blen)
        ty = hy - int(math.sin(ba) * blen)
        draw.line([(hx, hy), (tx, ty)], fill=(230, 238, 255), width=6)
        draw.ellipse([tx - 6, ty - 6, tx + 6, ty + 6], fill=(255, 185, 65))

    if dual_view:
        _draw_rear3q_panel(draw, pw, pw, h, floor_y, spec, font_s)

    # Footer cue
    draw.rectangle([0, h - 76, w, h], fill=(28, 33, 44))
    cue = spec.get("cue") or phase.get("body", "")[:110]
    wrap_n = 118 if dual_view else 66
    draw.text((16, h - 62), cue[:wrap_n], fill=(235, 240, 248), font=font_s)
    if len(cue) > wrap_n:
        draw.text((16, h - 40), cue[wrap_n : wrap_n * 2], fill=(205, 214, 228), font=font_s)
    draw.text((16, h - 20), f"source: {phase.get('source', 'measured')} (schematic target; replace with footage when ready)", fill=(135, 150, 175), font=font_s)

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    img.save(out_path)


def populate_dossier(dossier_name: str, root: str = ROOT, dual_view: bool = True) -> dict[str, Any]:
    d_path = os.path.join(root, "assets", "animations", "dossiers", f"{dossier_name}.json")
    with open(d_path, encoding="utf-8") as fh:
        d = json.load(fh)
    specs = SCHEMATICS.get(dossier_name)
    if not specs:
        raise ValueError(f"no schematic spec registered for dossier {dossier_name!r}")
    ref_list = []
    for ph in d.get("phases") or []:
        pname = ph["name"]
        if pname not in specs:
            continue
        safe_p = re.sub(r"[^a-z0-9_]+", "_", pname.lower()).strip("_") or "phase"
        rel_img = f"assets/animations/references/{dossier_name}/{safe_p}.png"
        abs_img = os.path.join(root, rel_img)
        _draw_plate(abs_img, dossier_name, ph, specs[pname], dual_view=dual_view)
        gs = ph.get("game_s") or [0.0, 0.0]
        mid_t = round(0.5 * (float(gs[0]) + float(gs[1])), 3)
        ref_list.append({
            "phase": pname,
            "image": rel_img,
            "game_t": mid_t,
            "view": "dual_side_player" if dual_view else "side",
            "source": ph.get("source") or (d.get("sources") or [{}])[0].get("id", "measured"),
            "note": specs[pname]["cue"],
        })
    d["reference_frames"] = ref_list
    with open(d_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(d, fh, indent=1)
        fh.write("\n")
    return {"dossier": dossier_name, "plates": len(ref_list), "view": "dual" if dual_view else "side", "path": d_path}


def extract_from_video(
    video_or_landmarks: str,
    dossier_name: str,
    *,
    root: str = ROOT,
    out_dir: str | None = None,
    write_dossier: bool = True,
) -> dict[str, Any]:
    """Extract phase timings (via `footage_measure.py`) and key-moment reference stills from a
    real `.mp4` video or MediaPipe `.landmarks.json` file to populate `pose_sheet.png`."""
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import footage_measure as FM  # noqa: PLC0415

    src_abs = video_or_landmarks if os.path.isabs(video_or_landmarks) else os.path.join(root, video_or_landmarks)
    if not os.path.isfile(src_abs):
        raise FileNotFoundError(f"video or landmarks file not found: {video_or_landmarks}")

    d_path = os.path.join(root, "assets", "animations", "dossiers", f"{dossier_name}.json")
    dossier_data: dict[str, Any] | None = None
    if os.path.isfile(d_path):
        with open(d_path, encoding="utf-8") as fh:
            dossier_data = json.load(fh)

    ref_dir = out_dir or os.path.join(root, "assets", "animations", "references", dossier_name)
    os.makedirs(ref_dir, exist_ok=True)

    ext = os.path.splitext(src_abs)[1].lower()
    measured: dict[str, Any] = {}
    extracted_refs: list[dict[str, Any]] = []

    if ext == ".json":
        with open(src_abs, encoding="utf-8") as fh:
            lm_doc = json.load(fh)
        fps = float(lm_doc.get("fps", 30.0))
        frames = lm_doc.get("frames") or []
        if any(f is None for f in frames) or len(frames) > 5 * fps:
            per, med = FM.measure_clip(lm_doc)
            measured = med if med else (per[0] if per else {})
        else:
            measured = FM.measure(frames, fps)

        # Render dual-view coaching plates annotated with the extracted real footage timings
        phase_times = [
            ("windup", 0.0, float(measured.get("toe_off_s", 0.15)), {"lean": -8, "drop": 0.20, "r_leg": 22, "l_leg": -18, "arm": 85, "cue": f"Footage toe-off @ {measured.get('toe_off_s', 0)}s"}),
            ("launch", float(measured.get("toe_off_s", 0.15)), float(measured.get("peak_s", 0.30)), {"lean": 12, "drop": 0.28, "r_leg": 40, "l_leg": -24, "arm": 60, "cue": f"Footage foot peak {measured.get('peak_foot_speed_m_s', 0)} m/s @ {measured.get('peak_s', 0)}s"}),
            ("contact", float(measured.get("peak_s", 0.30)), float(measured.get("extend_s", 0.38)), {"lean": int(round(float(measured.get("torso_lean_away_deg", 20.0)))), "drop": 0.32, "r_leg": 62, "l_leg": -22, "arm": 30, "cue": f"Footage extension: hip turn {measured.get('hip_turn_at_extend_deg', 0)} deg @ {measured.get('extend_s', 0)}s"}),
            ("settle", float(measured.get("extend_s", 0.38)), float(measured.get("land_s", 0.65)), {"lean": 6, "drop": 0.12, "r_leg": 16, "l_leg": -16, "arm": 36, "cue": f"Footage land @ {measured.get('land_s', 0)}s (recoil {measured.get('recoil_s', 0)}s)"}),
        ]
        for pname, t0, t1, sp in phase_times:
            abs_img = os.path.join(ref_dir, f"{pname}.png")
            _draw_plate(abs_img, dossier_name, {"name": pname, "game_s": [t0, t1], "source": os.path.basename(src_abs)}, sp, dual_view=True)
            rel_img = os.path.relpath(abs_img, root).replace("\\", "/") if os.path.commonpath([os.path.abspath(abs_img), os.path.abspath(root)]) == os.path.abspath(root) else abs_img
            extracted_refs.append({
                "phase": pname,
                "image": rel_img,
                "game_t": round(0.5 * (t0 + t1), 3),
                "view": "dual_side_player",
                "source": os.path.basename(src_abs),
                "note": sp["cue"],
            })
    else:
        # Real video path (.mp4/.mov/.webm): extract frames via OpenCV if available, or ffmpeg CLI fallback
        video_frames: list[tuple[float, Any]] = []
        fps = 30.0
        cap = None
        try:
            import cv2  # noqa: PLC0415

            cap = cv2.VideoCapture(src_abs)
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
            idx = 0
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                video_frames.append((idx / max(fps, 1.0), frame))
                idx += 1
        except Exception:
            video_frames = []
        finally:
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass

        if not video_frames:
            import glob  # noqa: PLC0415
            import shutil  # noqa: PLC0415
            import subprocess  # noqa: PLC0415
            import tempfile  # noqa: PLC0415
            import numpy as np  # noqa: PLC0415

            ff = shutil.which("ffmpeg")
            if ff:
                fps = 15.0
                with tempfile.TemporaryDirectory() as ff_tmp:
                    pat = os.path.join(ff_tmp, "frame_%05d.png")
                    p_ff = subprocess.run(
                        [ff, "-hide_banner", "-loglevel", "error", "-i", src_abs, "-vf", f"fps={fps}", pat],
                        capture_output=True,
                        text=True,
                    )
                    if p_ff.returncode == 0:
                        for idx, fp in enumerate(sorted(glob.glob(os.path.join(ff_tmp, "frame_*.png")))):
                            with Image.open(fp) as fim:
                                rgb_arr = np.asarray(fim.convert("RGB"), dtype=np.uint8)
                            # Store as BGR matching cv2 path downstream (`rgb = bgr[:, :, ::-1]`)
                            video_frames.append((idx / fps, rgb_arr[:, :, ::-1]))

        if not video_frames:
            raise RuntimeError(f"Could not decode frames from video {video_or_landmarks} (neither cv2 nor ffmpeg could decode it)")

        total_n = len(video_frames)
        dur = video_frames[-1][0] if total_n > 1 else 0.0
        # Compute inter-frame optical motion energy to locate anticipation/climax/recovery moments
        energies = [0.0]
        for k in range(1, total_n):
            diff = abs(video_frames[k][1].astype("float32") - video_frames[k - 1][1].astype("float32")).mean()
            energies.append(float(diff))
        peak_i = int(max(range(total_n), key=lambda k: energies[k]))
        measured = {
            "fps": round(fps, 2),
            "frames": total_n,
            "duration_s": round(dur, 3),
            "peak_motion_s": round(video_frames[peak_i][0], 3),
            "peak_motion_frame": peak_i,
        }

        phases = (dossier_data or {}).get("phases") or [
            {"name": "guard"},
            {"name": "windup"},
            {"name": "contact"},
            {"name": "settle"},
        ]
        n_ph = len(phases)
        used_stems: set[str] = set()
        for pi, ph in enumerate(phases):
            pname = str(ph.get("name") or f"phase_{pi}")
            base_stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", pname).strip("._") or f"phase_{pi}"
            safe_pname = base_stem
            dup_i = 1
            while safe_pname.lower() in used_stems:
                safe_pname = f"{base_stem}_{dup_i}"
                dup_i += 1
            used_stems.add(safe_pname.lower())
            if pname in ("contact", "strike", "climax"):
                f_idx = peak_i
            else:
                f_idx = min(total_n - 1, int(round(pi * (total_n - 1) / max(1, n_ph - 1))))
            ts, bgr = video_frames[f_idx]
            rgb = bgr[:, :, ::-1]
            im = Image.fromarray(rgb)
            abs_img = os.path.join(ref_dir, f"{safe_pname}.png")
            im.save(abs_img)
            rel_img = os.path.relpath(abs_img, root).replace("\\", "/") if os.path.commonpath([os.path.abspath(abs_img), os.path.abspath(root)]) == os.path.abspath(root) else abs_img
            extracted_refs.append({
                "phase": pname,
                "image": rel_img,
                "game_t": round(ts, 3),
                "view": "video_still",
                "source": os.path.basename(src_abs),
                "note": f"Extracted still from {os.path.basename(src_abs)} @ {ts:.3f}s (frame {f_idx})",
            })

    if write_dossier and dossier_data is not None and extracted_refs:
        dossier_data["reference_frames"] = extracted_refs
        dossier_data["footage_measured"] = measured
        with open(d_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(dossier_data, fh, indent=1)
            fh.write("\n")

    return {
        "schema": 1,
        "status": "pass",
        "dossier": dossier_name,
        "source": src_abs,
        "measured": measured,
        "plates": len(extracted_refs),
        "reference_frames": extracted_refs,
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--help" in args or "-h" in args:
        print(__doc__ or "")
        return 0
    if "--from-video" in args:
        vid = args[args.index("--from-video") + 1]
        dos = args[args.index("--dossier") + 1] if "--dossier" in args else "video_dossier"
        out_dir = args[args.index("--out-dir") + 1] if "--out-dir" in args else None
        res = extract_from_video(vid, dos, out_dir=out_dir, write_dossier="--no-write" not in args)
        print(json.dumps(res, indent=1))
        return 0
    dual_view = True
    if "--view" in args:
        v_i = args.index("--view")
        if v_i + 1 < len(args) and args[v_i + 1].strip().lower() == "side":
            dual_view = False
    names = [a for i, a in enumerate(args) if not a.startswith("--") and (i == 0 or args[i - 1] not in ("--view", "--out-dir"))]
    if "--all" in args:
        names = sorted(SCHEMATICS.keys())
    names = names or ["sword_slash_set", "fast_lean_sprint"]
    out = [populate_dossier(n, dual_view=dual_view) for n in names]
    print(json.dumps({"schema": 1, "status": "pass", "results": out}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
