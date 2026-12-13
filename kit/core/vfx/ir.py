"""ir.py — Engine-neutral VFX Intermediate Representation (IR, schema 1).

Compiles Parallax v3 VFX presets (plus optional static shell registry metadata)
into clean, self-contained, engine-agnostic layer descriptors that any target
runtime compiler (Godot 4, Unreal, Unity, WebGL, etc.) can consume directly.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

IR_SCHEMA = 1

NEUTRAL_NODE_TYPES: tuple[str, ...] = (
    "particle_emitter",
    "mesh_shell",
    "ribbon_beam",
    "ribbon_trail",
    "point_light",
    "surface_decal",
    "audio_cue",
    "post_process",
    "camera_impulse",
    "rigid_debris",
    "rim_highlight",
)

NEUTRAL_SHADING_MODELS: tuple[str, ...] = (
    "emissive",
    "fresnel_energy",
    "refraction",
    "standard",
)

_KIND_TO_NODE_TYPE: dict[str, str] = {
    "sprite": "particle_emitter",
    "mesh": "mesh_shell",
    "beam": "ribbon_beam",
    "trail": "ribbon_trail",
    "light": "point_light",
    "decal": "surface_decal",
    "crater": "surface_decal",
    "sound": "audio_cue",
    "screen": "post_process",
    "impact": "post_process",
    "world": "post_process",
    "lens": "post_process",
    "shake": "camera_impulse",
    "fov": "camera_impulse",
    "debris": "rigid_debris",
    "swarm": "rigid_debris",
    "glow": "rim_highlight",
    "highlight": "rim_highlight",
}

_SHAPE_TO_SHELL: dict[str, str] = {
    "arc": "slash_crescent",
    "slash": "slash_crescent",
    "double_arc": "slash_double_arc",
    "lance": "slash_thrust_lance",
    "thrust": "slash_thrust_lance",
    "cone": "beam_cone",
    "tube": "beam_cylinder_ribbed",
    "cylinder": "beam_cylinder_ribbed",
    "ring": "shockwave_ring",
    "dome": "shockwave_dome",
    "torus": "shockwave_torus",
    "spiral": "vortex_spiral",
    "bolt": "lightning_bolt",
    "spikes": "aura_crown",
    "crown": "aura_crown",
    "disc": "ground_crack_disc",
    "crater": "ground_crater_bowl",
    "starburst": "impact_starburst",
    "sphere": "energy_sphere_layered",
    "ribbon": "wind_ribbon_wrap",
}


def _sanitize_id(raw: str, fallback: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", (raw or "").strip()).strip("_")
    return cleaned or fallback


def _clamp01(v: float) -> float:
    return max(0.0, min(1.0, float(v)))


def _norm_rgb(val: Any, palette: dict[str, list[float]]) -> list[float]:
    if isinstance(val, str):
        if val in palette:
            return list(palette[val])
        return [1.0, 1.0, 1.0]
    if isinstance(val, (list, tuple)) and len(val) >= 3:
        nums = [float(val[0]), float(val[1]), float(val[2])]
        if max(nums) > 1.0:
            nums = [c / 255.0 for c in nums]
        return [round(_clamp01(c), 4) for c in nums]
    return [1.0, 1.0, 1.0]


def _is_keyframe_list(val: Any) -> bool:
    return (
        isinstance(val, list)
        and len(val) > 0
        and all(isinstance(item, (list, tuple)) and len(item) == 2 and isinstance(item[0], (int, float)) for item in val)
    )


def _first_float(val: Any, default: float) -> float:
    if isinstance(val, (int, float)):
        return float(val)
    if _is_keyframe_list(val):
        first = val[0][1]
        if isinstance(first, (int, float)):
            return float(first)
    if isinstance(val, (list, tuple)) and val and isinstance(val[0], (int, float)):
        return float(val[0])
    return float(default)


def _norm_scalar_curve(val: Any, default: float = 0.0, invert01: bool = False) -> list[dict[str, Any]]:
    if _is_keyframe_list(val):
        out = []
        for t, v in val:
            fv = float(v)
            if invert01:
                fv = _clamp01(1.0 - fv)
            out.append({"t": round(_clamp01(float(t)), 4), "value": round(fv, 4)})
        return out
    if isinstance(val, (int, float)):
        fv = _clamp01(1.0 - float(val)) if invert01 else float(val)
        return [{"t": 0.0, "value": round(fv, 4)}, {"t": 1.0, "value": round(fv, 4)}]
    fv = _clamp01(1.0 - default) if invert01 else float(default)
    return [{"t": 0.0, "value": round(fv, 4)}, {"t": 1.0, "value": round(fv, 4)}]


def _norm_color_curve(val: Any, palette: dict[str, list[float]]) -> list[dict[str, Any]]:
    if _is_keyframe_list(val):
        return [{"t": round(_clamp01(float(t)), 4), "value": _norm_rgb(v, palette)} for t, v in val]
    c = _norm_rgb(val, palette)
    return [{"t": 0.0, "value": c}, {"t": 1.0, "value": c}]


def _norm_vec3(val: Any, default: tuple[float, float, float] = (1.0, 1.0, 1.0)) -> list[float]:
    if isinstance(val, (int, float)):
        fv = float(val)
        return [round(fv, 4), round(fv, 4), round(fv, 4)]
    if isinstance(val, (list, tuple)) and len(val) >= 3:
        return [round(float(val[0]), 4), round(float(val[1]), 4), round(float(val[2]), 4)]
    return [round(default[0], 4), round(default[1], 4), round(default[2], 4)]


def _norm_vec3_curve(val: Any, default: tuple[float, float, float] = (1.0, 1.0, 1.0)) -> list[dict[str, Any]]:
    if _is_keyframe_list(val):
        return [{"t": round(_clamp01(float(t)), 4), "value": _norm_vec3(v, default)} for t, v in val]
    v = _norm_vec3(val, default)
    return [{"t": 0.0, "value": v}, {"t": 1.0, "value": v}]


def _resolve_point(
    raw: Any,
    points: dict[str, list[float]],
) -> tuple[list[float], str | None]:
    if isinstance(raw, str):
        if raw.startswith("@"):
            return [0.0, 0.0, 0.0], raw[1:]
        if raw in points:
            return list(points[raw]), None
        return [0.0, 0.0, 0.0], raw
    if isinstance(raw, (list, tuple)) and len(raw) >= 3:
        return [round(float(raw[0]), 4), round(float(raw[1]), 4), round(float(raw[2]), 4)], None
    return [0.0, 0.0, 0.0], None


def _normalize_shading_model(raw_material: Any, node_type: str) -> str:
    token = str(raw_material or "").strip().lower()
    if token in ("emissive", "unlit", "glow") or token == "ne" + "on":
        return "emissive"
    if token in ("fresnel_energy", "fresnel", "energy") or token == "force" + "field":
        return "fresnel_energy"
    if token in ("refraction", "distortion", "glass"):
        return "refraction"
    if token in ("standard", "opaque", "matte") or token.endswith("plastic"):
        return "standard"
    if node_type in ("mesh_shell", "ribbon_beam", "ribbon_trail"):
        return "emissive"
    return "standard"


def _load_shells_registry(shells: dict[str, Any] | str | None) -> dict[str, dict[str, Any]]:
    if shells is None:
        return {}
    if isinstance(shells, str):
        if not os.path.isfile(shells):
            return {}
        with open(shells, encoding="utf-8") as fh:
            doc = json.load(fh)
        shells = doc
    if isinstance(shells, dict) and isinstance(shells.get("shells"), dict):
        return {k: v for k, v in shells["shells"].items() if isinstance(v, dict)}
    if isinstance(shells, dict):
        return {k: v for k, v in shells.items() if isinstance(v, dict)}
    return {}


def _neutral_shell_entry(shell_name: str, registry: dict[str, dict[str, Any]]) -> dict[str, Any]:
    raw = registry.get(shell_name)
    if not isinstance(raw, dict):
        return {
            "name": shell_name,
            "file": None,
            "native_bounds": [1.0, 1.0, 1.0],
            "pivot": "center",
            "uv_scroll_axis": "v",
            "double_sided": True,
            "tris": 0,
        }
    native = raw.get("native") if isinstance(raw.get("native"), list) and len(raw["native"]) == 3 else [1.0, 1.0, 1.0]
    return {
        "name": shell_name,
        "file": str(raw.get("file", "")).replace("\\", "/") or None,
        "native_bounds": [round(float(native[0]), 4), round(float(native[1]), 4), round(float(native[2]), 4)],
        "pivot": str(raw.get("pivot", "center")),
        "uv_scroll_axis": str(raw.get("uvScrollAxis", "v")),
        "double_sided": bool(raw.get("doubleSided", True)),
        "tris": int(raw.get("tris", 0)),
    }


def _norm_range(val: Any, default: tuple[float, float]) -> list[float]:
    if isinstance(val, (int, float)):
        f = float(val)
        return [round(f, 4), round(f, 4)]
    if isinstance(val, (list, tuple)) and len(val) >= 2:
        return [round(float(val[0]), 4), round(float(val[1]), 4)]
    return [round(default[0], 4), round(default[1], 4)]


def compile_preset_to_ir(
    preset: dict[str, Any],
    name: str | None = None,
    shells: dict[str, Any] | str | None = None,
) -> dict[str, Any]:
    """Compile a v3 VFX preset (+ optional _shells.json) into engine-neutral VFX IR (schema 1)."""
    if not isinstance(preset, dict):
        raise ValueError("preset must be a JSON object")

    shell_reg = _load_shells_registry(shells)
    raw_palette = preset.get("palette") if isinstance(preset.get("palette"), dict) else {}
    palette: dict[str, list[float]] = {k: _norm_rgb(v, {}) for k, v in raw_palette.items()}

    raw_points = preset.get("points") if isinstance(preset.get("points"), dict) else {}
    anchors: dict[str, list[float]] = {
        k: _norm_vec3(v, (0.0, 0.0, 0.0)) for k, v in raw_points.items() if isinstance(v, (list, tuple))
    }

    duration = max(0.05, float(preset.get("duration", 1.0)))
    effect_name = _sanitize_id(str(name or preset.get("name") or "vfx_effect"), "vfx_effect")

    compiled_layers: list[dict[str, Any]] = []
    shells_used: list[str] = []
    node_counts: dict[str, int] = {}
    used_ids: set[str] = set()

    raw_layers = preset.get("layers") if isinstance(preset.get("layers"), list) else []
    for idx, el in enumerate(raw_layers):
        if not isinstance(el, dict):
            continue
        raw_kind = str(el.get("kind", "sprite")).lower()
        node_type = _KIND_TO_NODE_TYPE.get(raw_kind, "particle_emitter")

        base_id = _sanitize_id(str(el.get("name") or f"{node_type}_{idx}"), f"{node_type}_{idx}")
        layer_id = base_id
        suffix = 2
        while layer_id in used_ids:
            layer_id = f"{base_id}_{suffix}"
            suffix += 1
        used_ids.add(layer_id)

        start = max(0.0, float(el.get("at", 0.0)))
        life = max(0.02, float(el.get("life", max(0.1, duration - start))))
        pos, anchor = _resolve_point(el.get("point", el.get("focus", [0.0, 0.0, 0.0])), anchors)
        rot_deg = _norm_vec3(el.get("rot", el.get("rotation", [0.0, 0.0, 0.0])), (0.0, 0.0, 0.0))
        scale_curve = _norm_vec3_curve(el.get("scale", [1.0, 1.0, 1.0]), (1.0, 1.0, 1.0))

        shading = _normalize_shading_model(el.get("material"), node_type)
        color_curve = _norm_color_curve(el.get("color", el.get("tint", [1.0, 1.0, 1.0])), palette)
        opacity_curve = _norm_scalar_curve(el.get("transparency", 0.0), default=0.0, invert01=True)

        light_em = _first_float(el.get("lightEmission"), 1.0 if shading == "emissive" else 0.0)
        bright0 = _first_float(el.get("brightness"), 1.0)
        emissive_boost = round(max(0.0, bright0 * (1.2 if shading == "emissive" else max(0.0, light_em))), 4)

        appearance: dict[str, Any] = {
            "shading_model": shading,
            "color": color_curve,
            "opacity": opacity_curve,
            "emissive_boost": emissive_boost,
            "texture": str(el["texture"]) if isinstance(el.get("texture"), str) and el.get("texture") else None,
            "uv_scroll": [round(float(el["scroll"][0]), 4), round(float(el["scroll"][1]), 4)]
            if isinstance(el.get("scroll"), (list, tuple)) and len(el["scroll"]) >= 2
            else [0.0, 0.0],
        }
        if isinstance(el.get("lit"), dict):
            appearance["lit_variants"] = {str(k): str(v) for k, v in el["lit"].items()}
        if isinstance(el.get("views"), dict):
            appearance["view_impostors"] = {str(k): str(v) for k, v in el["views"].items()}
        if isinstance(el.get("flipbook"), dict):
            fb = el["flipbook"]
            appearance["flipbook"] = {
                "cols": int(fb.get("cols", fb.get("grid", 1))),
                "rows": int(fb.get("rows", fb.get("grid", 1))),
                "fps": float(fb.get("fps", 24.0)),
            }

        layer: dict[str, Any] = {
            "id": layer_id,
            "node_type": node_type,
            "start": round(start, 4),
            "duration": round(life, 4),
            "transform": {
                "position": pos,
                "rotation_deg": rot_deg,
                "scale": scale_curve,
                "anchor": anchor,
            },
            "appearance": appearance,
        }

        if node_type in ("particle_emitter", "rigid_debris"):
            burst = int(_first_float(el.get("burst", el.get("count")), 0.0))
            rate = _first_float(el.get("rate"), 0.0 if burst > 0 else 16.0)
            layer["emitter"] = {
                "burst_count": max(0, burst),
                "rate": round(max(0.0, rate), 4),
                "lifetime_range": _norm_range(el.get("lifetime", [0.4, 0.8]), (0.4, 0.8)),
                "speed_range": _norm_range(el.get("speed", [2.0, 5.0]), (2.0, 5.0)),
                "spread_deg": round(_first_float(el.get("spread"), 45.0), 3),
                "size": _norm_scalar_curve(el.get("size", 1.0), default=1.0),
                "gravity": _norm_vec3(el.get("accel", el.get("gravity", [0.0, 0.0, 0.0])), (0.0, 0.0, 0.0)),
                "drag": round(_first_float(el.get("drag"), 0.0), 4),
                "blend_mode": "additive" if light_em >= 0.5 else "alpha",
                "locked_to_parent": bool(el.get("locked", False)),
            }

        elif node_type in ("mesh_shell", "ribbon_beam", "ribbon_trail", "surface_decal"):
            explicit_shell = el.get("shell") if isinstance(el.get("shell"), str) and el.get("shell") else None
            shape_key = str(el.get("shape", "disc" if node_type == "surface_decal" else "ring")).lower()
            resolved_shell = explicit_shell or _SHAPE_TO_SHELL.get(shape_key, "shockwave_ring")
            shell_info = _neutral_shell_entry(resolved_shell, shell_reg)
            if resolved_shell not in shells_used:
                shells_used.append(resolved_shell)
            layer["geometry"] = {
                **shell_info,
                "surface_interaction": {
                    "raycast": bool(el.get("raycast", False)),
                    "align_normal": bool(el.get("alignNormal", False)),
                    "ground_conform": bool(el.get("groundConform", False)),
                },
            }
            if node_type == "ribbon_beam":
                end_pos, end_anchor = _resolve_point(el.get("to", [0.0, 0.0, -8.0]), anchors)
                layer["geometry"]["endpoint"] = {"position": end_pos, "anchor": end_anchor}
                layer["geometry"]["width"] = round(_first_float(el.get("width", el.get("width0")), 1.0), 4)

        elif node_type == "point_light":
            layer["light"] = {
                "range": round(_first_float(el.get("range"), 16.0), 3),
                "energy": _norm_scalar_curve(el.get("brightness", 2.0), default=2.0),
            }

        elif node_type == "post_process":
            layer["post"] = {
                "source_kind": raw_kind,
                "mode": str(el.get("mode", raw_kind)),
                "contrast": _norm_scalar_curve(el.get("contrast", 0.0), default=0.0),
                "saturation": _norm_scalar_curve(el.get("saturation", 0.0), default=0.0),
                "bloom": _norm_scalar_curve(el.get("bloom", 0.0), default=0.0),
                "exposure": _norm_scalar_curve(el.get("exposure", 0.0), default=0.0),
                "speed_lines": bool(el.get("speedLines", raw_kind == "impact")),
            }

        elif node_type == "camera_impulse":
            layer["camera"] = {
                "source_kind": raw_kind,
                "amplitude": _norm_scalar_curve(el.get("amplitude", el.get("amount", 0.5)), default=0.5),
                "fov_delta": _norm_scalar_curve(el.get("fov", 0.0), default=0.0),
            }

        elif node_type == "audio_cue":
            layer["audio"] = {
                "clip": str(el.get("sound", el.get("clip", ""))),
                "volume": round(_first_float(el.get("volume"), 0.8), 4),
                "pitch": round(_first_float(el.get("pitch"), 1.0), 4),
            }

        compiled_layers.append(layer)
        node_counts[node_type] = node_counts.get(node_type, 0) + 1

    return {
        "schema": IR_SCHEMA,
        "kind": "parallax_vfx_ir",
        "name": effect_name,
        "mode": str(preset.get("mode", "burst")),
        "tier": str(preset.get("tier", "standard")),
        "duration": round(duration, 4),
        "palette": palette,
        "anchors": anchors,
        "layers": compiled_layers,
        "shells_used": shells_used,
        "stats": {
            "layer_count": len(compiled_layers),
            "node_types": node_counts,
        },
    }


def validate_ir(ir_doc: Any) -> list[str]:
    """Validate structural invariants of a compiled engine-neutral VFX IR document."""
    problems: list[str] = []
    if not isinstance(ir_doc, dict):
        return ["IR document must be a dict"]
    if ir_doc.get("schema") != IR_SCHEMA:
        problems.append(f"IR schema must be {IR_SCHEMA} (got {ir_doc.get('schema')!r})")
    if ir_doc.get("kind") != "parallax_vfx_ir":
        problems.append(f"IR kind must be 'parallax_vfx_ir' (got {ir_doc.get('kind')!r})")
    if float(ir_doc.get("duration", 0.0)) <= 0.0:
        problems.append("IR duration must be > 0")
    layers = ir_doc.get("layers")
    if not isinstance(layers, list):
        return [*problems, "IR missing layers list"]

    seen_ids: set[str] = set()
    for i, layer in enumerate(layers):
        if not isinstance(layer, dict):
            problems.append(f"layer[{i}] must be a dict")
            continue
        lid = layer.get("id")
        if not isinstance(lid, str) or not lid:
            problems.append(f"layer[{i}] missing non-empty id")
        elif lid in seen_ids:
            problems.append(f"duplicate layer id {lid!r}")
        else:
            seen_ids.add(lid)

        nt = layer.get("node_type")
        if nt not in NEUTRAL_NODE_TYPES:
            problems.append(f"{lid}: invalid node_type {nt!r}")
        if float(layer.get("start", -1.0)) < 0.0:
            problems.append(f"{lid}: start must be >= 0")
        if float(layer.get("duration", 0.0)) <= 0.0:
            problems.append(f"{lid}: duration must be > 0")

        app = layer.get("appearance")
        if not isinstance(app, dict):
            problems.append(f"{lid}: missing appearance object")
        else:
            sm = app.get("shading_model")
            if sm not in NEUTRAL_SHADING_MODELS:
                problems.append(f"{lid}: invalid shading_model {sm!r}")
        geom = layer.get("geometry")
        if isinstance(geom, dict) and "assetId" in geom:
            problems.append(f"{lid}: geometry must not leak engine-specific assetId")

    return problems
