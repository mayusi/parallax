"""compiler.py — Godot 4 VFX scene (.tscn) and ShaderMaterial (.tres) compiler.

Consumes the engine-neutral VFX IR (kit/core/vfx/ir.py, schema 1) and compiles it
into plain-text Godot 4 .tscn scenes (GPUParticles3D, MeshInstance3D, OmniLight3D,
AudioStreamPlayer3D, AnimationPlayer tracks) paired with .tres ShaderMaterial
resources. Output is syntactically verifiable without requiring Godot installed.

Usage:
  python -m kit.engines.godot.vfx.compiler <preset.json> --out <dir> [--shells assets/effects/_shells.json]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from typing import Any

from kit.core.vfx.ir import compile_preset_to_ir, validate_ir


def _pascal(name: str, fallback: str = "Layer") -> str:
    parts = [p for p in re.split(r"[^a-zA-Z0-9]+", name or "") if p]
    if not parts:
        return fallback
    out = "".join(p[0].upper() + p[1:] for p in parts)
    if out[0].isdigit():
        out = f"N{out}"
    return out


def _fmt_f(v: float) -> str:
    s = f"{float(v):.4f}".rstrip("0").rstrip(".")
    return "0.0" if s in ("", "-0") else (s if "." in s else f"{s}.0")


def _fmt_vec3(v: list[float] | tuple[float, float, float]) -> str:
    return f"Vector3({_fmt_f(v[0])}, {_fmt_f(v[1])}, {_fmt_f(v[2])})"


def _fmt_vec2(v: list[float] | tuple[float, float]) -> str:
    return f"Vector2({_fmt_f(v[0])}, {_fmt_f(v[1])})"


def _fmt_color(rgb: list[float], alpha: float = 1.0) -> str:
    return f"Color({_fmt_f(rgb[0])}, {_fmt_f(rgb[1])}, {_fmt_f(rgb[2])}, {_fmt_f(alpha)})"


def _euler_to_basis(rot_deg: list[float]) -> tuple[float, ...]:
    rx, ry, rz = (math.radians(float(a)) for a in rot_deg[:3])
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    # YXZ Euler rotation matrix matching Godot 3D basis convention
    m00 = cy * cz + sy * sx * sz
    m01 = cz * sy * sx - cy * sz
    m02 = cx * sy
    m10 = cx * sz
    m11 = cx * cz
    m12 = -sx
    m20 = -sy * cz + cy * sx * sz
    m21 = cy * cz * sx + sy * sz
    m22 = cy * cx
    return (m00, m01, m02, m10, m11, m12, m20, m21, m22)


def _fmt_transform3d(pos: list[float], rot_deg: list[float]) -> str:
    b = _euler_to_basis(rot_deg)
    vals = [_fmt_f(x) for x in (*b, pos[0], pos[1], pos[2])]
    return f"Transform3D({', '.join(vals)})"


def _shader_code_for_model(shading_model: str) -> str:
    if shading_model == "fresnel_energy":
        return (
            "shader_type spatial;\n"
            "render_mode unshaded, cull_disabled, blend_add, depth_draw_opaque;\n"
            "uniform vec4 albedo_color : source_color = vec4(1.0);\n"
            "uniform float emissive_boost = 1.6;\n"
            "uniform float opacity = 1.0;\n"
            "uniform float fresnel_power = 2.6;\n"
            "uniform vec2 uv_scroll = vec2(0.0, 0.0);\n"
            "void fragment() {\n"
            "    vec2 uv = UV + uv_scroll * TIME;\n"
            "    float rim = pow(1.0 - abs(dot(NORMAL, VIEW)), fresnel_power);\n"
            "    ALBEDO = albedo_color.rgb * emissive_boost * (0.35 + 0.65 * rim);\n"
            "    ALPHA = clamp(opacity * albedo_color.a * (0.25 + 0.75 * rim), 0.0, 1.0);\n"
            "}\n"
        )
    if shading_model == "refraction":
        return (
            "shader_type spatial;\n"
            "render_mode unshaded, cull_disabled, blend_mix;\n"
            "uniform sampler2D screen_tex : hint_screen_texture, repeat_disable, filter_linear_mipmap;\n"
            "uniform vec4 albedo_color : source_color = vec4(0.92, 0.96, 1.0, 1.0);\n"
            "uniform float opacity = 0.25;\n"
            "uniform float refraction_strength = 0.035;\n"
            "uniform vec2 uv_scroll = vec2(0.0, 0.0);\n"
            "void fragment() {\n"
            "    float rim = pow(1.0 - abs(dot(NORMAL, VIEW)), 2.0);\n"
            "    vec2 offset = NORMAL.xy * refraction_strength * rim;\n"
            "    vec3 refr = texture(screen_tex, SCREEN_UV + offset).rgb;\n"
            "    ALBEDO = mix(refr, albedo_color.rgb, 0.15 * rim);\n"
            "    ALPHA = clamp(opacity + 0.35 * rim, 0.0, 1.0);\n"
            "}\n"
        )
    if shading_model == "standard":
        return (
            "shader_type spatial;\n"
            "render_mode cull_disabled, blend_mix;\n"
            "uniform vec4 albedo_color : source_color = vec4(1.0);\n"
            "uniform float opacity = 1.0;\n"
            "uniform vec2 uv_scroll = vec2(0.0, 0.0);\n"
            "void fragment() {\n"
            "    vec2 uv = UV + uv_scroll * TIME;\n"
            "    ALBEDO = albedo_color.rgb;\n"
            "    ALPHA = clamp(opacity * albedo_color.a, 0.0, 1.0);\n"
            "}\n"
        )
    # Default: "emissive"
    return (
        "shader_type spatial;\n"
        "render_mode unshaded, cull_disabled, blend_mix;\n"
        "uniform vec4 albedo_color : source_color = vec4(1.0);\n"
        "uniform float emissive_boost = 1.4;\n"
        "uniform float opacity = 1.0;\n"
        "uniform vec2 uv_scroll = vec2(0.0, 0.0);\n"
        "void fragment() {\n"
        "    vec2 uv = UV + uv_scroll * TIME;\n"
        "    ALBEDO = albedo_color.rgb * emissive_boost;\n"
        "    ALPHA = clamp(opacity * albedo_color.a, 0.0, 1.0);\n"
        "}\n"
    )


def _escape_gd_string(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _build_shader_material_tres(
    mat_id: str,
    shading_model: str,
    color_rgb: list[float],
    opacity: float,
    emissive_boost: float,
    uv_scroll: list[float],
) -> str:
    shader_sub_id = f"Shader_{mat_id}"
    code = _escape_gd_string(_shader_code_for_model(shading_model))
    lines = [
        '[gd_resource type="ShaderMaterial" load_steps=2 format=3]',
        "",
        f'[sub_resource type="Shader" id="{shader_sub_id}"]',
        f'code = "{code}"',
        "",
        "[resource]",
        "render_priority = 0",
        f'shader = SubResource("{shader_sub_id}")',
        f"shader_parameter/albedo_color = {_fmt_color(color_rgb, 1.0)}",
        f"shader_parameter/opacity = {_fmt_f(opacity)}",
        f"shader_parameter/uv_scroll = {_fmt_vec2(uv_scroll)}",
    ]
    if shading_model in ("emissive", "fresnel_energy"):
        lines.append(f"shader_parameter/emissive_boost = {_fmt_f(max(0.1, emissive_boost))}")
    if shading_model == "fresnel_energy":
        lines.append("shader_parameter/fresnel_power = 2.6")
    if shading_model == "refraction":
        lines.append("shader_parameter/refraction_strength = 0.035")
    return "\n".join(lines) + "\n"


def _res_path(path: str, res_prefix: str = "res://") -> str:
    norm = path.replace("\\", "/").lstrip("./")
    if norm.startswith("res://"):
        return norm
    return f"{res_prefix.rstrip('/')}/{norm}"


def _sample_first(curve: list[dict[str, Any]], default: Any) -> Any:
    if isinstance(curve, list) and curve and isinstance(curve[0], dict) and "value" in curve[0]:
        return curve[0]["value"]
    return default


def _emit_track(track_idx: int, node_path: str, times: list[float], values: list[str], update: int = 0) -> list[str]:
    t_str = ", ".join(_fmt_f(t) for t in times)
    tr_str = ", ".join("1" for _ in times)
    v_str = ", ".join(values)
    return [
        f'tracks/{track_idx}/type = "value"',
        f"tracks/{track_idx}/imported = false",
        f"tracks/{track_idx}/enabled = true",
        f'tracks/{track_idx}/path = NodePath("{node_path}")',
        f"tracks/{track_idx}/interp = 1",
        f"tracks/{track_idx}/loop_wrap = true",
        f"tracks/{track_idx}/keys = {{",
        f'"times": PackedFloat32Array({t_str}),',
        f'"transitions": PackedFloat32Array({tr_str}),',
        f'"update": {update},',
        f'"values": [{v_str}]',
        "}",
    ]


def compile_ir_to_godot(
    ir_doc: dict[str, Any],
    out_dir: str | None = None,
    res_prefix: str = "res://",
) -> dict[str, Any]:
    """Compile a validated neutral VFX IR document into Godot 4 .tscn and .tres text assets."""
    ir_problems = validate_ir(ir_doc)
    if ir_problems:
        raise ValueError(f"invalid VFX IR: {'; '.join(ir_problems)}")

    effect_name = str(ir_doc["name"])
    root_node = _pascal(effect_name, "VfxEffect")
    layers = ir_doc.get("layers", [])
    duration = max(
        float(ir_doc["duration"]),
        max((float(l.get("start", 0.0)) + float(l.get("duration", 0.0)) for l in layers), default=0.0),
    )

    ext_resources: list[tuple[str, str, str]] = []  # (id, type, res_path)
    ext_by_key: dict[tuple[str, str], str] = {}
    sub_resources: list[tuple[str, str, list[str]]] = []  # (id, type, body_lines)
    nodes: list[tuple[str, str, str | None, list[str]]] = [(root_node, "Node3D", None, [])]
    anim_tracks: list[list[str]] = []
    tres_files: dict[str, str] = {}  # filename -> text

    def add_ext(res_type: str, res_path: str) -> str:
        key = (res_type, res_path)
        if key in ext_by_key:
            return ext_by_key[key]
        eid = f"ext_{len(ext_resources) + 1}"
        ext_resources.append((eid, res_type, res_path))
        ext_by_key[key] = eid
        return eid

    def add_sub(res_type: str, prefix: str, body: list[str]) -> str:
        sid = f"{prefix}_{len(sub_resources) + 1}"
        sub_resources.append((sid, res_type, body))
        return sid

    for idx, layer in enumerate(layers):
        lid = str(layer["id"])
        node_name = _pascal(lid, f"Layer{idx + 1}")
        node_type = layer["node_type"]
        start = float(layer["start"])
        life = float(layer["duration"])
        end = min(duration, start + life)
        tr = layer["transform"]
        pos = tr["position"]
        rot = tr["rotation_deg"]
        scale_curve = tr["scale"]
        app = layer["appearance"]
        shading = app["shading_model"]
        color0 = _sample_first(app["color"], [1.0, 1.0, 1.0])
        opacity0 = float(_sample_first(app["opacity"], 1.0))
        emissive_boost = float(app.get("emissive_boost", 1.0))
        uv_scroll = app.get("uv_scroll", [0.0, 0.0])

        # Build .tres ShaderMaterial for renderable layers
        mat_ext_id: str | None = None
        if node_type in ("mesh_shell", "ribbon_beam", "ribbon_trail", "surface_decal", "particle_emitter", "rigid_debris"):
            mat_fname = f"{effect_name}_{lid}.tres"
            tres_files[mat_fname] = _build_shader_material_tres(
                mat_id=lid,
                shading_model=shading,
                color_rgb=color0,
                opacity=opacity0,
                emissive_boost=emissive_boost,
                uv_scroll=uv_scroll,
            )
            mat_ext_id = add_ext("ShaderMaterial", _res_path(mat_fname, res_prefix))

        if node_type in ("mesh_shell", "ribbon_beam", "ribbon_trail", "surface_decal"):
            geom = layer.get("geometry") or {}
            obj_file = geom.get("file")
            if obj_file:
                mesh_ref = f'ExtResource("{add_ext("Mesh", _res_path(obj_file, res_prefix))}")'
            else:
                mesh_sub_id = add_sub("BoxMesh" if node_type == "ribbon_beam" else "QuadMesh", "Mesh", ["size = Vector2(1.0, 1.0)"] if node_type != "ribbon_beam" else ["size = Vector3(1.0, 1.0, 4.0)"])
                mesh_ref = f'SubResource("{mesh_sub_id}")'

            props = [
                f"transform = {_fmt_transform3d(pos, rot)}",
                f"mesh = {mesh_ref}",
                f'material_override = ExtResource("{mat_ext_id}")',
                "cast_shadow = 0",
            ]
            nodes.append((node_name, "MeshInstance3D", ".", props))

            # Visibility track
            vis_times = [0.0, start, end] if start > 0.0 else [0.0, end]
            vis_vals = ["false", "true", "false"] if start > 0.0 else ["true", "false"]
            anim_tracks.append(_emit_track(len(anim_tracks), f"{node_name}:visible", vis_times, vis_vals, update=1))

            # Scale track from IR curve
            s_times = [round(start + float(kf["t"]) * life, 4) for kf in scale_curve]
            s_vals = [_fmt_vec3(kf["value"]) for kf in scale_curve]
            if s_times:
                anim_tracks.append(_emit_track(len(anim_tracks), f"{node_name}:scale", s_times, s_vals, update=0))

            # Shader opacity track
            op_curve = app["opacity"]
            o_times = [round(start + float(kf["t"]) * life, 4) for kf in op_curve]
            o_vals = [_fmt_f(float(kf["value"])) for kf in op_curve]
            if o_times:
                anim_tracks.append(
                    _emit_track(
                        len(anim_tracks),
                        f"{node_name}:material_override:shader_parameter/opacity",
                        o_times,
                        o_vals,
                        update=0,
                    )
                )

        elif node_type in ("particle_emitter", "rigid_debris"):
            em = layer.get("emitter") or {}
            burst = int(em.get("burst_count", 0))
            rate = float(em.get("rate", 16.0))
            lt_range = em.get("lifetime_range", [0.4, 0.8])
            sp_range = em.get("speed_range", [2.0, 5.0])
            grav = em.get("gravity", [0.0, 0.0, 0.0])
            spread = float(em.get("spread_deg", 45.0))
            amount = max(1, burst if burst > 0 else int(round(max(4.0, rate * life))))
            avg_lt = max(0.05, 0.5 * (float(lt_range[0]) + float(lt_range[1])))
            size0 = float(_sample_first(em.get("size", []), 1.0))

            ppm_body = [
                f"spread = {_fmt_f(spread)}",
                f"initial_velocity_min = {_fmt_f(float(sp_range[0]))}",
                f"initial_velocity_max = {_fmt_f(float(sp_range[1]))}",
                f"gravity = {_fmt_vec3(grav)}",
                f"scale_min = {_fmt_f(max(0.05, size0 * 0.8))}",
                f"scale_max = {_fmt_f(max(0.05, size0 * 1.2))}",
                f"color = {_fmt_color(color0, opacity0)}",
            ]
            ppm_id = add_sub("ParticleProcessMaterial", "ParticleProcessMaterial", ppm_body)
            quad_body = [
                f'material = ExtResource("{mat_ext_id}")',
                f"size = Vector2({_fmt_f(max(0.1, size0))}, {_fmt_f(max(0.1, size0))})",
            ]
            quad_id = add_sub("QuadMesh", "QuadMesh", quad_body)

            props = [
                f"transform = {_fmt_transform3d(pos, rot)}",
                "emitting = false",
                f"amount = {amount}",
                f"lifetime = {_fmt_f(avg_lt)}",
                f"one_shot = {'true' if burst > 0 else 'false'}",
                f"explosiveness = {_fmt_f(0.95 if burst > 0 else 0.1)}",
                f'process_material = SubResource("{ppm_id}")',
                f'draw_pass_1 = SubResource("{quad_id}")',
            ]
            nodes.append((node_name, "GPUParticles3D", ".", props))

            em_times = [0.0, start, end] if start > 0.0 else [0.0, end]
            em_vals = ["false", "true", "false"] if start > 0.0 else ["true", "false"]
            anim_tracks.append(_emit_track(len(anim_tracks), f"{node_name}:emitting", em_times, em_vals, update=1))

        elif node_type == "point_light":
            lt = layer.get("light") or {}
            energy_curve = lt.get("energy", [{"t": 0.0, "value": 2.0}, {"t": 1.0, "value": 0.0}])
            energy0 = float(_sample_first(energy_curve, 2.0))
            props = [
                f"transform = {_fmt_transform3d(pos, rot)}",
                f"light_color = {_fmt_color(color0, 1.0)}",
                f"light_energy = {_fmt_f(energy0)}",
                f"omni_range = {_fmt_f(float(lt.get('range', 16.0)))}",
            ]
            nodes.append((node_name, "OmniLight3D", ".", props))
            e_times = [round(start + float(kf["t"]) * life, 4) for kf in energy_curve]
            e_vals = [_fmt_f(float(kf["value"])) for kf in energy_curve]
            anim_tracks.append(_emit_track(len(anim_tracks), f"{node_name}:light_energy", e_times, e_vals, update=0))

        elif node_type == "audio_cue":
            au = layer.get("audio") or {}
            vol = max(0.001, float(au.get("volume", 0.8)))
            vol_db = round(20.0 * math.log10(vol), 3)
            props = [
                f"transform = {_fmt_transform3d(pos, rot)}",
                f"volume_db = {_fmt_f(vol_db)}",
                f"pitch_scale = {_fmt_f(float(au.get('pitch', 1.0)))}",
            ]
            nodes.append((node_name, "AudioStreamPlayer3D", ".", props))
            p_times = [0.0, start] if start > 0.0 else [0.0]
            p_vals = ["false", "true"] if start > 0.0 else ["true"]
            anim_tracks.append(_emit_track(len(anim_tracks), f"{node_name}:playing", p_times, p_vals, update=1))

        else:
            # Post-process / camera impulse / rim highlight metadata marker node
            props = [
                f"transform = {_fmt_transform3d(pos, rot)}",
                f'metadata/vfx_node_type = "{node_type}"',
                f"metadata/vfx_start = {_fmt_f(start)}",
                f"metadata/vfx_duration = {_fmt_f(life)}",
            ]
            nodes.append((node_name, "Node3D", ".", props))

    # Build Animation + AnimationLibrary + AnimationPlayer
    anim_body = [
        'resource_name = "play"',
        f"length = {_fmt_f(duration)}",
    ]
    for track_lines in anim_tracks:
        anim_body.extend(track_lines)
    anim_id = add_sub("Animation", "Animation", anim_body)
    lib_body = [
        "_data = {",
        f'&"play": SubResource("{anim_id}")',
        "}",
    ]
    lib_id = add_sub("AnimationLibrary", "AnimationLibrary", lib_body)
    nodes.append(
        (
            "AnimationPlayer",
            "AnimationPlayer",
            ".",
            [
                "libraries = {",
                f'&"": SubResource("{lib_id}")',
                "}",
                'autoplay = "play"',
            ],
        )
    )

    load_steps = len(ext_resources) + len(sub_resources) + 1
    tscn_lines: list[str] = [f"[gd_scene load_steps={load_steps} format=3]", ""]

    for eid, rtype, rpath in ext_resources:
        tscn_lines.append(f'[ext_resource type="{rtype}" path="{rpath}" id="{eid}"]')
    if ext_resources:
        tscn_lines.append("")

    for sid, rtype, body in sub_resources:
        tscn_lines.append(f'[sub_resource type="{rtype}" id="{sid}"]')
        tscn_lines.extend(body)
        tscn_lines.append("")

    for nname, ntype, parent, props in nodes:
        if parent is None:
            tscn_lines.append(f'[node name="{nname}" type="{ntype}"]')
        else:
            tscn_lines.append(f'[node name="{nname}" type="{ntype}" parent="{parent}"]')
        tscn_lines.extend(props)
        tscn_lines.append("")

    tscn_text = "\n".join(tscn_lines).rstrip() + "\n"
    tscn_name = f"{effect_name}.tscn"

    written_files: dict[str, str] = {}
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        tscn_path = os.path.join(out_dir, tscn_name).replace("\\", "/")
        with open(tscn_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(tscn_text)
        written_files["scene"] = tscn_path
        written_mats: dict[str, str] = {}
        for fname, content in tres_files.items():
            fpath = os.path.join(out_dir, fname).replace("\\", "/")
            with open(fpath, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(content)
            written_mats[fname] = fpath
        written_files["materials"] = written_mats  # type: ignore[assignment]

    return {
        "schema": 1,
        "engine": "godot4",
        "scene_name": tscn_name,
        "tscn": tscn_text,
        "materials": tres_files,
        "files": written_files,
        "stats": {
            "ext_resources": len(ext_resources),
            "sub_resources": len(sub_resources),
            "nodes": len(nodes),
            "animation_tracks": len(anim_tracks),
        },
    }


def compile_preset_to_godot(
    preset: dict[str, Any],
    name: str | None = None,
    shells: dict[str, Any] | str | None = None,
    out_dir: str | None = None,
    res_prefix: str = "res://",
) -> dict[str, Any]:
    """End-to-end helper: compile a v3 preset -> neutral IR -> Godot 4 .tscn + .tres."""
    ir_doc = compile_preset_to_ir(preset, name=name, shells=shells)
    out = compile_ir_to_godot(ir_doc, out_dir=out_dir, res_prefix=res_prefix)
    out["ir"] = ir_doc
    return out


def validate_godot_tres(text: str) -> list[str]:
    """Syntactically validate a plain-text Godot 4 .tres ShaderMaterial without Godot installed."""
    problems: list[str] = []
    if not isinstance(text, str) or not text.strip():
        return ["empty .tres content"]
    header = re.search(r'^\[gd_resource\s+type="([^"]+)"(?:\s+load_steps=(\d+))?\s+format=3\]', text, re.MULTILINE)
    if not header:
        problems.append("missing valid Godot 4 [gd_resource ... format=3] header")
        return problems
    declared_steps = int(header.group(2)) if header.group(2) else 1
    ext_ids = set(re.findall(r'^\[ext_resource\s+[^\]]*id="([^"]+)"\]', text, re.MULTILINE))
    sub_ids = set(re.findall(r'^\[sub_resource\s+[^\]]*id="([^"]+)"\]', text, re.MULTILINE))
    expected_steps = len(ext_ids) + len(sub_ids) + 1
    if declared_steps != expected_steps:
        problems.append(f"load_steps={declared_steps} does not match expected {expected_steps}")
    if "[resource]" not in text:
        problems.append("missing [resource] section")
    for ref in re.findall(r'SubResource\("([^"]+)"\)', text):
        if ref not in sub_ids:
            problems.append(f"unresolved SubResource({ref!r})")
    for ref in re.findall(r'ExtResource\("([^"]+)"\)', text):
        if ref not in ext_ids:
            problems.append(f"unresolved ExtResource({ref!r})")
    if header.group(1) == "ShaderMaterial" and "shader_type spatial;" not in text:
        problems.append("ShaderMaterial missing 'shader_type spatial;' shader code")
    return problems


def validate_godot_tscn(text: str) -> list[str]:
    """Syntactically validate a plain-text Godot 4 .tscn scene without Godot installed."""
    problems: list[str] = []
    if not isinstance(text, str) or not text.strip():
        return ["empty .tscn content"]
    header = re.search(r"^\[gd_scene(?:\s+load_steps=(\d+))?\s+format=3\]", text, re.MULTILINE)
    if not header:
        problems.append("missing valid Godot 4 [gd_scene ... format=3] header")
        return problems
    declared_steps = int(header.group(1)) if header.group(1) else 1
    ext_ids = set(re.findall(r'^\[ext_resource\s+[^\]]*id="([^"]+)"\]', text, re.MULTILINE))
    sub_ids = set(re.findall(r'^\[sub_resource\s+[^\]]*id="([^"]+)"\]', text, re.MULTILINE))
    expected_steps = len(ext_ids) + len(sub_ids) + 1
    if declared_steps != expected_steps:
        problems.append(f"load_steps={declared_steps} does not match expected {expected_steps}")

    for ref in re.findall(r'SubResource\("([^"]+)"\)', text):
        if ref not in sub_ids:
            problems.append(f"unresolved SubResource({ref!r})")
    for ref in re.findall(r'ExtResource\("([^"]+)"\)', text):
        if ref not in ext_ids:
            problems.append(f"unresolved ExtResource({ref!r})")

    node_headers = re.findall(r'^\[node\s+name="([^"]+)"\s+type="([^"]+)"(?:\s+parent="([^"]+)")?\]', text, re.MULTILINE)
    if not node_headers:
        problems.append("scene contains no [node ...] entries")
        return problems

    roots = [n for n in node_headers if n[2] == ""]
    if len(roots) != 1:
        problems.append(f"scene must have exactly 1 root node (found {len(roots)})")

    node_names = {n[0] for n in node_headers}
    for np in re.findall(r'NodePath\("([^"]+)"\)', text):
        target_node = np.split(":", 1)[0].split("/", 1)[0]
        if target_node and target_node not in node_names:
            problems.append(f"AnimationPlayer NodePath references unknown node {target_node!r}")

    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="godot_vfx_compiler")
    parser.add_argument("preset", help="Path to Parallax v3 VFX preset JSON")
    parser.add_argument("--out", required=True, help="Output directory for .tscn and .tres files")
    parser.add_argument("--name", default=None, help="Override effect name")
    parser.add_argument("--shells", default=os.path.join("assets", "effects", "_shells.json"))
    parser.add_argument("--res-prefix", default="res://")
    ns = parser.parse_args(argv)

    with open(ns.preset, encoding="utf-8") as fh:
        preset = json.load(fh)
    eff_name = ns.name or os.path.splitext(os.path.basename(ns.preset))[0]
    res = compile_preset_to_godot(preset, name=eff_name, shells=ns.shells, out_dir=ns.out, res_prefix=ns.res_prefix)
    problems = validate_godot_tscn(res["tscn"])
    for mname, mtext in res["materials"].items():
        for p in validate_godot_tres(mtext):
            problems.append(f"{mname}: {p}")

    ok = len(problems) == 0
    print(
        json.dumps(
            {
                "schema": 1,
                "status": "pass" if ok else "fail",
                "summary": f"compiled Godot 4 scene {res['scene_name']} ({len(res['materials'])} ShaderMaterial .tres)",
                "problems": problems,
                "files": res["files"],
                "stats": res["stats"],
            }
        )
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
