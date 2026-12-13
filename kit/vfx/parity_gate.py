"""parity_gate.py — Browser-to-Roblox parity contract validator and frame diff gate.

Single source of truth is kit/vfx/parity_spec.json:
  1. Preset validation: hard-bans browser-only features (such as mesh `erode`,
     mesh per-vertex `fadeIn`/`fadeOut`/`fadeSides` in `params`, and `seq` meshes
     with `pivot: "base"`), unknown layer kinds, unsupported mesh materials, and
     `surface` without a `texture`, and emits parity warnings for textured meshes
     lacking `surface` (Roblox ignores MeshPart.TextureID alpha without
     SurfaceAppearance).
  2. Frame parity comparison: compares paired Three.js browser renders against
     Roblox Studio captures (luminance ratio, p95 highlight delta, clipped-white
     area delta, and grayscale SSIM) and optionally writes a diff strip image.

Usage:
  python kit/vfx/parity_gate.py preset <preset.json> [--spec kit/vfx/parity_spec.json]
  python kit/vfx/parity_gate.py compare <browser_dir> <studio_dir> [--view cine] [--spec ...] [--diff-out ...]
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import re
import sys
from typing import Any

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SPEC = os.path.join(HERE, "parity_spec.json")
EVAL_SIZE = (320, 180)
CLIP_THRESHOLD = 250


def load_spec(path: str = DEFAULT_SPEC) -> dict[str, Any]:
    """Load the parity contract specification JSON."""
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


VERTEX_FADE_KEYS = ("fadeIn", "fadeOut", "fadeSides")


def check_preset(preset: Any, spec: dict[str, Any] | None = None) -> dict[str, list[str]]:
    """Validate an effect preset against the Roblox/Browser parity contract.

    Returns {"problems": [...], "warnings": [...]} per parity_spec.json.
    """
    if spec is None:
        spec = load_spec()
    problems: list[str] = []
    warnings: list[str] = []
    if not isinstance(preset, dict):
        return {"problems": ["preset must be a JSON object"], "warnings": warnings}
    layers = preset.get("layers")
    if not isinstance(layers, list):
        return {"problems": ["preset.layers must be a list"], "warnings": warnings}

    supported_kinds = set(spec.get("supported_kinds") or [])
    supported_mats = set(spec.get("supported_mesh_materials") or [])
    supported_impact_modes = set(spec.get("impact_modes") or ["flash", "invert", "bw_ink", "slash_split"])
    supported_debris_styles = set(spec.get("debris_styles") or ["rock", "yutapon", "shard"])
    supported_stage_modes = set(spec.get("stage_modes") or ["clean", "combat", "duel", "colossal_scale", "wall_test", "studio"])
    supported_skies = set(spec.get("booth_skies") or ["night", "day", "overcast", "sunset", "studio_dark", "studio_light"])
    supported_categories = set(spec.get("vfx_categories") or [
        "pure_slash", "spatial_fold", "mesh_aura", "liquid_water", "dissolve_stealth",
        "organic_strand", "curse_debuff", "optical_refraction", "environmental", "impact_explosion",
    ])
    supported_actor_anims = set(spec.get("actor_anims") or [
        "none", "sandwich_vanish", "spin_lock", "stealth_cloak", "flame_stance",
        "blade_draw", "blade_combo", "ground_slam", "cast_thrust",
    ])
    supported_target_anims = set(spec.get("target_anims") or [
        "none", "guard_brace", "hit_stagger", "knockback_slide", "shatter_recoil",
        "marionette_lift", "void_pull",
    ])
    supported_eases = set(spec.get("supported_eases") or [
        "linear", "quadIn", "quadOut", "quadInOut", "cubicIn", "cubicOut", "cubicInOut",
        "expoIn", "expoOut", "expoInOut", "backIn", "backOut", "elasticOut", "bounceOut",
        "snap", "anticipate", "settle", "smooth",
    ])
    supported_tiers = set(spec.get("tiers") or ["simple", "complex"])
    banned = spec.get("banned_features") or {}
    warn_rules = spec.get("parity_warnings") or {}
    pov_rules = spec.get("parity_safe_pov_keys") or {}

    tier = preset.get("tier")
    if tier is not None:
        if not isinstance(tier, str) or tier not in supported_tiers:
            problems.append(f"tier: unsupported tier {tier!r} (allowed: {sorted(supported_tiers)})")

    vcat = preset.get("vfx_category")
    if vcat is not None:
        if not isinstance(vcat, str) or vcat not in supported_categories:
            problems.append(f"vfx_category: unsupported category {vcat!r} (allowed: {sorted(supported_categories)})")

    booth = preset.get("booth")
    if isinstance(booth, dict) and booth.get("stage") is not None:
        st = booth.get("stage")
        if not isinstance(st, str) or st not in supported_stage_modes:
            problems.append(f"booth.stage: unsupported stage mode {st!r} (allowed: {sorted(supported_stage_modes)})")
    if isinstance(booth, dict) and booth.get("sky") is not None:
        sky = booth.get("sky")
        if not isinstance(sky, str) or sky not in supported_skies:
            problems.append(f"booth.sky: unsupported sky {sky!r} (allowed: {sorted(supported_skies)})")
    if isinstance(booth, dict) and booth.get("actorAnim") is not None:
        anim = booth.get("actorAnim")
        if not isinstance(anim, str) or anim not in supported_actor_anims:
            problems.append(f"booth.actorAnim: unsupported actorAnim {anim!r} (allowed: {sorted(supported_actor_anims)})")
    if isinstance(booth, dict) and booth.get("targetAnim") is not None:
        tanim = booth.get("targetAnim")
        if not isinstance(tanim, str) or tanim not in supported_target_anims:
            problems.append(f"booth.targetAnim: unsupported targetAnim {tanim!r} (allowed: {sorted(supported_target_anims)})")
    if isinstance(booth, dict) and booth.get("targetAnimTimes") is not None:
        tatimes = booth.get("targetAnimTimes")
        if (
            not isinstance(tatimes, list)
            or len(tatimes) != 4
            or not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x)) for x in tatimes)
        ):
            problems.append("booth.targetAnimTimes: must be 4 finite numbers [t0, t1, t2, t3]")
        else:
            t0, t1, t2, t3 = (float(x) for x in tatimes)
            if not (0.0 <= t0 < t1 <= t2 < t3):
                problems.append(f"booth.targetAnimTimes: expected 0 <= t0 < t1 <= t2 < t3 (got {tatimes})")
    if isinstance(booth, dict) and booth.get("animTimes") is not None:
        atimes = booth.get("animTimes")
        if (
            not isinstance(atimes, list)
            or len(atimes) != 4
            or not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x)) for x in atimes)
        ):
            problems.append("booth.animTimes: must be 4 finite numbers [flattenStart, flattenEnd, emergeStart, emergeEnd]")
        else:
            t0, t1, t2, t3 = (float(x) for x in atimes)
            if not (0.0 <= t0 < t1 <= t2 < t3):
                problems.append(f"booth.animTimes: expected 0 <= t0 < t1 <= t2 < t3 (got {atimes})")
    if isinstance(booth, dict) and booth.get("shutter") is not None:
        shv = booth.get("shutter")
        if isinstance(shv, bool) or not isinstance(shv, (int, float)) or not math.isfinite(float(shv)) or not (0.0 <= float(shv) <= 1.0):
            problems.append(f"booth.shutter: must be a finite number in [0, 1] (got {shv!r})")
    view_defs = preset.get("viewDefs")
    if isinstance(view_defs, dict):
        for vname, vobj in view_defs.items():
            if not isinstance(vobj, dict):
                continue
            pm = vobj.get("pathMode")
            if pm is not None and pm not in ("linear", "catmull"):
                problems.append(f"viewDefs.{vname}.pathMode: unsupported mode {pm!r} (allowed: ['catmull', 'linear'])")
            rf = vobj.get("rackFocus")
            if rf is not None and (not isinstance(rf, str) or not rf.strip()):
                problems.append(f"viewDefs.{vname}.rackFocus: must be a non-empty layer name string")

    def _check_pov_key(el: dict[str, Any], label: str, kind_name: str, key: str, default_lo: float, default_hi: float) -> None:
        if key not in el or el[key] is None:
            return
        bounds = (pov_rules.get(kind_name) or {}).get(key) or {}
        lo = float(bounds.get("min", default_lo))
        hi = float(bounds.get("max", default_hi))
        val = el[key]
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
            problems.append(f"{label}: {key} must be a finite number in [{lo:g}, {hi:g}]")
            return
        if not (lo <= float(val) <= hi):
            problems.append(f"{label}: {key}={val} out of range [{lo:g}, {hi:g}]")

    def _is_fin(x: Any) -> bool:
        return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x))

    def _check_curve_eases(val: Any, label: str, field: str) -> None:
        if isinstance(val, list) and val and isinstance(val[0], list):
            for ki, kf in enumerate(val):
                if isinstance(kf, list) and len(kf) >= 3 and isinstance(kf[2], str):
                    if kf[2] not in supported_eases:
                        problems.append(
                            f"{label}: {field}[{ki}] unsupported ease {kf[2]!r} (allowed: {sorted(supported_eases)})"
                        )
        elif isinstance(val, dict) and isinstance(val.get("ease"), str):
            if val["ease"] not in supported_eases:
                problems.append(
                    f"{label}: {field}.ease unsupported ease {val['ease']!r} (allowed: {sorted(supported_eases)})"
                )

    def _is_vec_n(val: Any, n: int) -> bool:
        return isinstance(val, list) and len(val) == n and all(_is_fin(x) for x in val)

    def _is_vec_or_curve(val: Any, n: int) -> bool:
        if _is_vec_n(val, n):
            return True
        if isinstance(val, dict) and isinstance(val.get("ease"), str):
            return True
        if isinstance(val, list) and val and isinstance(val[0], list):
            return all(
                isinstance(kf, list) and len(kf) >= 2 and _is_fin(kf[0])
                and (_is_vec_n(kf[1], n) or (n == 3 and _is_fin(kf[1])))
                for kf in val
            )
        return False

    def _check_v5_shader_keys(el: dict[str, Any], label: str, kind_name: str) -> None:
        uvd = el.get("uvDistort")
        if uvd is not None:
            if not isinstance(uvd, dict):
                problems.append(f"{label}: {kind_name}.uvDistort must be an object")
            else:
                if uvd.get("scale") is not None and not _is_fin(uvd["scale"]):
                    problems.append(f"{label}: {kind_name}.uvDistort.scale must be a finite number")
                if uvd.get("speed") is not None and not (_is_fin(uvd["speed"]) or _is_vec_n(uvd["speed"], 2)):
                    problems.append(f"{label}: {kind_name}.uvDistort.speed must be a number or [u, v]")
        cr = el.get("colorRamp")
        if cr is not None:
            if not isinstance(cr, list) or not (2 <= len(cr) <= 4):
                problems.append(f"{label}: {kind_name}.colorRamp must be a list of 2 to 4 [pos, color] stops")
            else:
                for si, stop in enumerate(cr):
                    if not isinstance(stop, list) or len(stop) < 2 or not _is_fin(stop[0]):
                        problems.append(f"{label}: {kind_name}.colorRamp[{si}] must be [pos, color]")
        ac = el.get("alphaCutout")
        if ac is not None:
            if not isinstance(ac, dict):
                problems.append(f"{label}: {kind_name}.alphaCutout must be an object")
            else:
                if ac.get("progress") is not None:
                    _check_curve_eases(ac["progress"], label, "alphaCutout.progress")
                for fk in ("softness", "edgeWidth"):
                    if ac.get(fk) is not None and (not _is_fin(ac[fk]) or float(ac[fk]) < 0):
                        problems.append(f"{label}: {kind_name}.alphaCutout.{fk} must be a finite number >= 0")
        df = el.get("depthFade")
        if df is not None and (not _is_fin(df) or float(df) < 0):
            problems.append(f"{label}: {kind_name}.depthFade must be a finite number >= 0")

    CURVE_EASE_FIELDS = (
        "scale", "move", "rotate", "transparency", "color", "glow",
        "width", "brightness", "fade", "curve", "fromMove", "toMove",
        "spin", "size", "range",
    )

    # v4.0 circular parent cycle detection (A -> A, A -> B -> A, etc.)
    parent_map: dict[str, str] = {}
    for el in layers:
        if isinstance(el, dict) and isinstance(el.get("name"), str) and isinstance(el.get("parent"), str):
            parent_map[el["name"]] = el["parent"]
    visited_cycles: set[str] = set()
    for start in parent_map:
        if start in visited_cycles:
            continue
        path_nodes: list[str] = []
        seen_in_path: set[str] = set()
        cur: str | None = start
        while cur is not None and cur in parent_map:
            if cur in seen_in_path:
                cycle_start = path_nodes.index(cur)
                cycle = path_nodes[cycle_start:] + [cur]
                problems.append(f"parent: circular parent cycle detected ({' -> '.join(cycle)})")
                visited_cycles.update(cycle)
                break
            seen_in_path.add(cur)
            path_nodes.append(cur)
            cur = parent_map.get(cur)

    for idx, el in enumerate(layers):
        if not isinstance(el, dict):
            problems.append(f"layers[{idx}]: layer must be an object")
            continue
        name = el.get("name") or f"#{idx}"
        label = f"layers[{idx}]({name})"
        kind = el.get("kind")
        if kind not in supported_kinds:
            problems.append(f"{label}: unsupported kind {kind!r} (not in parity_spec.json)")
            continue
        if el.get("parent") is not None and (not isinstance(el["parent"], str) or not el["parent"].strip()):
            problems.append(f"{label}: parent must be a non-empty layer name string")
        if el.get("localOffset") is not None and not _is_vec_n(el["localOffset"], 3):
            problems.append(f"{label}: localOffset must be [x, y, z] finite numbers")
        for cfield in CURVE_EASE_FIELDS:
            if el.get(cfield) is not None:
                _check_curve_eases(el[cfield], label, cfield)
        if kind == "mesh":
            if el.get("erode") is not None:
                msg = banned.get("mesh.erode", "erode is banned under the Roblox parity contract")
                problems.append(f"{label}: banned feature mesh.erode — {msg}")
            if el.get("shape") == "seq" and el.get("pivot") == "base":
                msg = banned.get("mesh.seq_pivot_base", 'seq with pivot "base" diverges in Roblox')
                problems.append(f"{label}: banned feature mesh.seq_pivot_base — {msg}")
            params = el.get("params")
            if isinstance(params, dict):
                fade_keys = [k for k in VERTEX_FADE_KEYS if params.get(k) not in (None, 0, False)]
                if fade_keys:
                    msg = banned.get(
                        "mesh.vertex_fade",
                        "per-vertex fadeIn/fadeOut/fadeSides are ignored in Roblox",
                    )
                    problems.append(f"{label}: banned feature mesh.vertex_fade ({', '.join(fade_keys)}) — {msg}")
            mat = el.get("material")
            if mat is not None and mat not in supported_mats:
                problems.append(f"{label}: unsupported mesh material {mat!r} (allowed: {sorted(supported_mats)})")
            if el.get("surface") is not None and not el.get("texture"):
                problems.append(f"{label}: surface requires a texture key")
            if el.get("texture") and el.get("surface") is None:
                wmsg = warn_rules.get(
                    "mesh.texture_without_surface",
                    "Roblox ignores MeshPart.TextureID alpha unless SurfaceAppearance (surface) is set",
                )
                warnings.append(f"{label}: warning mesh.texture_without_surface — {wmsg}")
            shell = el.get("shell")
            if shell is not None and (not isinstance(shell, str) or not shell.strip()):
                problems.append(f"{label}: shell must be a non-empty string")
            _check_pov_key(el, label, "mesh", "edgeFade", 0.0, 1.0)
            _check_pov_key(el, label, "mesh", "povTilt", 0.0, 1.0)
            _check_pov_key(el, label, "mesh", "tipFade", 0.0, 1.0)
            _check_pov_key(el, label, "mesh", "rootFade", 0.0, 1.0)
            _check_pov_key(el, label, "mesh", "fresnelFade", 0.0, 1.0)
            if el.get("rotate") is not None and not _is_vec_or_curve(el["rotate"], 3):
                problems.append(f"{label}: mesh.rotate must be [rx, ry, rz] or keyframed [[u, [rx, ry, rz], ease?], ...]")
            orb = el.get("orbit")
            if orb is not None:
                if not isinstance(orb, dict):
                    problems.append(f"{label}: mesh.orbit must be an object")
                else:
                    oe = orb.get("ease")
                    if oe is not None and (not isinstance(oe, str) or oe not in supported_eases):
                        problems.append(f"{label}: mesh.orbit.ease unsupported ease {oe!r}")
                    if orb.get("turns") is not None and not _is_fin(orb["turns"]):
                        problems.append(f"{label}: mesh.orbit.turns must be a finite number")
            spl = el.get("spline")
            if spl is not None:
                if not isinstance(spl, dict):
                    problems.append(f"{label}: mesh.spline must be an object")
                else:
                    pts = spl.get("points")
                    if not isinstance(pts, list) or len(pts) < 2 or not all(_is_vec_n(pt, 3) for pt in pts):
                        problems.append(f"{label}: mesh.spline.points must be a list of >= 2 [x, y, z] vectors")
                    se = spl.get("ease")
                    if se is not None and (not isinstance(se, str) or se not in supported_eases):
                        problems.append(f"{label}: mesh.spline.ease unsupported ease {se!r}")
                    if spl.get("arcLength") is not None and not isinstance(spl["arcLength"], bool):
                        problems.append(f"{label}: mesh.spline.arcLength must be a boolean")
            ch = el.get("chain")
            if ch is not None:
                if not isinstance(ch, dict):
                    problems.append(f"{label}: mesh.chain must be an object")
                else:
                    cnt = ch.get("count")
                    if isinstance(cnt, bool) or not isinstance(cnt, int) or not (2 <= cnt <= 32):
                        problems.append(f"{label}: mesh.chain.count must be an integer in [2, 32]")
                    lag = ch.get("lag")
                    if lag is not None and (not _is_fin(lag) or float(lag) < 0):
                        problems.append(f"{label}: mesh.chain.lag must be a finite number >= 0")
                    if ch.get("spacing") is not None and (not _is_fin(ch["spacing"]) or float(ch["spacing"]) <= 0):
                        problems.append(f"{label}: mesh.chain.spacing must be a finite number > 0")
                    if ch.get("syncEnd") is not None and not isinstance(ch["syncEnd"], bool):
                        problems.append(f"{label}: mesh.chain.syncEnd must be a boolean")
            rl = el.get("rimLight")
            if rl is not None and rl is not False:
                if rl is True:
                    pass
                elif isinstance(rl, dict):
                    if rl.get("power") is not None and (not _is_fin(rl["power"]) or float(rl["power"]) <= 0):
                        problems.append(f"{label}: mesh.rimLight.power must be a finite number > 0")
                    if rl.get("intensity") is not None:
                        if _is_fin(rl["intensity"]):
                            if float(rl["intensity"]) < 0:
                                problems.append(f"{label}: mesh.rimLight.intensity must be >= 0")
                        else:
                            _check_curve_eases(rl["intensity"], label, "rimLight.intensity")
                else:
                    problems.append(f"{label}: mesh.rimLight must be a boolean or object")
            for pbr_k in ("normalTexture", "roughnessTexture"):
                pv = el.get(pbr_k)
                if pv is not None and (not isinstance(pv, str) or not pv.strip()):
                    problems.append(f"{label}: mesh.{pbr_k} must be a non-empty string")
            ee = el.get("erodeEdge")
            if ee is not None:
                if not isinstance(ee, dict):
                    problems.append(f"{label}: mesh.erodeEdge must be an object")
                else:
                    if ee.get("progress") is not None:
                        _check_curve_eases(ee["progress"], label, "erodeEdge.progress")
                    for fk in ("width", "intensity", "scale"):
                        if ee.get(fk) is not None and not _is_fin(ee[fk]):
                            problems.append(f"{label}: mesh.erodeEdge.{fk} must be a finite number")
            ir = el.get("iridescence")
            if ir is not None:
                if _is_fin(ir):
                    if not (0.0 <= float(ir) <= 1.0):
                        problems.append(f"{label}: mesh.iridescence={ir} out of range [0, 1]")
                elif isinstance(ir, dict):
                    if ir.get("strength") is not None and (not _is_fin(ir["strength"]) or not (0.0 <= float(ir["strength"]) <= 1.0)):
                        problems.append(f"{label}: mesh.iridescence.strength must be in [0, 1]")
                    if ir.get("shift") is not None and not _is_fin(ir["shift"]):
                        problems.append(f"{label}: mesh.iridescence.shift must be a finite number")
                else:
                    problems.append(f"{label}: mesh.iridescence must be a number in [0, 1] or object")
            _check_v5_shader_keys(el, label, "mesh")
            ref = el.get("refract")
            if ref is not None and ref is not False:
                if _is_fin(ref):
                    if float(ref) < 0:
                        problems.append(f"{label}: mesh.refract must be >= 0")
                elif isinstance(ref, dict):
                    if ref.get("strength") is not None:
                        if _is_fin(ref["strength"]):
                            if float(ref["strength"]) < 0:
                                problems.append(f"{label}: mesh.refract.strength must be >= 0")
                        else:
                            _check_curve_eases(ref["strength"], label, "refract.strength")
                else:
                    problems.append(f"{label}: mesh.refract must be a number >= 0 or object")
            spr = el.get("spring")
            if spr is not None:
                if not isinstance(spr, dict):
                    problems.append(f"{label}: mesh.spring must be an object")
                else:
                    if spr.get("freq") is not None and (not _is_fin(spr["freq"]) or float(spr["freq"]) <= 0):
                        problems.append(f"{label}: mesh.spring.freq must be > 0")
                    if spr.get("damp") is not None and (not _is_fin(spr["damp"]) or float(spr["damp"]) < 0):
                        problems.append(f"{label}: mesh.spring.damp must be >= 0")
                    if spr.get("response") is not None and not _is_fin(spr["response"]):
                        problems.append(f"{label}: mesh.spring.response must be a finite number")
                    if spr.get("target") is not None and spr["target"] not in ("scale", "move", "rotate", "all"):
                        problems.append(f"{label}: mesh.spring.target must be one of scale, move, rotate, all")
            br = el.get("breathe")
            if br is not None:
                if _is_fin(br):
                    pass
                elif isinstance(br, dict):
                    if br.get("amp") is not None and not _is_fin(br["amp"]):
                        problems.append(f"{label}: mesh.breathe.amp must be a finite number")
                    if br.get("freq") is not None and (not _is_fin(br["freq"]) or float(br["freq"]) <= 0):
                        problems.append(f"{label}: mesh.breathe.freq must be > 0")
                else:
                    problems.append(f"{label}: mesh.breathe must be a number or object")
            if el.get("shape") == "links":
                lpar = el.get("params")
                if not isinstance(lpar, dict) or not isinstance(lpar.get("seq"), str) or not lpar["seq"].strip():
                    problems.append(f"{label}: shape 'links' requires params.seq spine sequence name")
                else:
                    if lpar.get("twist90") is not None and not isinstance(lpar["twist90"], bool):
                        problems.append(f"{label}: links params.twist90 must be a boolean")
                    if lpar.get("count") is not None and (isinstance(lpar["count"], bool) or not isinstance(lpar["count"], int) or not (1 <= lpar["count"] <= 128)):
                        problems.append(f"{label}: links params.count must be an integer in [1, 128]")
        elif kind == "swarm":
            sh = el.get("shell")
            if sh is not None and (not isinstance(sh, str) or not sh.strip()):
                problems.append(f"{label}: swarm.shell must be a non-empty string")
            if el.get("orientVelocity") is not None and not isinstance(el["orientVelocity"], bool):
                problems.append(f"{label}: swarm.orientVelocity must be a boolean")
            if el.get("stretch") is not None and (not _is_fin(el["stretch"]) or float(el["stretch"]) < 0):
                problems.append(f"{label}: swarm.stretch must be a finite number >= 0")
        elif kind == "beam":
            if el.get("curve") is not None and not _is_vec_or_curve(el["curve"], 2):
                problems.append(f"{label}: beam.curve must be [c0, c1] or keyframed [[u, [c0, c1], ease?], ...]")
            for mf in ("fromMove", "toMove"):
                if el.get(mf) is not None and not _is_vec_or_curve(el[mf], 3):
                    problems.append(f"{label}: beam.{mf} must be [x, y, z] or keyframed [[u, [x, y, z], ease?], ...]")
            _check_v5_shader_keys(el, label, "beam")
            bj = el.get("boltJitter")
            if bj is not None and bj is not False:
                if _is_fin(bj):
                    if float(bj) < 0:
                        problems.append(f"{label}: beam.boltJitter must be >= 0")
                elif isinstance(bj, dict):
                    if bj.get("amp") is not None and (not _is_fin(bj["amp"]) or float(bj["amp"]) < 0):
                        problems.append(f"{label}: beam.boltJitter.amp must be >= 0")
                    if bj.get("freq") is not None and (not _is_fin(bj["freq"]) or float(bj["freq"]) <= 0):
                        problems.append(f"{label}: beam.boltJitter.freq must be > 0")
                else:
                    problems.append(f"{label}: beam.boltJitter must be a number >= 0 or object")
        elif kind == "trail":
            _check_v5_shader_keys(el, label, "trail")
            sd = el.get("subdiv")
            if sd is not None and (isinstance(sd, bool) or not isinstance(sd, int) or not (1 <= sd <= 8)):
                problems.append(f"{label}: trail.subdiv must be an integer in [1, 8]")
        elif kind == "decal":
            sp = el.get("spin")
            if sp is not None and not (_is_fin(sp) or _is_vec_or_curve(sp, 3)):
                problems.append(f"{label}: decal.spin must be a finite number, [rx, ry, rz], or keyframed speed curve")
        elif kind == "sprite":
            _check_pov_key(el, label, "sprite", "groundLift", 0.0, 64.0)
            fld = el.get("field")
            if fld is not None and not (isinstance(fld, str) or isinstance(fld, dict)):
                problems.append(f"{label}: sprite.field must be a field name string or object")
            if el.get("curlFreq") is not None and (not _is_fin(el["curlFreq"]) or float(el["curlFreq"]) <= 0):
                problems.append(f"{label}: sprite.curlFreq must be a finite positive number")
            if el.get("depthFade") is not None and (not _is_fin(el["depthFade"]) or float(el["depthFade"]) < 0):
                problems.append(f"{label}: sprite.depthFade must be a finite number >= 0")
            ls = el.get("litSmoke")
            if ls is not None and not (isinstance(ls, bool) or isinstance(ls, dict)):
                problems.append(f"{label}: sprite.litSmoke must be a boolean or object")
            fb_v = el.get("flowBlend")
            if fb_v is not None and not (isinstance(fb_v, bool) or (_is_fin(fb_v) and 0.0 <= float(fb_v) <= 1.0)):
                problems.append(f"{label}: sprite.flowBlend must be a boolean or number in [0, 1]")
            ea = el.get("emitAlong")
            if ea is not None:
                if not isinstance(ea, dict) or not isinstance(ea.get("layer"), str) or not ea["layer"].strip():
                    problems.append(f"{label}: sprite.emitAlong must be an object with a non-empty 'layer' string")
        elif kind == "debris":
            dst = el.get("style")
            if dst is not None and (not isinstance(dst, str) or dst not in supported_debris_styles):
                problems.append(
                    f"{label}: unsupported debris style {dst!r} (allowed: {sorted(supported_debris_styles)})"
                )
        elif kind in ("screen", "impact"):
            im = el.get("impactMode")
            if im is not None:
                if not isinstance(im, str) or im not in supported_impact_modes:
                    problems.append(
                        f"{label}: unsupported impactMode {im!r} (allowed: {sorted(supported_impact_modes)})"
                    )
            ch_amt = el.get("chroma")
            if ch_amt is not None:
                if _is_fin(ch_amt):
                    if not (0.0 <= float(ch_amt) <= 1.0):
                        problems.append(f"{label}: {kind}.chroma={ch_amt} out of range [0, 1]")
                elif isinstance(ch_amt, list) and ch_amt and isinstance(ch_amt[0], list):
                    _check_curve_eases(ch_amt, label, f"{kind}.chroma")
                else:
                    problems.append(f"{label}: {kind}.chroma must be a number in [0, 1] or keyframe curve")
        if kind not in ("screen", "impact") and el.get("impactMode") is not None:
            problems.append(f"{label}: impactMode is only supported on 'screen' or 'impact' layers")
    return {"problems": problems, "warnings": warnings}


def validate_preset(preset: Any, spec: dict[str, Any] | None = None) -> list[str]:
    """Validate an effect preset against the Roblox/Browser parity contract."""
    return check_preset(preset, spec)["problems"]


def _luma(rgb: np.ndarray) -> np.ndarray:
    """Rec.709 luminance in [0, 255] from uint8/float RGB array."""
    return 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]


def _box_mean_2d(arr: np.ndarray, k: int = 8) -> np.ndarray:
    """Fast separable integral-image box mean over k x k windows (no scipy/skimage)."""
    h, w = arr.shape
    if h < k or w < k:
        return np.array([[float(arr.mean())]], dtype=np.float64)
    cs = np.pad(arr.astype(np.float64), ((1, 0), (1, 0)), mode="constant").cumsum(axis=0).cumsum(axis=1)
    win = cs[k:, k:] - cs[:-k, k:] - cs[k:, :-k] + cs[:-k, :-k]
    return win / float(k * k)


def compute_ssim(img_a: np.ndarray, img_b: np.ndarray, window: int = 8) -> float:
    """Compute mean windowed grayscale SSIM in [-1, 1] between two RGB images."""
    a = _luma(img_a.astype(np.float64))
    b = _luma(img_b.astype(np.float64))
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2

    mu_a = _box_mean_2d(a, window)
    mu_b = _box_mean_2d(b, window)
    mu_a2 = mu_a * mu_a
    mu_b2 = mu_b * mu_b
    mu_ab = mu_a * mu_b

    sig_a2 = np.maximum(0.0, _box_mean_2d(a * a, window) - mu_a2)
    sig_b2 = np.maximum(0.0, _box_mean_2d(b * b, window) - mu_b2)
    sig_ab = _box_mean_2d(a * b, window) - mu_ab

    num = (2.0 * mu_ab + c1) * (2.0 * sig_ab + c2)
    den = (mu_a2 + mu_b2 + c1) * (sig_a2 + sig_b2 + c2)
    ssim_map = num / np.maximum(den, 1e-12)
    return float(ssim_map.mean())


def _index_frames(dirpath: str, view: str) -> dict[int, str]:
    """Collect <view>_NNN.(png|jpg) frames keyed by integer frame index."""
    out: dict[int, str] = {}
    pat = re.compile(rf"^{re.escape(view)}_(\d+)\.(png|jpg|jpeg)$", re.IGNORECASE)
    if not os.path.isdir(dirpath):
        return out
    for path in sorted(glob.glob(os.path.join(dirpath, f"{view}_*.*"))):
        m = pat.match(os.path.basename(path))
        if m:
            out[int(m.group(1))] = path
    return out


def _load_eval_rgb(path: str) -> np.ndarray:
    with Image.open(path) as im:
        return np.asarray(im.convert("RGB").resize(EVAL_SIZE, Image.Resampling.BILINEAR), dtype=np.float64)


def _write_diff_strip(pairs: list[tuple[int, np.ndarray, np.ndarray]], out_path: str) -> None:
    """Write a side-by-side Browser | Studio | 3x AbsDiff comparison strip."""
    if not pairs:
        return
    if len(pairs) > 6:
        idxs = [round(k * (len(pairs) - 1) / 5) for k in range(6)]
        pairs = [pairs[i] for i in idxs]
    w, h = EVAL_SIZE
    strip = Image.new("RGB", (w * 3, h * len(pairs)))
    for row, (_, br, st) in enumerate(pairs):
        diff = np.clip(np.abs(br - st) * 3.0, 0, 255).astype(np.uint8)
        strip.paste(Image.fromarray(br.astype(np.uint8)), (0, row * h))
        strip.paste(Image.fromarray(st.astype(np.uint8)), (w, row * h))
        strip.paste(Image.fromarray(diff), (w * 2, row * h))
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    strip.save(out_path)


def compare_frames(
    browser_dir: str,
    studio_dir: str,
    view: str = "cine",
    spec: dict[str, Any] | None = None,
    diff_out: str | None = None,
) -> dict[str, Any]:
    """Compare paired Browser and Studio frames and return parity metrics and problems."""
    if spec is None:
        spec = load_spec()
    thresholds = spec.get("parity_thresholds") or {}
    ratio_min = float(thresholds.get("luminance_ratio_min", 0.72))
    ratio_max = float(thresholds.get("luminance_ratio_max", 1.38))
    p95_max = float(thresholds.get("p95_highlight_delta_max", 32.0))
    clip_max = float(thresholds.get("clipped_white_delta_max", 0.05))
    min_ssim = float(thresholds.get("min_ssim", 0.78))

    br_map = _index_frames(browser_dir, view)
    st_map = _index_frames(studio_dir, view)
    common = sorted(set(br_map) & set(st_map))
    if not common:
        return {
            "problems": [
                f"no paired {view}_NNN frames found (browser={len(br_map)}, studio={len(st_map)})"
            ],
            "metrics": {"paired_frames": 0},
        }

    br_means: list[float] = []
    st_means: list[float] = []
    p95_deltas: list[float] = []
    clip_deltas: list[float] = []
    ssims: list[float] = []
    loaded_pairs: list[tuple[int, np.ndarray, np.ndarray]] = []

    for idx in common:
        br = _load_eval_rgb(br_map[idx])
        st = _load_eval_rgb(st_map[idx])
        loaded_pairs.append((idx, br, st))
        br_l = _luma(br)
        st_l = _luma(st)
        br_means.append(float(br_l.mean()))
        st_means.append(float(st_l.mean()))
        p95_deltas.append(abs(float(np.percentile(br_l, 95)) - float(np.percentile(st_l, 95))))
        br_clip = float(((br[..., 0] >= CLIP_THRESHOLD) & (br[..., 1] >= CLIP_THRESHOLD) & (br[..., 2] >= CLIP_THRESHOLD)).mean())
        st_clip = float(((st[..., 0] >= CLIP_THRESHOLD) & (st[..., 1] >= CLIP_THRESHOLD) & (st[..., 2] >= CLIP_THRESHOLD)).mean())
        clip_deltas.append(abs(br_clip - st_clip))
        ssims.append(compute_ssim(br, st))

    if diff_out:
        _write_diff_strip(loaded_pairs, diff_out)

    mean_br = sum(br_means) / len(br_means)
    mean_st = sum(st_means) / len(st_means)
    lum_ratio = round(mean_br / max(mean_st, 1.0), 4)
    p95_delta = round(max(p95_deltas), 3)
    clip_delta = round(max(clip_deltas), 4)
    mean_ssim = round(sum(ssims) / len(ssims), 4)

    problems: list[str] = []
    if not (ratio_min <= lum_ratio <= ratio_max):
        problems.append(
            f"luminance_ratio {lum_ratio:.3f} outside [{ratio_min}, {ratio_max}] "
            f"(browser={mean_br:.1f}, studio={mean_st:.1f})"
        )
    if p95_delta > p95_max:
        problems.append(f"p95_highlight_delta {p95_delta:.1f} > {p95_max}")
    if clip_delta > clip_max:
        problems.append(f"clipped_white_delta {clip_delta:.4f} > {clip_max}")
    if mean_ssim < min_ssim:
        problems.append(f"mean_ssim {mean_ssim:.4f} < {min_ssim}")

    metrics = {
        "paired_frames": len(common),
        "browser_mean_luma": round(mean_br, 2),
        "studio_mean_luma": round(mean_st, 2),
        "luminance_ratio": lum_ratio,
        "p95_highlight_delta": p95_delta,
        "clipped_white_delta": clip_delta,
        "mean_ssim": mean_ssim,
    }
    return {"problems": problems, "metrics": metrics}


def _verdict(
    status: str,
    summary: str,
    next_action: str,
    problems: list[str],
    metrics: dict[str, Any] | None = None,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "schema": 1,
        "status": status,
        "summary": summary,
        "next_action": next_action,
        "problems": problems,
    }
    if warnings is not None:
        out["warnings"] = warnings
    if metrics is not None:
        out["metrics"] = metrics
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="parity_gate.py")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_preset = sub.add_parser("preset", help="Validate a preset JSON against parity_spec.json")
    p_preset.add_argument("preset_path")
    p_preset.add_argument("--spec", default=DEFAULT_SPEC)

    p_cmp = sub.add_parser("compare", help="Compare Browser vs Studio rendered frames")
    p_cmp.add_argument("browser_dir")
    p_cmp.add_argument("studio_dir")
    p_cmp.add_argument("--view", default="cine")
    p_cmp.add_argument("--spec", default=DEFAULT_SPEC)
    p_cmp.add_argument("--diff-out", default=None)

    ns = parser.parse_args(argv)
    spec = load_spec(ns.spec)

    if ns.cmd == "preset":
        with open(ns.preset_path, encoding="utf-8") as fh:
            preset = json.load(fh)
        checked = check_preset(preset, spec)
        problems = checked["problems"]
        warnings = checked["warnings"]
        ok = len(problems) == 0
        if ok and warnings:
            detail = f"ok ({len(warnings)} warning(s))"
        elif ok:
            detail = "ok"
        else:
            detail = f"{len(problems)} violation(s)" + (f", {len(warnings)} warning(s)" if warnings else "")
        v = _verdict(
            "pass" if ok else "fail",
            f"parity preset {os.path.basename(ns.preset_path)}: {detail}",
            "none" if ok else problems[0],
            problems,
            warnings=warnings,
        )
        print(json.dumps(v))
        return 0 if ok else 1

    res = compare_frames(ns.browser_dir, ns.studio_dir, view=ns.view, spec=spec, diff_out=ns.diff_out)
    problems = res["problems"]
    ok = len(problems) == 0
    m = res["metrics"]
    summary = (
        f"parity compare ({ns.view}, {m.get('paired_frames', 0)} frames): "
        + ("within thresholds" if ok else "; ".join(problems))
    )
    v = _verdict(
        "pass" if ok else "fail",
        summary,
        "none" if ok else "adjust player tonemapping/calibration or preset layers to close the parity gap",
        problems,
        metrics=m,
    )
    print(json.dumps(v))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
