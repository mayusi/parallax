"""visual_critic.py — 5-Pass Blender 5.2 Cycles CPU Visual Diagnostic Strip Renderer.

Renders a crisp 5-panel horizontal diagnostic strip in Blender 5.2 Cycles CPU
with pure-NumPy compositing, pixel-bitmap titles/badges, and stdlib PNG encoding
(zero PIL requirement):

    Clay Wireframe | UV Checker Grid | Base Albedo Pass | Roughness Pass | AgX HDRI Beauty

Makes stretched UVs, blotchy or flat plastic roughness, mid-panel camo wear bleed,
ungrounded repeating trims, and weak silhouettes immediately unmistakable.
Cleanly restores all original materials, scene settings, lights, world, and camera.

Public API:
  - ``render_diagnostic_strip(objs, out_path, res=384, samples=24, cam_dir=(1.15, -1.30, 0.55), title='') -> dict``
  - ``write_png_rgb(path, rgb_u8)`` (pure-NumPy/stdlib PNG writer, no PIL)
  - ``draw_text_numpy(img, text, x, y, color=(245, 248, 252), scale=2)``
"""

from __future__ import annotations

import math
import os
import shutil
import struct
import tempfile
import time
import zlib

import numpy as np


# ---------------------------------------------------------------------------
# Pure-NumPy PNG Encoder & 5x7 Pixel Bitmap Font (Zero PIL Dependency)
# ---------------------------------------------------------------------------

def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def write_png_rgb(path: str, rgb_u8: np.ndarray) -> str:
    """Write an ``(H, W, 3)`` uint8 RGB array to a standard PNG file (zero PIL)."""
    arr = np.ascontiguousarray(rgb_u8, dtype=np.uint8)
    if arr.ndim != 3 or arr.shape[2] != 3:
        raise ValueError(f"Expected (H, W, 3) RGB uint8 array, got {arr.shape}")
    h, w, _ = arr.shape
    raw = bytearray()
    for y in range(h):
        raw.append(0)  # Filter type 0 (None)
        raw.extend(arr[y].tobytes())
    compressed = zlib.compress(bytes(raw), level=6)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)  # 8-bit RGB
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )
    out_dir = os.path.dirname(os.path.abspath(path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    tmp = path + ".tmp.png"
    with open(tmp, "wb") as fh:
        fh.write(png_bytes)
    os.replace(tmp, path)
    return path


# Compact 5x7 uppercase bitmap font (each glyph is 7 rows of 5-bit patterns)
_FONT_5X7: dict[str, tuple[str, ...]] = {
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11100", "10010", "10001", "10001", "10001", "10010", "11100"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01110"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "J": ("00111", "00010", "00010", "00010", "10010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    "0": ("01110", "10011", "10101", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00110", "01000", "10000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("01110", "10000", "11110", "10001", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
    " ": ("00000", "00000", "00000", "00000", "00000", "00000", "00000"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    "_": ("00000", "00000", "00000", "00000", "00000", "00000", "11111"),
    ".": ("00000", "00000", "00000", "00000", "00000", "01100", "01100"),
    ",": ("00000", "00000", "00000", "00000", "00000", "00100", "01000"),
    ":": ("00000", "00100", "00100", "00000", "00100", "00100", "00000"),
    "/": ("00001", "00010", "00010", "00100", "01000", "01000", "10000"),
    "|": ("00100", "00100", "00100", "00100", "00100", "00100", "00100"),
    "+": ("00000", "00100", "00100", "11111", "00100", "00100", "00000"),
    "%": ("11001", "11010", "00010", "00100", "01000", "01011", "10011"),
    "(": ("00010", "00100", "01000", "01000", "01000", "00100", "00010"),
    ")": ("01000", "00100", "00010", "00010", "00010", "00100", "01000"),
    "!": ("00100", "00100", "00100", "00100", "00100", "00000", "00100"),
    "?": ("01110", "10001", "00010", "00100", "00100", "00000", "00100"),
}


def draw_text_numpy(
    img: np.ndarray,
    text: str,
    x: int,
    y: int,
    color: tuple[int, int, int] = (245, 248, 252),
    scale: int = 2,
) -> int:
    """Draw crisp uppercase pixel text onto an ``(H, W, 3)`` uint8 NumPy image in-place."""
    h, w, _ = img.shape
    sc = max(1, int(scale))
    cx = int(x)
    cy = int(y)
    col = np.array(color, dtype=np.uint8)
    for ch in str(text).upper():
        glyph = _FONT_5X7.get(ch, _FONT_5X7[" "])
        for ry, row in enumerate(glyph):
            py0 = cy + ry * sc
            py1 = min(h, py0 + sc)
            if py1 <= 0 or py0 >= h:
                continue
            py0_c = max(0, py0)
            for rx, bit in enumerate(row):
                if bit == "1":
                    px0 = cx + rx * sc
                    px1 = min(w, px0 + sc)
                    if px1 <= 0 or px0 >= w:
                        continue
                    img[py0_c:py1, max(0, px0):px1] = col
        cx += 6 * sc
    return cx


def _draw_badge_numpy(
    img: np.ndarray,
    label: str,
    x: int,
    y: int,
    accent_rgb: tuple[int, int, int],
    scale: int = 2,
) -> None:
    """Draw a dark semi-opaque diagnostic badge with a colored left accent stripe."""
    h, w, _ = img.shape
    sc = max(1, int(scale))
    text_w = max(1, len(label)) * 6 * sc - sc
    text_h = 7 * sc
    pad_x = 6
    pad_y = 4
    accent_w = 4
    bx0 = max(0, int(x))
    by0 = max(0, int(y))
    bx1 = min(w, bx0 + accent_w + pad_x * 2 + text_w)
    by1 = min(h, by0 + pad_y * 2 + text_h)
    if bx1 <= bx0 or by1 <= by0:
        return
    # Blend dark charcoal backdrop (78% opacity) so underlying geometry hints remain legible
    bg = np.array([16, 19, 25], dtype=np.float32)
    region = img[by0:by1, bx0:bx1].astype(np.float32)
    img[by0:by1, bx0:bx1] = np.clip(region * 0.22 + bg * 0.78, 0, 255).astype(np.uint8)
    # Colored accent bar on left
    ax1 = min(bx1, bx0 + accent_w)
    img[by0:by1, bx0:ax1] = np.array(accent_rgb, dtype=np.uint8)
    # Crisp 1px subtle border on bottom
    if by1 - 1 >= by0:
        img[by1 - 1 : by1, bx0:bx1] = np.array([48, 55, 68], dtype=np.uint8)
    draw_text_numpy(img, label, bx0 + accent_w + pad_x, by0 + pad_y, color=(244, 247, 252), scale=sc)


# ---------------------------------------------------------------------------
# Blender 5.2 Cycles CPU Diagnostic Helpers
# ---------------------------------------------------------------------------

def _make_hdri_world(bpy, name: str, strength: float = 1.0):
    """Create a studio HDRI world (lighting from Blender EXR, clean studio backdrop to camera)."""
    world = bpy.data.worlds.new(name)
    if hasattr(world, "use_nodes") and not world.node_tree:
        world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    mix_sh = nt.nodes.new("ShaderNodeMixShader")
    lp = nt.nodes.new("ShaderNodeLightPath")
    bg_lit = nt.nodes.new("ShaderNodeBackground")
    bg_lit.inputs["Strength"].default_value = float(strength)
    bg_cam = nt.nodes.new("ShaderNodeBackground")
    bg_cam.inputs["Color"].default_value = (0.048, 0.052, 0.062, 1.0)
    bg_cam.inputs["Strength"].default_value = 1.0
    nt.links.new(lp.outputs["Is Camera Ray"], mix_sh.inputs["Fac"])
    nt.links.new(bg_lit.outputs["Background"], mix_sh.inputs[1])
    nt.links.new(bg_cam.outputs["Background"], mix_sh.inputs[2])
    nt.links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])

    hdri_path = None
    try:
        hdri_dir = bpy.utils.system_resource("DATAFILES", path="studiolights/world")
        for cand in ("forest.exr", "studio.exr", "city.exr", "interior.exr"):
            p = os.path.join(hdri_dir, cand)
            if os.path.isfile(p):
                hdri_path = p
                break
    except Exception:
        hdri_path = None

    loaded_img = None
    if hdri_path:
        try:
            env = nt.nodes.new("ShaderNodeTexEnvironment")
            loaded_img = bpy.data.images.load(hdri_path, check_existing=True)
            env.image = loaded_img
            nt.links.new(env.outputs["Color"], bg_lit.inputs["Color"])
            return world, loaded_img
        except Exception:
            pass

    # Clean procedural 3-tone studio gradient sky fallback
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.0
    ramp.color_ramp.elements[0].color = (0.08, 0.09, 0.11, 1.0)
    ramp.color_ramp.elements[1].position = 1.0
    ramp.color_ramp.elements[1].color = (0.85, 0.90, 0.98, 1.0)
    mid = ramp.color_ramp.elements.new(0.48)
    mid.color = (0.34, 0.36, 0.40, 1.0)
    mp = nt.nodes.new("ShaderNodeMapRange")
    mp.inputs["From Min"].default_value = -1.0
    mp.inputs["From Max"].default_value = 1.0
    nt.links.new(tc.outputs["Generated"], sep.inputs["Vector"])
    nt.links.new(sep.outputs["Z"], mp.inputs["Value"])
    nt.links.new(mp.outputs["Result"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bg_lit.inputs["Color"])
    return world, loaded_img


def _make_flat_world(bpy, name: str, color=(0.04, 0.044, 0.052, 1.0)):
    world = bpy.data.worlds.new(name)
    if hasattr(world, "use_nodes") and not world.node_tree:
        world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Color"].default_value = color
    bg.inputs["Strength"].default_value = 1.0
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
    return world


def _make_clay_wire_material(bpy, name: str = "_vc_clay_wire"):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    mix = nt.nodes.new("ShaderNodeMixShader")
    clay = nt.nodes.new("ShaderNodeBsdfPrincipled")
    clay.inputs["Base Color"].default_value = (0.58, 0.55, 0.51, 1.0)
    clay.inputs["Roughness"].default_value = 0.58
    clay.inputs["Metallic"].default_value = 0.0
    ink = nt.nodes.new("ShaderNodeEmission")
    ink.inputs["Color"].default_value = (0.03, 0.04, 0.065, 1.0)
    ink.inputs["Strength"].default_value = 1.0
    wf = nt.nodes.new("ShaderNodeWireframe")
    wf.use_pixel_size = True
    wf.inputs["Size"].default_value = 0.55
    mul = nt.nodes.new("ShaderNodeMath")
    mul.operation = "MULTIPLY"
    mul.inputs[1].default_value = 0.42
    nt.links.new(wf.outputs["Fac"], mul.inputs[0])
    nt.links.new(mul.outputs["Value"], mix.inputs["Fac"])
    nt.links.new(clay.outputs["BSDF"], mix.inputs[1])
    nt.links.new(ink.outputs["Emission"], mix.inputs[2])
    nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
    return mat


def _make_uv_checker_material(bpy, name: str = "_vc_uv_checker"):
    img = bpy.data.images.new(f"{name}_grid", 1024, 1024)
    img.generated_type = "COLOR_GRID"
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Strength"].default_value = 1.0
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    tex.interpolation = "Closest"
    tc = nt.nodes.new("ShaderNodeTexCoord")
    nt.links.new(tc.outputs["UV"], tex.inputs["Vector"])
    nt.links.new(tex.outputs["Color"], em.inputs["Color"])
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat, img


def _make_channel_probe_material(bpy, src_mat, channel: str, fallback_val):
    """Clone ``src_mat`` and wire its Base Color or Roughness directly into an unlit Emission output."""
    if src_mat is None or not getattr(src_mat, "use_nodes", False) or not src_mat.node_tree:
        m = bpy.data.materials.new(f"_vc_{channel}_fallback")
        m.use_nodes = True
        nt = m.node_tree
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        em = nt.nodes.new("ShaderNodeEmission")
        if channel == "albedo":
            em.inputs["Color"].default_value = (*fallback_val[:3], 1.0)
        else:
            v = float(fallback_val)
            em.inputs["Color"].default_value = (v, v, v, 1.0)
        em.inputs["Strength"].default_value = 1.0
        nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
        return m

    clone = src_mat.copy()
    clone.name = f"_vc_{channel}_{src_mat.name}"
    nt = clone.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
    if out is None:
        out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
    if out is None:
        out = nt.nodes.new("ShaderNodeOutputMaterial")

    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Strength"].default_value = 1.0

    inp_name = "Base Color" if channel == "albedo" else "Roughness"
    if bsdf is not None and inp_name in bsdf.inputs:
        sock = bsdf.inputs[inp_name]
        if sock.is_linked and len(sock.links) > 0:
            from_sock = sock.links[0].from_socket
            if channel == "albedo":
                nt.links.new(from_sock, em.inputs["Color"])
            else:
                # Explicitly broadcast scalar roughness into RGB grayscale
                comb = nt.nodes.new("ShaderNodeCombineColor")
                nt.links.new(from_sock, comb.inputs["Red"])
                nt.links.new(from_sock, comb.inputs["Green"])
                nt.links.new(from_sock, comb.inputs["Blue"])
                nt.links.new(comb.outputs["Color"], em.inputs["Color"])
        else:
            if channel == "albedo":
                c = tuple(sock.default_value)
                em.inputs["Color"].default_value = (c[0], c[1], c[2], 1.0)
            else:
                v = float(sock.default_value)
                em.inputs["Color"].default_value = (v, v, v, 1.0)
    else:
        if channel == "albedo":
            em.inputs["Color"].default_value = (*fallback_val[:3], 1.0)
        else:
            v = float(fallback_val)
            em.inputs["Color"].default_value = (v, v, v, 1.0)

    # Disconnect existing surface link on Material Output and wire our unlit Emission
    surf_in = out.inputs.get("Surface")
    if surf_in is not None:
        for lnk in list(surf_in.links):
            nt.links.remove(lnk)
        nt.links.new(em.outputs["Emission"], surf_in)
    return clone


def _load_rendered_rgb_u8(bpy, filepath: str) -> np.ndarray:
    """Load a rendered PNG back into an ``(H, W, 3)`` top-down uint8 NumPy array without PIL."""
    img = bpy.data.images.load(filepath, check_existing=False)
    try:
        w, h = img.size[0], img.size[1]
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        arr = buf.reshape(h, w, 4)[::-1, :, :3]
        return np.clip(np.round(arr * 255.0), 0, 255).astype(np.uint8)
    finally:
        try:
            bpy.data.images.remove(img)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Public 5-Pass Diagnostic Strip Renderer
# ---------------------------------------------------------------------------

def render_diagnostic_strip(
    objs,
    out_path: str,
    res: int = 384,
    samples: int = 24,
    cam_dir: tuple[float, float, float] = (1.15, -1.30, 0.55),
    title: str = "",
) -> dict:
    """Render a 5-panel Cycles CPU diagnostic strip and restore all scene/material state cleanly.

    Panels (left to right):
      1. Clay Wireframe
      2. UV Checker Grid
      3. Base Albedo Pass
      4. Roughness Pass
      5. AgX HDRI Beauty
    """
    import bpy  # noqa: PLC0415
    import mathutils  # noqa: PLC0415

    t0 = time.perf_counter()
    items = list(objs) if isinstance(objs, (list, tuple)) else [objs]
    mesh_objs = [o for o in items if o is not None and getattr(o, "type", "") == "MESH" and o.data is not None]
    if not mesh_objs:
        raise ValueError("render_diagnostic_strip requires at least one Blender MESH object")

    res_i = max(64, int(res))
    samp_i = max(4, int(samples))
    unlit_samp = max(2, min(samp_i, 6))
    sc = bpy.context.scene
    vl = sc.view_layers[0]

    # --- Save original scene, lighting, and object material state ---
    saved_scene = {
        "engine": sc.render.engine,
        "res_x": sc.render.resolution_x,
        "res_y": sc.render.resolution_y,
        "res_pct": sc.render.resolution_percentage,
        "filepath": sc.render.filepath,
        "film_transparent": sc.render.film_transparent,
        "file_format": sc.render.image_settings.file_format,
        "color_mode": sc.render.image_settings.color_mode,
        "color_depth": sc.render.image_settings.color_depth,
        "camera": sc.camera,
        "world": sc.world,
        "mat_override": vl.material_override,
        "view_transform": sc.view_settings.view_transform,
        "look": sc.view_settings.look,
        "exposure": sc.view_settings.exposure,
        "gamma": sc.view_settings.gamma,
    }
    saved_cycles = {}
    if hasattr(sc, "cycles"):
        cy = sc.cycles
        for attr in (
            "device",
            "samples",
            "use_adaptive_sampling",
            "use_denoising",
            "max_bounces",
            "diffuse_bounces",
            "glossy_bounces",
            "transmission_bounces",
            "volume_bounces",
        ):
            if hasattr(cy, attr):
                saved_cycles[attr] = getattr(cy, attr)

    saved_light_hide = {o: o.hide_render for o in sc.objects if o.type == "LIGHT"}
    saved_obj_mats = {}
    for o in mesh_objs:
        saved_obj_mats[o] = [slot.material for slot in o.material_slots]

    tmp_dir = tempfile.mkdtemp(prefix="vc_strip_")
    created_mats = []
    created_imgs = []
    created_worlds = []
    cam_obj = None
    cam_data = None

    try:
        # Compute framing bbox across target objects
        corners = [o.matrix_world @ mathutils.Vector(c) for o in mesh_objs for c in o.bound_box]
        pts = np.array([[v.x, v.y, v.z] for v in corners], dtype=np.float64)
        lo = pts.min(axis=0)
        hi = pts.max(axis=0)
        center = mathutils.Vector(((lo + hi) * 0.5).tolist())
        diag = max(float(np.linalg.norm(hi - lo)), 1e-4)

        cam_data = bpy.data.cameras.new("_vc_diag_cam")
        cam_data.lens = 65.0
        cam_data.sensor_width = 36.0
        fov = 2.0 * math.atan((cam_data.sensor_width * 0.5) / cam_data.lens)
        dist = (diag * 0.58) / max(math.tan(fov * 0.5), 1e-4)
        dvec = mathutils.Vector(tuple(float(v) for v in cam_dir))
        if dvec.length <= 1e-6:
            dvec = mathutils.Vector((1.15, -1.30, 0.55))
        dvec.normalize()

        cam_obj = bpy.data.objects.new("_vc_diag_cam", cam_data)
        sc.collection.objects.link(cam_obj)
        cam_obj.location = center + dvec * dist
        cam_obj.rotation_euler = (center - cam_obj.location).to_track_quat("-Z", "Y").to_euler()
        cam_data.clip_start = max(1e-4, dist * 0.01)
        cam_data.clip_end = max(100.0, dist * 50.0)
        sc.camera = cam_obj

        # Configure Cycles CPU deterministically for Tier 0-1 compatibility
        sc.render.engine = "CYCLES"
        sc.cycles.device = "CPU"
        if hasattr(sc.cycles, "use_adaptive_sampling"):
            sc.cycles.use_adaptive_sampling = True
        if hasattr(sc.cycles, "use_denoising"):
            sc.cycles.use_denoising = False
        sc.cycles.max_bounces = 4
        sc.cycles.diffuse_bounces = 2
        sc.cycles.glossy_bounces = 2
        sc.cycles.transmission_bounces = 2
        sc.cycles.volume_bounces = 0

        sc.render.resolution_x = res_i
        sc.render.resolution_y = res_i
        sc.render.resolution_percentage = 100
        sc.render.film_transparent = False
        sc.render.image_settings.file_format = "PNG"
        sc.render.image_settings.color_mode = "RGBA"
        sc.render.image_settings.color_depth = "8"
        sc.view_settings.exposure = 0.0
        sc.view_settings.gamma = 1.0

        # Hide scene lights so diagnostic studio HDRI controls lighting consistently
        for lo_obj in saved_light_hide:
            lo_obj.hide_render = True

        hdri_world, _hdri_img = _make_hdri_world(bpy, "_vc_hdri_world", strength=1.05)
        created_worlds.append(hdri_world)
        dark_world = _make_flat_world(bpy, "_vc_dark_world", color=(0.035, 0.038, 0.046, 1.0))
        created_worlds.append(dark_world)

        clay_mat = _make_clay_wire_material(bpy, "_vc_clay_wire")
        created_mats.append(clay_mat)
        uv_mat, uv_img = _make_uv_checker_material(bpy, "_vc_uv_checker")
        created_mats.append(uv_mat)
        created_imgs.append(uv_img)

        def _set_view_transform(preferred: str, look: str = "None"):
            try:
                sc.view_settings.view_transform = preferred
            except TypeError:
                try:
                    sc.view_settings.view_transform = "Standard"
                except TypeError:
                    pass
            try:
                sc.view_settings.look = look
            except TypeError:
                try:
                    sc.view_settings.look = "None"
                except TypeError:
                    pass

        def _render_pass(tag: str, n_samp: int) -> np.ndarray:
            sc.cycles.samples = int(n_samp)
            p_png = os.path.join(tmp_dir, f"{tag}.png")
            sc.render.filepath = p_png
            bpy.ops.render.render(write_still=True)
            return _load_rendered_rgb_u8(bpy, p_png)

        def _swap_materials_for_channel(channel: str, fallback_val):
            cache = {}
            for o in mesh_objs:
                orig_list = saved_obj_mats[o]
                if not orig_list:
                    key = None
                    if key not in cache:
                        m = _make_channel_probe_material(bpy, None, channel, fallback_val)
                        created_mats.append(m)
                        cache[key] = m
                    o.data.materials.append(cache[key])
                else:
                    for idx, src_m in enumerate(orig_list):
                        key = src_m.as_pointer() if src_m is not None else None
                        if key not in cache:
                            m = _make_channel_probe_material(bpy, src_m, channel, fallback_val)
                            created_mats.append(m)
                            cache[key] = m
                        o.material_slots[idx].material = cache[key]

        def _restore_object_materials():
            for o, orig_list in saved_obj_mats.items():
                if not orig_list:
                    o.data.materials.clear()
                else:
                    while len(o.data.materials) > len(orig_list):
                        o.data.materials.pop()
                    for idx, src_m in enumerate(orig_list):
                        o.material_slots[idx].material = src_m

        # --- Pass 1: Clay Wireframe ---
        sc.world = hdri_world
        vl.material_override = clay_mat
        _set_view_transform("AgX", "None")
        p_clay = _render_pass("01_clay_wire", max(8, samp_i // 2))

        # --- Pass 2: UV Checker Grid ---
        sc.world = dark_world
        vl.material_override = uv_mat
        _set_view_transform("Standard", "None")
        p_uv = _render_pass("02_uv_checker", unlit_samp)

        # --- Pass 3: Base Albedo Pass (unlit) ---
        vl.material_override = None
        sc.world = dark_world
        _set_view_transform("Standard", "None")
        _swap_materials_for_channel("albedo", (0.50, 0.50, 0.50))
        p_albedo = _render_pass("03_base_albedo", unlit_samp)
        _restore_object_materials()

        # --- Pass 4: Roughness Pass (unlit grayscale) ---
        vl.material_override = None
        sc.world = dark_world
        _set_view_transform("Standard", "None")
        _swap_materials_for_channel("roughness", 0.50)
        p_rough = _render_pass("04_roughness", unlit_samp)
        _restore_object_materials()

        # --- Pass 5: AgX HDRI Beauty ---
        vl.material_override = None
        sc.world = hdri_world
        _set_view_transform("AgX", "AgX - Medium High Contrast")
        p_beauty = _render_pass("05_agx_beauty", samp_i)

        # --- Assemble 5-Panel Horizontal Strip with Pure-NumPy Header & Badges ---
        panels_arr = [p_clay, p_uv, p_albedo, p_rough, p_beauty]
        panel_meta = [
            ("clay_wireframe", "1 CLAY WIRE", (72, 148, 232)),
            ("uv_checker", "2 UV CHECKER", (232, 168, 48)),
            ("base_albedo", "3 BASE ALBEDO", (62, 192, 118)),
            ("roughness", "4 ROUGHNESS", (168, 108, 230)),
            ("agx_beauty", "5 AGX BEAUTY", (228, 86, 78)),
        ]

        div_w = 3
        header_h = 34 if title else 28
        strip_w = res_i * 5 + div_w * 4
        strip_h = header_h + res_i
        strip = np.full((strip_h, strip_w, 3), (22, 25, 32), dtype=np.uint8)

        # Header bar
        strip[:header_h, :] = np.array([15, 17, 23], dtype=np.uint8)
        strip[header_h - 1 : header_h, :] = np.array([52, 60, 74], dtype=np.uint8)
        h_scale = 2 if res_i >= 256 else 1
        title_str = str(title).strip() if title else "5-PASS VISUAL DIAGNOSTIC STRIP"
        draw_text_numpy(strip, title_str, 10, max(4, (header_h - 7 * h_scale) // 2), color=(242, 246, 252), scale=h_scale)
        if title:
            tag_r = "CYCLES CPU | AGX"
            tw = len(tag_r) * 6 * h_scale
            if strip_w - tw - 12 > 10 + len(title_str) * 6 * h_scale + 16:
                draw_text_numpy(
                    strip,
                    tag_r,
                    strip_w - tw - 10,
                    max(4, (header_h - 7 * h_scale) // 2),
                    color=(150, 165, 188),
                    scale=h_scale,
                )

        panel_stats = {}
        badge_scale = 2 if res_i >= 320 else 1
        for idx, (arr, (key, lbl, accent)) in enumerate(zip(panels_arr, panel_meta)):
            x0 = idx * (res_i + div_w)
            strip[header_h : header_h + res_i, x0 : x0 + res_i] = arr
            _draw_badge_numpy(strip, lbl, x0 + 8, header_h + 8, accent_rgb=accent, scale=badge_scale)
            f = arr.astype(np.float32) / 255.0
            panel_stats[key] = {
                "mean_luma": round(float(np.mean(0.2126 * f[:, :, 0] + 0.7152 * f[:, :, 1] + 0.0722 * f[:, :, 2])), 4),
                "std_luma": round(float(np.std(0.2126 * f[:, :, 0] + 0.7152 * f[:, :, 1] + 0.0722 * f[:, :, 2])), 4),
            }

        write_png_rgb(out_path, strip)
        elapsed = time.perf_counter() - t0
        return {
            "out_path": os.path.abspath(out_path),
            "width": int(strip_w),
            "height": int(strip_h),
            "panel_res": int(res_i),
            "panels": [m[0] for m in panel_meta],
            "panel_stats": panel_stats,
            "elapsed_s": round(float(elapsed), 3),
        }

    finally:
        # --- Restore EVERY original material, light, world, camera, and scene setting ---
        try:
            for o, orig_list in saved_obj_mats.items():
                if not orig_list:
                    o.data.materials.clear()
                else:
                    while len(o.data.materials) > len(orig_list):
                        o.data.materials.pop()
                    for idx, src_m in enumerate(orig_list):
                        o.material_slots[idx].material = src_m
        except Exception:
            pass

        vl.material_override = saved_scene["mat_override"]
        sc.world = saved_scene["world"]
        sc.camera = saved_scene["camera"]
        sc.render.engine = saved_scene["engine"]
        sc.render.resolution_x = saved_scene["res_x"]
        sc.render.resolution_y = saved_scene["res_y"]
        sc.render.resolution_percentage = saved_scene["res_pct"]
        sc.render.filepath = saved_scene["filepath"]
        sc.render.film_transparent = saved_scene["film_transparent"]
        sc.render.image_settings.file_format = saved_scene["file_format"]
        sc.render.image_settings.color_mode = saved_scene["color_mode"]
        sc.render.image_settings.color_depth = saved_scene["color_depth"]
        try:
            sc.view_settings.view_transform = saved_scene["view_transform"]
        except TypeError:
            pass
        try:
            sc.view_settings.look = saved_scene["look"]
        except TypeError:
            pass
        sc.view_settings.exposure = saved_scene["exposure"]
        sc.view_settings.gamma = saved_scene["gamma"]

        if hasattr(sc, "cycles"):
            for attr, val in saved_cycles.items():
                try:
                    setattr(sc.cycles, attr, val)
                except Exception:
                    pass

        for lo_obj, prev_hide in saved_light_hide.items():
            try:
                lo_obj.hide_render = prev_hide
            except Exception:
                pass

        # Clean up temporary Blender datablocks
        if cam_obj is not None:
            try:
                bpy.data.objects.remove(cam_obj, do_unlink=True)
            except Exception:
                pass
        if cam_data is not None:
            try:
                bpy.data.cameras.remove(cam_data)
            except Exception:
                pass
        for w_tmp in created_worlds:
            try:
                bpy.data.worlds.remove(w_tmp)
            except Exception:
                pass
        for m_tmp in created_mats:
            try:
                bpy.data.materials.remove(m_tmp)
            except Exception:
                pass
        for im_tmp in created_imgs:
            try:
                bpy.data.images.remove(im_tmp)
            except Exception:
                pass
        shutil.rmtree(tmp_dir, ignore_errors=True)
