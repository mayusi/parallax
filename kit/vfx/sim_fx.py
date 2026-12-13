"""sim_fx.py — Dual-engine volumetric smoke/fire, breakaway water spray, and 3D-depth liquid splash baker.

Provides deterministic, CPU/GPU-capable simulation bakers that run cleanly both in
headless CI (NumPy + PIL) and on GPU workstations (optional --gpu PyTorch/CUDA
gpusim bridge and optional --blender Cycles liquid render hook):
  1. bake_smoke_fire: 3D advection/buoyancy/vorticity grid -> RGBA flipbook sheet,
     paired tangent-space normal sheet (<name>_normal.png for meshes & Godot/Unreal/Unity),
     AND 5-direction lit_variant flipbook sheets (top, left, right, back, front) +
     manifest so Roblox ParticleEmitters get 6-way directional lighting via VfxStage.pickLit.
  2. bake_water_spray: height-field wave tank with crest breakaway threshold ->
     smooth radial/Fresnel/specular shaded ballistic spray + surface foam, seq mesh
     frames, and multi-angle yaw impostor sheets (views: 0, 90, 180, 270 deg).
  3. bake_liquid_splash_3d: 3D radial crown splash mesh sequence (`seq` JSON with
     crown fingers & detached droplets) paired with Fresnel/specular shaded
     multi-angle yaw impostor sheets (views: 0, 90, 180, 270 deg).

Usage:
  python kit/vfx/sim_fx.py smoke|fire|water_spray|liquid_3d --name <name> --out <dir>
      [--frames 16] [--cell 64] [--seed 1] [--gpu] [--blender]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Any

import numpy as np
from PIL import Image

LIT_SIDES: tuple[str, ...] = ("top", "left", "right", "back", "front")
IMPOSTOR_VIEWS: tuple[int, ...] = (0, 90, 180, 270)


def _grid_dims(frames: int) -> tuple[int, int]:
    cols = max(1, int(math.ceil(math.sqrt(frames))))
    rows = max(1, int(math.ceil(frames / cols)))
    return cols, rows


def _pack_sheet(cells: list[np.ndarray], cell: int) -> np.ndarray:
    cols, rows = _grid_dims(len(cells))
    sheet = np.zeros((rows * cell, cols * cell, 4), dtype=np.uint8)
    for idx, frame in enumerate(cells):
        r, c = divmod(idx, cols)
        sheet[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell] = frame
    return sheet


def _normals_from_field(density: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """Compute tangent-space RGB normal map from 2D integrated density/height field."""
    gy, gx = np.gradient(density)
    nz = np.ones_like(density) * 0.6
    nx = -gx * 2.5
    ny = -gy * 2.5
    mag = np.sqrt(nx * nx + ny * ny + nz * nz) + 1e-8
    rgb = np.stack([(nx / mag) * 0.5 + 0.5, (ny / mag) * 0.5 + 0.5, (nz / mag) * 0.5 + 0.5], axis=-1)
    rgba = np.zeros((*density.shape, 4), dtype=np.uint8)
    rgba[..., :3] = np.clip(rgb * 255.0, 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return rgba


def _trans_from_3d(sig: np.ndarray, side: str) -> np.ndarray:
    """Exclusive Beer-Lambert light transmittance across [Z, Y, X] volume from one side."""
    if side == "top":  # from +Z going down
        c = np.cumsum(sig[::-1, :, :], axis=0)[::-1, :, :] - sig
    elif side == "left":  # from -X going +X
        c = np.cumsum(sig, axis=2) - sig
    elif side == "right":  # from +X going -X
        c = np.cumsum(sig[:, :, ::-1], axis=2)[:, :, ::-1] - sig
    elif side == "back":  # from +Y (behind) toward camera at -Y
        c = np.cumsum(sig[:, ::-1, :], axis=1)[:, ::-1, :] - sig
    else:  # "front": from camera side (-Y) going +Y
        c = np.cumsum(sig, axis=1) - sig
    return np.exp(-c)


def _blackbody_np(temp: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    r = np.clip(temp * 1.4, 0.0, 1.0)
    g = np.clip((temp - 0.35) * 0.85, 0.0, 1.0) ** 1.25
    b = np.clip((temp - 1.1) * 0.95, 0.0, 1.0) ** 1.5
    return r, g, b


def _render_volume_side(
    dens: np.ndarray,
    temp: np.ndarray,
    is_fire: bool,
    side: str,
    cell: int,
) -> np.ndarray:
    """Volume ray-march [Z, Y, X] along +Y with Beer-Lambert directional self-shadowing."""
    k = 24.0 / max(dens.shape)
    sig = np.clip(dens, 0.0, 4.0) * k
    view_t = np.exp(-(np.cumsum(sig, axis=1) - sig))
    w = view_t * (1.0 - np.exp(-sig))

    key_t = _trans_from_3d(sig, side)
    fill_t = _trans_from_3d(sig, "top")
    lit = 1.65 * key_t + 0.28 * fill_t + 0.14
    if side == "back":
        # Forward-scattered silver lining rim glow when backlit
        lit = lit + 0.85 * key_t * np.exp(-sig * 1.8)

    albedo = (0.90, 0.88, 0.85) if not is_fire else (0.45, 0.42, 0.40)
    rgb_list: list[np.ndarray] = []
    if is_fire:
        er, eg, eb = _blackbody_np(temp)
        em = 2.1 * np.clip(temp - 0.15, 0.0, None)
        em_channels = (er, eg, eb)
    else:
        em = None
        em_channels = None

    for c in range(3):
        col = (w * lit * albedo[c]).sum(axis=1)
        if is_fire and em is not None and em_channels is not None:
            col = col + (view_t * em_channels[c] * em * (1.0 - np.exp(-sig - 0.03))).sum(axis=1)
        rgb_list.append(col)

    alpha = 1.0 - np.exp(-sig.sum(axis=1))
    # Tone-compress HDR linear radiance cleanly to display [0, 1]
    img = np.stack([c / (1.0 + 0.55 * c) for c in rgb_list] + [alpha], axis=-1)
    # Flip Z so top of plume is top of image
    img = img[::-1, :, :]
    rgba_u8 = np.clip(img * 255.0, 0, 255).astype(np.uint8)
    return np.asarray(Image.fromarray(rgba_u8).resize((cell, cell), Image.Resampling.BILINEAR))


def _try_gpu_smoke_fire(
    mode: str,
    frames: int,
    cell: int,
    seed: int,
    grid_res: int,
) -> tuple[dict[str, list[np.ndarray]], list[np.ndarray]] | None:
    """Attempt GPU simulation via kit/vfx/gpusim.py when torch + CUDA are available."""
    try:
        import torch  # type: ignore[import-not-found]
    except ImportError:
        return None
    if not torch.cuda.is_available():
        return None

    vfx_dir = os.path.dirname(os.path.abspath(__file__))
    if vfx_dir not in sys.path:
        sys.path.insert(0, vfx_dir)
    try:
        import gpusim  # type: ignore[import-not-found]
    except ImportError:
        return None

    res = max(32, int(grid_res))
    spec = {
        "engine": "fx",
        "recipe": "gpu_fire" if mode == "fire" else "gpu_smoke",
        "frames": frames,
        "cell": cell,
        "seed": seed,
        "params": {
            "res": [res, res, int(round(res * 1.25))],
            "steps": max(frames * 3, 24),
            "light": "top",
            "edge_fade": 0.10,
        },
    }
    fits, _why, _cube = gpusim.budget(spec)
    if not fits:
        return None

    p = gpusim.params_of(spec)
    is_fire = mode == "fire"
    sim_frames = gpusim.simulate(spec, keep=True)
    lit_cells: dict[str, list[np.ndarray]] = {s: [] for s in LIT_SIDES}
    normal_cells: list[np.ndarray] = []

    with torch.no_grad():
        for fr in sim_frames:
            dens_np = fr[0].float().numpy()
            col_d = dens_np.mean(axis=1)[::-1, :]
            alpha_2d = np.clip(1.0 - np.exp(-col_d * 3.5), 0.0, 1.0)
            nrm = _normals_from_field(col_d, alpha_2d)
            normal_cells.append(np.asarray(Image.fromarray(nrm).resize((cell, cell), Image.Resampling.BILINEAR)))
            for side in LIT_SIDES:
                hdr = gpusim.resize(gpusim.render(fr, p, side, is_fire), cell).cpu().numpy()
                ldr = np.zeros_like(hdr)
                ldr[..., :3] = hdr[..., :3] / (1.0 + 0.55 * np.maximum(hdr[..., :3], 0.0))
                ldr[..., 3] = np.clip(hdr[..., 3], 0.0, 1.0)
                lit_cells[side].append(np.clip(ldr * 255.0, 0, 255).astype(np.uint8))

    return lit_cells, normal_cells


def bake_smoke_fire(
    mode: str,
    name: str,
    out_dir: str,
    frames: int = 16,
    cell: int = 64,
    seed: int = 1,
    grid_res: int = 24,
    use_gpu: bool = False,
) -> dict[str, Any]:
    """Simulate a 3D volumetric smoke/fire plume and bake RGBA, normal, and 5-way lit sheets."""
    backend = "cpu"
    lit_cells: dict[str, list[np.ndarray]] = {s: [] for s in LIT_SIDES}
    normal_cells: list[np.ndarray] = []

    if use_gpu:
        gpu_res = _try_gpu_smoke_fire(mode, frames, cell, seed, grid_res)
        if gpu_res is not None:
            lit_cells, normal_cells = gpu_res
            backend = "gpu_cuda"
        else:
            backend = "cpu_fallback"

    if backend != "gpu_cuda":
        rng = np.random.default_rng(seed)
        res = max(16, int(grid_res))
        dens = np.zeros((res, res, res), dtype=np.float32)  # [Z, Y, X]
        temp = np.zeros((res, res, res), dtype=np.float32)
        vz = np.zeros((res, res, res), dtype=np.float32)
        vx = np.zeros((res, res, res), dtype=np.float32)

        zz, yy, xx = np.mgrid[0:res, 0:res, 0:res]
        cx, cy = (res - 1) * 0.5, (res - 1) * 0.5
        emit_r2 = ((xx - cx) ** 2 + (yy - cy) ** 2) / max((res * 0.18) ** 2, 1.0)
        emitter = (zz <= max(2, res // 6)) & (emit_r2 <= 1.0)
        is_fire = mode == "fire"

        steps_per_frame = 2
        total_steps = frames * steps_per_frame
        for step in range(total_steps):
            if step < int(total_steps * 0.6):
                jitter = rng.normal(0.0, 0.14, size=dens.shape).astype(np.float32)
                dens[emitter] = np.clip(dens[emitter] + 0.52 + jitter[emitter], 0.0, 1.8)
                temp[emitter] = np.clip(temp[emitter] + (1.3 if is_fire else 0.75), 0.0, 2.2)

            # Buoyancy + curl swirl
            vz += 0.18 * temp - 0.02 * dens
            swirl_phase = step * 0.25 + zz * 0.3
            vx += 0.06 * np.sin(swirl_phase) * np.clip(temp, 0.0, 1.0)

            # Semi-Lagrangian-style upwind advection along Z and X
            shift_z = np.clip(np.round(vz).astype(int), -2, 2)
            next_d = np.zeros_like(dens)
            next_t = np.zeros_like(temp)
            for dz in (-1, 0, 1, 2):
                mask = shift_z == dz
                if not np.any(mask):
                    continue
                src = np.roll(dens, shift=dz, axis=0)
                src_t = np.roll(temp, shift=dz, axis=0)
                if dz > 0:
                    src[:dz] = 0.0
                    src_t[:dz] = 0.0
                next_d[mask] = src[mask]
                next_t[mask] = src_t[mask]

            # Diffusion + dissipation
            dens = 0.94 * (
                0.72 * next_d
                + 0.07
                * (
                    np.roll(next_d, 1, axis=2)
                    + np.roll(next_d, -1, axis=2)
                    + np.roll(next_d, 1, axis=1)
                    + np.roll(next_d, -1, axis=1)
                )
            )
            temp = 0.90 * next_t
            vz *= 0.92
            vx *= 0.90

            if (step + 1) % steps_per_frame == 0:
                col_d = dens.mean(axis=1)[::-1, :]
                col_t = temp.max(axis=1)[::-1, :]
                optical = col_d * 3.5 + (col_t * 1.1 if is_fire else 0.0)
                alpha_2d = np.clip(1.0 - np.exp(-optical), 0.0, 1.0)
                nrm_rgba = _normals_from_field(col_d, alpha_2d)
                normal_cells.append(
                    np.asarray(Image.fromarray(nrm_rgba).resize((cell, cell), Image.Resampling.BILINEAR))
                )
                for side in LIT_SIDES:
                    lit_cells[side].append(_render_volume_side(dens, temp, is_fire, side, cell))

    os.makedirs(out_dir, exist_ok=True)
    color_sheet = _pack_sheet(lit_cells["top"], cell)
    normal_sheet = _pack_sheet(normal_cells, cell)
    color_path = os.path.join(out_dir, f"{name}.png").replace("\\", "/")
    normal_path = os.path.join(out_dir, f"{name}_normal.png").replace("\\", "/")
    meta_path = os.path.join(out_dir, f"{name}.sim.json").replace("\\", "/")
    Image.fromarray(color_sheet).save(color_path)
    Image.fromarray(normal_sheet).save(normal_path)

    lit_paths: dict[str, str] = {}
    lit_sheets: dict[str, np.ndarray] = {}
    for side in LIT_SIDES:
        sheet = _pack_sheet(lit_cells[side], cell)
        lit_sheets[side] = sheet
        s_path = os.path.join(out_dir, f"{name}_lit_{side}.png").replace("\\", "/")
        Image.fromarray(sheet).save(s_path)
        lit_paths[side] = s_path

    # Measure left-vs-right directional shading spread over visible pixels
    mask = lit_sheets["left"][..., 3] > 20
    if np.any(mask):
        left_lum = lit_sheets["left"][..., :3].astype(np.float32).mean(axis=-1)[mask]
        right_lum = lit_sheets["right"][..., :3].astype(np.float32).mean(axis=-1)[mask]
        lit_spread = float(np.abs(left_lum - right_lum).mean())
    else:
        lit_spread = 0.0

    cols, rows = _grid_dims(frames)
    roblox_lit = {side: f"{name}_lit_{side}" for side in LIT_SIDES}
    meta = {
        "schema": 1,
        "recipe": mode,
        "name": name,
        "backend": backend,
        "frames": frames,
        "grid": [cols, rows],
        "cell": cell,
        "color_sheet": color_path,
        "normal_sheet": normal_path,
        "lit_variants": lit_paths,
        "roblox_lit_manifest": roblox_lit,
        "directional_lighting": True,
    }
    with open(meta_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(meta, fh, indent=2)
        fh.write("\n")

    return {
        "outputs": {
            "color_sheet": color_path,
            "normal_sheet": normal_path,
            "lit_variants": lit_paths,
            "meta": meta_path,
        },
        "metrics": {
            "frames": frames,
            "backend": backend,
            "mean_alpha": round(float(color_sheet[..., 3].mean() / 255.0), 4),
            "directional_variance": round(float(normal_sheet[..., :2].std()), 3),
            "lit_variant_spread": round(lit_spread, 3),
        },
    }


def _find_blender(asked: str | None = None) -> str | None:
    if asked:
        return asked if os.path.isfile(asked) else None
    found = shutil.which("blender")
    if found:
        return found
    for root in (r"C:\Program Files\Blender Foundation", "/Applications/Blender.app/Contents/MacOS"):
        if os.path.isdir(root):
            for entry in sorted(os.listdir(root), reverse=True):
                cand = os.path.join(root, entry, "blender.exe") if os.name == "nt" else os.path.join(root, entry)
                if os.path.isfile(cand):
                    return cand
    return None


def _try_blender_cycles_liquid(
    seq_path: str,
    out_dir: str,
    name: str,
    cell: int,
    views: tuple[int, ...] = IMPOSTOR_VIEWS,
    blender_exe: str | None = None,
) -> dict[str, str] | None:
    """Optional headless Blender Cycles liquid shader render hook for multi-angle impostor views."""
    exe = _find_blender(blender_exe)
    if not exe:
        return None
    tmp_dir = tempfile.mkdtemp(prefix="parallax_cycles_")
    try:
        script_path = os.path.join(tmp_dir, "render_liquid.py")
        out_manifest = os.path.join(tmp_dir, "rendered.json")
        script = f"""
import json, math, os, bpy
from mathutils import Vector

with open({os.path.abspath(seq_path)!r}, encoding="utf-8") as fh:
    seq = json.load(fh)

cols, rows, frames = int(seq["cols"]), int(seq["rows"]), seq["frames"]
cell = {int(cell)}
views = {list(views)!r}
tmp_dir = {tmp_dir!r}

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 16
scene.render.resolution_x = cell
scene.render.resolution_y = cell
scene.render.film_transparent = True
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGBA"

# Studio key light + camera
light_data = bpy.data.lights.new("Key", type="SUN")
light_data.energy = 3.5
light_obj = bpy.data.objects.new("Key", light_data)
light_obj.rotation_euler = (math.radians(45), math.radians(-20), math.radians(30))
scene.collection.objects.link(light_obj)

cam_data = bpy.data.cameras.new("Cam")
cam_obj = bpy.data.objects.new("Cam", cam_data)
scene.collection.objects.link(cam_obj)
scene.camera = cam_obj

# Water Principled BSDF (IOR 1.333)
mat = bpy.data.materials.new("WaterMat")
mat.use_nodes = True
bsdf = mat.node_tree.nodes.get("Principled BSDF")
if bsdf:
    bsdf.inputs["Base Color"].default_value = (0.18, 0.72, 0.98, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.06
    bsdf.inputs["IOR"].default_value = 1.333
    if "Transmission Weight" in bsdf.inputs:
        bsdf.inputs["Transmission Weight"].default_value = 0.85

# Build reusable mesh topology
faces = []
w = cols + 1
for j in range(rows):
    for i in range(cols):
        a = j * w + i
        faces.append((a, a + 1, a + w + 1, a + w))

rendered = {{str(v): [] for v in views}}
for fi, flat in enumerate(frames):
    verts = [(flat[k], flat[k + 2], flat[k + 1]) for k in range(0, len(flat), 3)]
    mesh = bpy.data.meshes.new(f"Liquid_{{fi}}")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(f"Liquid_{{fi}}", mesh)
    obj.data.materials.append(mat)
    scene.collection.objects.link(obj)
    for yaw in views:
        ang = math.radians(yaw)
        cam_obj.location = (math.sin(ang) * 2.6, -math.cos(ang) * 2.6, 1.45)
        direction = Vector((0.0, 0.0, 0.25)) - cam_obj.location
        cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        fp = os.path.join(tmp_dir, f"v{{yaw}}_f{{fi:03d}}.png")
        scene.render.filepath = fp
        bpy.ops.render.render(write_still=True)
        rendered[str(yaw)].append(fp)
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.meshes.remove(mesh)

with open({out_manifest!r}, "w", encoding="utf-8") as fh:
    json.dump(rendered, fh)
"""
        with open(script_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(script)
        res = subprocess.run(
            [exe, "-b", "--factory-startup", "--python-exit-code", "2", "-P", script_path],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        if res.returncode != 0 or not os.path.isfile(out_manifest):
            return None
        with open(out_manifest, encoding="utf-8") as fh:
            rendered = json.load(fh)
        os.makedirs(out_dir, exist_ok=True)
        view_paths: dict[str, str] = {}
        for yaw in views:
            frame_imgs = [np.asarray(Image.open(p).convert("RGBA")) for p in rendered[str(yaw)]]
            vp = os.path.join(out_dir, f"{name}_view_{yaw}.png").replace("\\", "/")
            Image.fromarray(_pack_sheet(frame_imgs, cell)).save(vp)
            view_paths[str(yaw)] = vp
        return view_paths
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _render_liquid_fresnel_frame(
    pts: np.ndarray,
    normals: np.ndarray,
    radii: np.ndarray,
    foam_weight: np.ndarray,
    cell: int,
    yaw_deg: float,
    cam_pitch: float = 0.42,
    scale_xy: float = 0.44,
    y_bias: float = 0.68,
) -> np.ndarray:
    """Rasterize 3D liquid particles/surface with smooth radial Fresnel + Blinn-Phong specular shading."""
    canvas = np.zeros((cell, cell, 4), dtype=np.float32)
    zbuf = np.full((cell, cell), -1e6, dtype=np.float32)
    if len(pts) == 0:
        return np.zeros((cell, cell, 4), dtype=np.uint8)

    # Rotate volume by -yaw around vertical Y axis (matching VfxStage.pickView / gpusim.turn)
    a = math.radians(-yaw_deg)
    ca, sa = math.cos(a), math.sin(a)
    rx = pts[:, 0] * ca - pts[:, 2] * sa
    ry = pts[:, 1]
    rz = pts[:, 0] * sa + pts[:, 2] * ca

    nx = normals[:, 0] * ca - normals[:, 2] * sa
    ny = normals[:, 1]
    nz = normals[:, 0] * sa + normals[:, 2] * ca

    cp, sp = math.cos(cam_pitch), math.sin(cam_pitch)
    py_cam = ry * cp - rz * sp
    depth = rz * cp + ry * sp

    # Light direction (upper-left-front studio key light) and Blinn-Phong half vector (V = [0, 0, 1])
    lx, ly, lz = -0.45, 0.72, 0.53
    l_mag = math.sqrt(lx * lx + ly * ly + lz * lz)
    lx, ly, lz = lx / l_mag, ly / l_mag, lz / l_mag
    hx, hy, hz = lx, ly, lz + 1.0
    h_mag = math.sqrt(hx * hx + hy * hy + hz * hz)
    hx, hy, hz = hx / h_mag, hy / h_mag, hz / h_mag

    # Sort back-to-front for clean translucent blending
    order = np.argsort(depth)
    for idx in order:
        d = float(depth[idx])
        if not (math.isfinite(d) and math.isfinite(float(rx[idx])) and math.isfinite(float(py_cam[idx]))):
            continue
        persp = 1.0 / max(0.55, 1.35 - 0.28 * d)
        sx_f = (rx[idx] * scale_xy * persp + 0.5) * (cell - 1)
        sy_f = (y_bias - py_cam[idx] * scale_xy * persp) * (cell - 1)
        if not (math.isfinite(sx_f) and math.isfinite(sy_f)):
            continue
        r_px = max(1.8, float(radii[idx]) * cell * persp)
        ir = int(math.ceil(r_px))
        x0 = max(0, int(math.floor(sx_f)) - ir)
        x1 = min(cell - 1, int(math.ceil(sx_f)) + ir)
        y0 = max(0, int(math.floor(sy_f)) - ir)
        y1 = min(cell - 1, int(math.ceil(sy_f)) + ir)
        if x0 > x1 or y0 > y1:
            continue

        yy, xx = np.mgrid[y0 : y1 + 1, x0 : x1 + 1]
        dx = (xx - sx_f) / r_px
        dy = (sy_f - yy) / r_px
        r2 = dx * dx + dy * dy
        inside = r2 < 1.0
        if not np.any(inside):
            continue

        # Smooth spherical kernel normal blended with mesh/velocity normal
        nz_loc = np.sqrt(np.maximum(0.0, 1.0 - r2))
        pnx = 0.65 * dx + 0.35 * nx[idx]
        pny = 0.65 * dy + 0.35 * ny[idx]
        pnz = 0.65 * nz_loc + 0.35 * abs(nz[idx]) + 0.15
        pmag = np.sqrt(pnx * pnx + pny * pny + pnz * pnz) + 1e-6
        pnx, pny, pnz = pnx / pmag, pny / pmag, pnz / pmag

        ndotl = np.clip(pnx * lx + pny * ly + pnz * lz, 0.0, 1.0)
        ndotv = np.clip(pnz, 0.0, 1.0)
        ndoth = np.clip(pnx * hx + pny * hy + pnz * hz, 0.0, 1.0)

        fresnel = (1.0 - ndotv) ** 2.4
        spec = ndoth ** 26.0
        soft_mask = np.where(inside, np.maximum(0.0, 1.0 - r2) ** 1.25, 0.0)
        fw = float(foam_weight[idx])
        depth_shade = max(0.45, min(1.15, 0.78 + 0.25 * d + 0.14 * float(ry[idx])))

        # Beer-Lambert aqua water core + Fresnel rim + crisp Blinn-Phong specular highlight + foam crest
        base_r = (0.14 + 0.72 * fw) * (0.45 + 0.55 * ndotl) * depth_shade
        base_g = (0.62 + 0.34 * fw) * (0.50 + 0.50 * ndotl) * depth_shade
        base_b = (0.94 + 0.06 * fw) * (0.58 + 0.42 * ndotl) * depth_shade

        sr = np.clip(base_r + 0.62 * fresnel + 0.95 * spec, 0.0, 1.0)
        sg = np.clip(base_g + 0.72 * fresnel + 0.98 * spec, 0.0, 1.0)
        sb = np.clip(base_b + 0.80 * fresnel + 1.00 * spec, 0.0, 1.0)
        sa_pix = np.clip(soft_mask * (0.72 + 0.26 * fresnel + 0.22 * fw + 0.25 * spec), 0.0, 1.0)

        sub = canvas[y0 : y1 + 1, x0 : x1 + 1]
        sub_z = zbuf[y0 : y1 + 1, x0 : x1 + 1]
        # Front-over / soft depth blend
        upd = inside & (d >= sub_z - 0.35)
        a_src = np.where(upd, sa_pix, 0.0)
        a_dst = sub[..., 3]
        a_out = a_src + a_dst * (1.0 - a_src)
        safe_out = np.maximum(a_out, 1e-6)
        sub[..., 0] = (sr * a_src + sub[..., 0] * a_dst * (1.0 - a_src)) / safe_out
        sub[..., 1] = (sg * a_src + sub[..., 1] * a_dst * (1.0 - a_src)) / safe_out
        sub[..., 2] = (sb * a_src + sub[..., 2] * a_dst * (1.0 - a_src)) / safe_out
        sub[..., 3] = a_out
        sub_z[upd & (d > sub_z)] = d

    return np.clip(canvas * 255.0, 0, 255).astype(np.uint8)


def bake_water_spray(
    name: str,
    out_dir: str,
    frames: int = 16,
    cell: int = 64,
    seed: int = 1,
    cols: int = 20,
    rows: int = 20,
    use_blender: bool = False,
    blender_exe: str | None = None,
) -> dict[str, Any]:
    """Simulate a wave crest breaking into ballistic spray droplets + multi-angle Fresnel impostors."""
    rng = np.random.default_rng(seed)
    n = 32
    h = np.zeros((n, n), dtype=np.float64)
    v = np.zeros((n, n), dtype=np.float64)
    foam = np.zeros((n, n), dtype=np.float64)
    yy, xx = np.mgrid[0:n, 0:n]
    cx, cy = (n - 1) * 0.5, (n - 1) * 0.5
    r2 = ((xx - cx) ** 2 + (yy - cy) ** 2) / ((n * 0.18) ** 2)
    h = 0.38 * np.exp(-r2) - 0.14 * np.exp(-r2 * 0.45) * r2

    droplets: list[dict[str, float]] = []
    view_cells: dict[int, list[np.ndarray]] = {yaw: [] for yaw in IMPOSTOR_VIEWS}
    seq_frames: list[list[float]] = []

    # CFL-stable explicit 2D wave parameters: sqrt(c2) * dt / dx = 0.49 < 0.707
    dt = 0.014
    c2 = 1.2
    dx = 1.0 / n
    breakaway_count = 0

    for _f in range(frames):
        for _ in range(5):
            p = np.pad(h, 1, mode="edge")
            lap = (p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:] - 4.0 * h) / (dx * dx)
            acc = c2 * lap - 0.42 * v
            v = np.clip(v + acc * dt, -6.0, 6.0)
            h = np.clip(h + v * dt, -1.2, 1.2)

            gx, gy = np.gradient(h)
            steepness = np.sqrt(gx * gx + gy * gy)
            crest = (steepness > 0.025) & (np.abs(v) > 0.08)
            if np.any(crest):
                foam[crest] = np.clip(foam[crest] + 0.45, 0.0, 1.0)
                ys, xs = np.where(crest)
                for _k in range(min(6, len(xs))):
                    idx = int(rng.integers(0, len(xs)))
                    ix, iy = int(xs[idx]), int(ys[idx])
                    droplets.append(
                        {
                            "x": (ix / (n - 1)) - 0.5,
                            "y": float(h[iy, ix]) + 0.03,
                            "z": (iy / (n - 1)) - 0.5,
                            "vx": float(-gx[iy, ix]) * 1.4 + float(rng.normal(0.0, 0.15)),
                            "vy": float(v[iy, ix]) * 1.2 + 0.58,
                            "vz": float(-gy[iy, ix]) * 1.4 + float(rng.normal(0.0, 0.15)),
                            "life": 0.48,
                            "size": float(rng.uniform(0.045, 0.075)),
                        }
                    )
                    breakaway_count += 1

            foam *= 0.94
            alive: list[dict[str, float]] = []
            for d in droplets:
                d["vy"] -= 2.4 * dt
                d["x"] += d["vx"] * dt
                d["y"] += d["vy"] * dt
                d["z"] += d["vz"] * dt
                d["life"] -= dt
                if d["life"] > 0.0 and d["y"] > -0.1:
                    alive.append(d)
            droplets = alive

        # Sample mesh sequence vertices on (cols+1) x (rows+1)
        flat: list[float] = []
        surf_pts: list[tuple[float, float, float]] = []
        surf_nrms: list[tuple[float, float, float]] = []
        surf_rad: list[float] = []
        surf_foam: list[float] = []
        dh_y, dh_x = np.gradient(h)

        for j in range(rows + 1):
            vj = int(round((j / rows) * (n - 1)))
            for i in range(cols + 1):
                ui = int(round((i / cols) * (n - 1)))
                px = (i / cols) - 0.5
                py = float(h[vj, ui])
                pz = (j / rows) - 0.5
                flat.extend([round(px, 4), round(py, 4), round(pz, 4)])
                fm = float(foam[vj, ui])
                if fm > 0.04 or abs(py) > 0.03:
                    nx, ny, nz = -float(dh_x[vj, ui]) * 4.0, 1.0, -float(dh_y[vj, ui]) * 4.0
                    nm = math.sqrt(nx * nx + ny * ny + nz * nz) + 1e-6
                    surf_pts.append((px, py, pz))
                    surf_nrms.append((nx / nm, ny / nm, nz / nm))
                    surf_rad.append(0.065 + 0.035 * fm)
                    surf_foam.append(min(1.0, fm * 1.15))
        seq_frames.append(flat)

        # Combine active wave/foam crest points + ballistic spray droplets
        for d in droplets:
            surf_pts.append((d["x"], d["y"], d["z"]))
            surf_nrms.append((0.0, 0.85, 0.52))
            surf_rad.append(d["size"])
            surf_foam.append(0.85)

        pts_arr = np.asarray(surf_pts, dtype=np.float32) if surf_pts else np.zeros((0, 3), dtype=np.float32)
        nrm_arr = np.asarray(surf_nrms, dtype=np.float32) if surf_nrms else np.zeros((0, 3), dtype=np.float32)
        rad_arr = np.asarray(surf_rad, dtype=np.float32) if surf_rad else np.zeros((0,), dtype=np.float32)
        fm_arr = np.asarray(surf_foam, dtype=np.float32) if surf_foam else np.zeros((0,), dtype=np.float32)

        for yaw in IMPOSTOR_VIEWS:
            view_cells[yaw].append(
                _render_liquid_fresnel_frame(
                    pts_arr,
                    nrm_arr,
                    rad_arr,
                    fm_arr,
                    cell=cell,
                    yaw_deg=float(yaw),
                    cam_pitch=0.58,
                    scale_xy=0.72,
                    y_bias=0.58,
                )
            )

    os.makedirs(out_dir, exist_ok=True)
    seq_path = os.path.join(out_dir, f"{name}.seq.json").replace("\\", "/")
    sheet_path = os.path.join(out_dir, f"{name}_spray.png").replace("\\", "/")
    meta_path = os.path.join(out_dir, f"{name}.sim.json").replace("\\", "/")
    with open(seq_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"cols": cols, "rows": rows, "fps": 24, "frames": seq_frames}, fh)

    renderer = "cpu_fresnel"
    view_paths: dict[str, str] = {}
    if use_blender:
        cycles_views = _try_blender_cycles_liquid(seq_path, out_dir, name, cell, IMPOSTOR_VIEWS, blender_exe=blender_exe)
        if cycles_views is not None:
            view_paths = cycles_views
            shutil.copyfile(view_paths["0"], sheet_path)
            renderer = "blender_cycles"
        else:
            renderer = "cpu_fresnel_fallback"

    if not view_paths:
        for yaw in IMPOSTOR_VIEWS:
            sheet = _pack_sheet(view_cells[yaw], cell)
            vp = os.path.join(out_dir, f"{name}_view_{yaw}.png").replace("\\", "/")
            Image.fromarray(sheet).save(vp)
            view_paths[str(yaw)] = vp
            if yaw == 0:
                Image.fromarray(sheet).save(sheet_path)

    gcols, grows = _grid_dims(frames)
    meta = {
        "schema": 1,
        "recipe": "water_spray",
        "name": name,
        "renderer": renderer,
        "shading": "fresnel_specular",
        "frames": frames,
        "grid": [gcols, grows],
        "cell": cell,
        "seq": seq_path,
        "spray_sheet": sheet_path,
        "views": view_paths,
        "roblox_views_manifest": {str(y): f"{name}_view_{y}" for y in IMPOSTOR_VIEWS},
    }
    with open(meta_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(meta, fh, indent=2)
        fh.write("\n")

    primary = np.asarray(Image.open(sheet_path))
    # Specular highlight presence metric (bright pixels > 225)
    spec_ratio = float((primary[..., :3].max(axis=-1) > 220).mean())
    return {
        "outputs": {
            "seq": seq_path,
            "spray_sheet": sheet_path,
            "views": view_paths,
            "meta": meta_path,
        },
        "metrics": {
            "frames": frames,
            "renderer": renderer,
            "breakaway_droplets": breakaway_count,
            "max_foam": round(float(foam.max()), 4),
            "specular_coverage": round(spec_ratio, 4),
            "view_count": len(view_paths),
        },
    }


def bake_liquid_splash_3d(
    name: str,
    out_dir: str,
    frames: int = 16,
    cell: int = 64,
    seed: int = 1,
    cols: int = 24,
    rows: int = 10,
    use_blender: bool = False,
    blender_exe: str | None = None,
) -> dict[str, Any]:
    """Bake a 3D radial crown liquid splash mesh sequence + Fresnel/specular multi-angle impostors."""
    rng = np.random.default_rng(seed)
    lobes = 12
    lobe_phases = rng.uniform(0.0, 0.45, size=lobes)
    lobe_heights = rng.uniform(0.82, 1.22, size=lobes)
    seq_frames: list[list[float]] = []
    view_cells: dict[int, list[np.ndarray]] = {yaw: [] for yaw in IMPOSTOR_VIEWS}

    for f in range(frames):
        k = f / max(1, frames - 1)
        rise = math.sin(math.pi * min(1.0, k * 1.15)) ** 0.75
        spread = 0.38 + 0.62 * (1.0 - (1.0 - k) ** 2)
        flat: list[float] = []
        grid_pts = np.zeros((rows + 1, cols + 1, 3), dtype=np.float32)

        for j in range(rows + 1):
            v = j / rows
            for i in range(cols + 1):
                u = i / cols
                ang = u * math.pi * 2.0
                li = i % lobes
                crown_mod = 1.0 + 0.30 * math.sin(lobes * ang + lobe_phases[li]) * (v ** 1.25) * lobe_heights[li]
                # Slight asymmetric tilt so multi-angle yaw impostors exhibit authentic 3D silhouette shift
                asym = 1.0 + 0.16 * math.cos(ang - 0.5) * v
                r = (0.35 + 0.65 * (v ** 1.4)) * spread * crown_mod * asym
                y = (v * rise * 1.18) * crown_mod - (0.34 * (k ** 2) * v)
                x = math.cos(ang) * r
                z = math.sin(ang) * r
                flat.extend([round(x, 4), round(y, 4), round(z, 4)])
                grid_pts[j, i] = (x, y, z)
        seq_frames.append(flat)

        # Compute smooth analytical surface normals via central differences on the (rows+1, cols+1) grid
        du = np.gradient(grid_pts, axis=1)
        dv = np.gradient(grid_pts, axis=0)
        nrm_grid = np.cross(dv, du)
        nrm_len = np.linalg.norm(nrm_grid, axis=-1, keepdims=True) + 1e-6
        nrm_grid = nrm_grid / nrm_len

        pts_list: list[np.ndarray] = [grid_pts.reshape(-1, 3)]
        nrm_list: list[np.ndarray] = [nrm_grid.reshape(-1, 3)]
        v_coord = np.repeat(np.linspace(0.0, 1.0, rows + 1, dtype=np.float32), cols + 1)
        rad_list: list[np.ndarray] = [0.068 - 0.022 * v_coord]
        foam_list: list[np.ndarray] = [np.clip((v_coord - 0.60) * 2.1, 0.0, 0.85)]

        # Detached crown-tip ballistic droplets once splash rises
        if k > 0.12:
            drop_pts = []
            drop_nrm = []
            drop_rad = []
            drop_fm = []
            for i in range(0, cols, 2):
                tip = grid_pts[rows, i]
                radial_dir = tip / (float(np.linalg.norm(tip)) + 1e-6)
                flight = (k - 0.12) * 0.55
                dp = tip + radial_dir * flight + np.array([0.0, 0.25 * rise - 0.45 * flight * flight, 0.0], dtype=np.float32)
                drop_pts.append(dp)
                drop_nrm.append(radial_dir)
                drop_rad.append(0.042)
                drop_fm.append(0.92)
            pts_list.append(np.asarray(drop_pts, dtype=np.float32))
            nrm_list.append(np.asarray(drop_nrm, dtype=np.float32))
            rad_list.append(np.asarray(drop_rad, dtype=np.float32))
            foam_list.append(np.asarray(drop_fm, dtype=np.float32))

        pts_all = np.concatenate(pts_list, axis=0)
        nrm_all = np.concatenate(nrm_list, axis=0)
        rad_all = np.concatenate(rad_list, axis=0)
        fm_all = np.concatenate(foam_list, axis=0)

        for yaw in IMPOSTOR_VIEWS:
            view_cells[yaw].append(
                _render_liquid_fresnel_frame(
                    pts_all,
                    nrm_all,
                    rad_all,
                    fm_all,
                    cell=cell,
                    yaw_deg=float(yaw),
                    cam_pitch=0.36,
                    scale_xy=0.40,
                    y_bias=0.72,
                )
            )

    os.makedirs(out_dir, exist_ok=True)
    seq_path = os.path.join(out_dir, f"{name}.seq.json").replace("\\", "/")
    sheet_path = os.path.join(out_dir, f"{name}.png").replace("\\", "/")
    meta_path = os.path.join(out_dir, f"{name}.sim.json").replace("\\", "/")
    with open(seq_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"cols": cols, "rows": rows, "fps": 24, "frames": seq_frames}, fh)

    renderer = "cpu_fresnel"
    view_paths: dict[str, str] = {}
    if use_blender:
        cycles_views = _try_blender_cycles_liquid(seq_path, out_dir, name, cell, IMPOSTOR_VIEWS, blender_exe=blender_exe)
        if cycles_views is not None:
            view_paths = cycles_views
            shutil.copyfile(view_paths["0"], sheet_path)
            renderer = "blender_cycles"
        else:
            renderer = "cpu_fresnel_fallback"

    if not view_paths:
        for yaw in IMPOSTOR_VIEWS:
            sheet = _pack_sheet(view_cells[yaw], cell)
            vp = os.path.join(out_dir, f"{name}_view_{yaw}.png").replace("\\", "/")
            Image.fromarray(sheet).save(vp)
            view_paths[str(yaw)] = vp
            if yaw == 0:
                Image.fromarray(sheet).save(sheet_path)

    # Check Z-depth variation (must not be flat 2D)
    z_coords = [seq_frames[len(seq_frames) // 2][k + 2] for k in range(0, len(seq_frames[0]), 3)]
    z_span = round(max(z_coords) - min(z_coords), 4)

    gcols, grows = _grid_dims(frames)
    meta = {
        "schema": 1,
        "recipe": "liquid_3d",
        "name": name,
        "renderer": renderer,
        "shading": "fresnel_specular",
        "frames": frames,
        "grid": [gcols, grows],
        "cell": cell,
        "seq": seq_path,
        "flipbook": sheet_path,
        "views": view_paths,
        "roblox_views_manifest": {str(y): f"{name}_view_{y}" for y in IMPOSTOR_VIEWS},
    }
    with open(meta_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(meta, fh, indent=2)
        fh.write("\n")

    # Measure multi-angle view diversity (0 deg vs 90 deg)
    img0 = np.asarray(Image.open(view_paths["0"]), dtype=np.float32)
    img90 = np.asarray(Image.open(view_paths["90"]), dtype=np.float32)
    view_diff = float(np.abs(img0 - img90).mean())

    return {
        "outputs": {
            "seq": seq_path,
            "flipbook": sheet_path,
            "views": view_paths,
            "meta": meta_path,
        },
        "metrics": {
            "frames": frames,
            "renderer": renderer,
            "z_depth_span": z_span,
            "vertices_per_frame": (cols + 1) * (rows + 1),
            "view_count": len(view_paths),
            "yaw_view_delta": round(view_diff, 3),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sim_fx.py")
    parser.add_argument("recipe", choices=("smoke", "fire", "water_spray", "liquid_3d"))
    parser.add_argument("--name", required=True)
    parser.add_argument("--out", default=os.path.join("build", "vfx", "sim_fx"))
    parser.add_argument("--frames", type=int, default=16)
    parser.add_argument("--cell", type=int, default=64)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--gpu", action="store_true", help="Bridge smoke/fire to kit/vfx/gpusim.py when torch+CUDA is available")
    parser.add_argument("--blender", action="store_true", help="Render water_spray/liquid_3d multi-angle sheets via Cycles when Blender is available")
    parser.add_argument("--blender-exe", default=None, help="Explicit path to Blender executable")
    ns = parser.parse_args(argv)

    if ns.recipe in ("smoke", "fire"):
        res = bake_smoke_fire(
            ns.recipe,
            ns.name,
            ns.out,
            frames=ns.frames,
            cell=ns.cell,
            seed=ns.seed,
            use_gpu=ns.gpu,
        )
    elif ns.recipe == "water_spray":
        res = bake_water_spray(
            ns.name,
            ns.out,
            frames=ns.frames,
            cell=ns.cell,
            seed=ns.seed,
            use_blender=ns.blender,
            blender_exe=ns.blender_exe,
        )
    else:
        res = bake_liquid_splash_3d(
            ns.name,
            ns.out,
            frames=ns.frames,
            cell=ns.cell,
            seed=ns.seed,
            use_blender=ns.blender,
            blender_exe=ns.blender_exe,
        )

    print(
        json.dumps(
            {
                "schema": 1,
                "status": "pass",
                "summary": f"sim_fx {ns.recipe} '{ns.name}': {ns.frames} frames baked",
                "next_action": "none",
                **res,
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
