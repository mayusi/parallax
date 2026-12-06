"""shell_library.py — Pre-baked, UV-unwrapped static MeshPart VFX shell generator.

Generates the 16 canonical, double-sided, UV-unwrapped static VFX shells as .obj
files (plus optional Blender .fbx export via --blender) and maintains the manifest
assets/effects/_shells.json.

Static shells work in 100% of published Roblox games without requiring
EditableMesh / "Allow Mesh & Image APIs", eliminating silent runtime mesh drops
and MeshStandIn ball pop-in.

Usage:
  python kit/vfx/shell_library.py build [--out build/vfxshells] [--registry assets/effects/_shells.json] [--blender] [names...]
  python kit/vfx/shell_library.py verify [--registry assets/effects/_shells.json]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
from typing import Any, Callable

TAU = math.pi * 2.0


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def _hash(i: int, seed: float = 1.0) -> float:
    x = math.sin(i * 12.9898 + seed * 78.233) * 43758.5453
    return x - math.floor(x)


class ShellGeo:
    """Double-sided triangle mesh container with [0, 1] clamped UVs."""

    def __init__(self) -> None:
        self.verts: list[tuple[float, float, float]] = []
        self.uvs: list[tuple[float, float]] = []
        self.tris: list[tuple[int, int, int]] = []

    def add_grid(
        self,
        cols: int,
        rows: int,
        pos_fn: Callable[[float, float], tuple[float, float, float]],
        uv_fn: Callable[[float, float], tuple[float, float]] | None = None,
    ) -> None:
        base = len(self.verts)
        w = cols + 1
        for j in range(rows + 1):
            v = j / rows
            for i in range(cols + 1):
                u = i / cols
                self.verts.append(pos_fn(u, v))
                uv = uv_fn(u, v) if uv_fn else (u, v)
                self.uvs.append((_clamp01(uv[0]), _clamp01(uv[1])))
        for j in range(rows):
            for i in range(cols):
                a = base + j * w + i
                b = a + 1
                c = a + w + 1
                d = a + w
                # Front + back winding so every runtime MeshPart renders double-sided
                self.tris.append((a, b, c))
                self.tris.append((a, c, d))
                self.tris.append((a, c, b))
                self.tris.append((a, d, c))

    def bounds(self) -> tuple[float, float, float]:
        if not self.verts:
            return (0.05, 0.05, 0.05)
        xs = [p[0] for p in self.verts]
        ys = [p[1] for p in self.verts]
        zs = [p[2] for p in self.verts]
        return (
            round(max(max(xs) - min(xs), 0.05), 4),
            round(max(max(ys) - min(ys), 0.05), 4),
            round(max(max(zs) - min(zs), 0.05), 4),
        )

    def to_obj(self, name: str) -> str:
        lines = [f"# Parallax static VFX shell: {name}", f"o {name}"]
        for x, y, z in self.verts:
            lines.append(f"v {x:.6f} {y:.6f} {z:.6f}")
        for u, v in self.uvs:
            lines.append(f"vt {u:.6f} {v:.6f}")
        for a, b, c in self.tris:
            ia, ib, ic = a + 1, b + 1, c + 1
            lines.append(f"f {ia}/{ia} {ib}/{ib} {ic}/{ic}")
        return "\n".join(lines) + "\n"


def _build_slash_crescent() -> ShellGeo:
    g = ShellGeo()
    arc_rad = math.radians(170.0)
    cols, rows = 40, 4

    def pos(u: float, v: float) -> tuple[float, float, float]:
        ang = (u - 0.5) * arc_rad
        taper = math.sin(math.pi * u) ** 0.75
        width = 0.42 * taper
        r_mid = 1.0
        r = r_mid + (v - 0.5) * width
        bow = math.sin(math.pi * v) * 0.04 * taper
        return (math.sin(ang) * r, bow, -math.cos(ang) * r)

    g.add_grid(cols, rows, pos)
    return g


def _build_slash_double_arc() -> ShellGeo:
    g = ShellGeo()
    # Primary outer crescent ribbon
    arc_outer = math.radians(175.0)

    def pos_outer(u: float, v: float) -> tuple[float, float, float]:
        ang = (u - 0.5) * arc_outer
        taper = math.sin(math.pi * u) ** 0.72
        width = 0.38 * taper
        r = 1.0 + (v - 0.5) * width
        bow = math.sin(math.pi * v) * 0.045 * taper + 0.04
        return (math.sin(ang) * r, bow, -math.cos(ang) * r)

    g.add_grid(36, 4, pos_outer)

    # Secondary inner trailing crescent ribbon
    arc_inner = math.radians(145.0)

    def pos_inner(u: float, v: float) -> tuple[float, float, float]:
        ang = (u - 0.5) * arc_inner
        taper = math.sin(math.pi * u) ** 0.8
        width = 0.24 * taper
        r = 0.68 + (v - 0.5) * width
        bow = -0.06 + math.sin(math.pi * v) * 0.03 * taper
        return (math.sin(ang) * r, bow, -math.cos(ang) * r)

    g.add_grid(28, 3, pos_inner)
    return g


def _build_slash_thrust_lance() -> ShellGeo:
    g = ShellGeo()

    # Main 4-fluted tapered piercing lance along +Y
    def pos_lance(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        flute = 1.0 + 0.12 * math.cos(4.0 * ang)
        r = max(0.012, 0.36 * ((1.0 - v) ** 0.85) * flute)
        y = v * 2.0
        return (math.cos(ang) * r, y, math.sin(ang) * r)

    g.add_grid(24, 10, pos_lance)

    # Trailing thrust shock collar near base
    def pos_collar(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        r = 0.56 * (1.0 - v) + 0.22 * v
        y = v * 0.72
        return (math.cos(ang) * r, y, math.sin(ang) * r)

    g.add_grid(24, 4, pos_collar)
    return g


def _build_beam_cone() -> ShellGeo:
    g = ShellGeo()
    cols, rows = 32, 8

    def pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        r = 1.0 + (0.35 - 1.0) * v
        return (math.cos(ang) * r, v, math.sin(ang) * r)

    g.add_grid(cols, rows, pos)
    return g


def _build_beam_cylinder_ribbed() -> ShellGeo:
    g = ShellGeo()
    cols, rows = 32, 16

    def pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        rib = 0.85 + 0.15 * math.sin(v * 6.0 * math.pi)
        return (math.cos(ang) * rib, v, math.sin(ang) * rib)

    g.add_grid(cols, rows, pos)
    return g


def _build_shockwave_ring() -> ShellGeo:
    g = ShellGeo()
    cols, rows = 48, 2
    inner, outer = 0.62, 1.0

    def pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        r = inner + (outer - inner) * v
        return (math.cos(ang) * r, 0.0, math.sin(ang) * r)

    g.add_grid(cols, rows, pos)
    return g


def _build_shockwave_dome() -> ShellGeo:
    g = ShellGeo()
    cols, rows = 32, 10

    def pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        lat = v * (math.pi * 0.5)
        r = math.cos(lat)
        return (math.cos(ang) * r, math.sin(lat), math.sin(ang) * r)

    g.add_grid(cols, rows, pos)
    return g


def _build_shockwave_torus() -> ShellGeo:
    g = ShellGeo()
    cols, rows = 36, 12
    major_r = 0.80
    minor_r = 0.20

    def pos(u: float, v: float) -> tuple[float, float, float]:
        theta = u * TAU
        phi = v * TAU
        ring_r = major_r + minor_r * math.cos(phi)
        return (math.cos(theta) * ring_r, minor_r * math.sin(phi), math.sin(theta) * ring_r)

    g.add_grid(cols, rows, pos)
    return g


def _build_vortex_spiral() -> ShellGeo:
    g = ShellGeo()
    cols, rows = 72, 2
    turns, width = 2.0, 0.24

    def pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * turns * TAU
        r = 0.55 + 0.45 * u
        return (math.cos(ang) * r, u + (v - 0.5) * width, math.sin(ang) * r)

    g.add_grid(cols, rows, pos)
    return g


def _build_lightning_bolt() -> ShellGeo:
    g = ShellGeo()
    kinks = 8
    amp = 0.28
    width = 0.06
    pts: list[tuple[float, float, float]] = []
    for j in range(kinks + 1):
        is_end = j in (0, kinks)
        x = 0.0 if is_end else (_hash(2 * j, 7.0) - 0.5) * 2.0 * amp
        z = 0.0 if is_end else (_hash(2 * j + 1, 7.0) - 0.5) * 2.0 * amp
        pts.append((x, j / kinks, z))

    def pos(u: float, v: float) -> tuple[float, float, float]:
        sv = min(v * kinks, kinks - 1e-6)
        j = int(math.floor(sv))
        f = sv - j
        p0, p1 = pts[j], pts[j + 1]
        cx = p0[0] + (p1[0] - p0[0]) * f
        cy = p0[1] + (p1[1] - p0[1]) * f
        cz = p0[2] + (p1[2] - p0[2]) * f
        r = width * (0.35 + 0.65 * (math.sin(math.pi * v) ** 0.5))
        ang = u * TAU
        return (cx + math.cos(ang) * r, cy, cz + math.sin(ang) * r)

    g.add_grid(6, kinks * 2, pos)
    return g


def _build_aura_crown() -> ShellGeo:
    g = ShellGeo()
    count = 16
    rings = 4
    radius = 0.72
    lean = 0.35
    base_w = 0.24
    for i in range(count):
        ang = (i + _hash(4 * i, 3.0) * 0.65) / count * TAU
        r0 = radius + (_hash(4 * i + 1, 3.0) - 0.5) * 0.25
        h = 0.65 + 0.35 * _hash(4 * i + 2, 3.0)
        w = base_w * (0.75 + 0.5 * _hash(4 * i + 3, 3.0))
        ox, oz = math.cos(ang), math.sin(ang)
        for px, pz in ((-oz, ox), (ox, oz)):
            def pos(u: float, v: float, _ox=ox, _oz=oz, _px=px, _pz=pz, _r0=r0, _h=h, _w=w) -> tuple[float, float, float]:
                rad = _r0 + lean * _h * (v ** 1.5)
                sw = (u - 0.5) * _w * ((1.0 - v) ** 0.9) * min(1.0, v / 0.18 + 0.15)
                return (_ox * rad + _px * sw, _h * v, _oz * rad + _pz * sw)

            g.add_grid(1, rings, pos)
    return g


def _build_ground_crack_disc() -> ShellGeo:
    g = ShellGeo()
    cols, rows = 36, 4

    def pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        return (math.cos(ang) * v, 0.0, math.sin(ang) * v)

    def uv(u: float, v: float) -> tuple[float, float]:
        ang = u * TAU
        return (0.5 + 0.5 * math.cos(ang) * v, 0.5 + 0.5 * math.sin(ang) * v)

    g.add_grid(cols, rows, pos, uv)
    return g


def _build_ground_crater_bowl() -> ShellGeo:
    g = ShellGeo()
    cols, rows = 36, 10
    rim_split = 0.68

    def pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        if v < rim_split:
            t = v / rim_split
            y = -0.35 * (1.0 - t * t)
        else:
            t = (v - rim_split) / (1.0 - rim_split)
            jagged = 0.84 + 0.16 * math.sin(9.0 * ang + 0.7 * math.cos(5.0 * ang))
            y = 0.22 * math.sin(t * math.pi) * jagged
        return (math.cos(ang) * v, y, math.sin(ang) * v)

    def uv(u: float, v: float) -> tuple[float, float]:
        ang = u * TAU
        return (0.5 + 0.5 * math.cos(ang) * v, 0.5 + 0.5 * math.sin(ang) * v)

    g.add_grid(cols, rows, pos, uv)
    return g


def _build_impact_starburst() -> ShellGeo:
    g = ShellGeo()
    ray_count = 14
    golden = math.pi * (3.0 - math.sqrt(5.0))
    for i in range(ray_count):
        # Fibonacci sphere direction for balanced 3D starburst coverage
        dy = 1.0 - 2.0 * (i + 0.5) / ray_count
        rad_xz = math.sqrt(max(0.0, 1.0 - dy * dy))
        theta = golden * i
        dx = math.cos(theta) * rad_xz
        dz = math.sin(theta) * rad_xz
        length = 0.72 + 0.32 * _hash(i, 11.0)
        max_w = 0.11 + 0.05 * _hash(i + 31, 11.0)

        # Build two orthonormal tangent vectors for crossed diamond blades
        ref = (0.0, 1.0, 0.0) if abs(dy) < 0.85 else (1.0, 0.0, 0.0)
        tx = dy * ref[2] - dz * ref[1]
        ty = dz * ref[0] - dx * ref[2]
        tz = dx * ref[1] - dy * ref[0]
        tm = math.sqrt(tx * tx + ty * ty + tz * tz) + 1e-8
        tx, ty, tz = tx / tm, ty / tm, tz / tm
        bx = dy * tz - dz * ty
        by = dz * tx - dx * tz
        bz = dx * ty - dy * tx

        for sx, sy, sz in ((tx, ty, tz), (bx, by, bz)):
            def pos(
                u: float,
                v: float,
                _dx=dx,
                _dy=dy,
                _dz=dz,
                _sx=sx,
                _sy=sy,
                _sz=sz,
                _len=length,
                _mw=max_w,
            ) -> tuple[float, float, float]:
                profile = math.sin(math.pi * v) * ((1.0 - v) ** 0.45)
                half_w = (u - 0.5) * 2.0 * _mw * profile
                dist = v * _len
                return (_dx * dist + _sx * half_w, _dy * dist + _sy * half_w, _dz * dist + _sz * half_w)

            g.add_grid(1, 3, pos)
    return g


def _build_energy_sphere_layered() -> ShellGeo:
    g = ShellGeo()
    cols, rows = 24, 10
    for radius in (0.68, 1.0):
        def pos(u: float, v: float, _rad=radius) -> tuple[float, float, float]:
            ang = u * TAU
            lat = (v - 0.5) * math.pi
            c_lat = math.cos(lat)
            return (math.cos(ang) * c_lat * _rad, math.sin(lat) * _rad, math.sin(ang) * c_lat * _rad)

        g.add_grid(cols, rows, pos)
    return g


def _build_wind_ribbon_wrap() -> ShellGeo:
    g = ShellGeo()
    strands = 3
    cols, rows = 32, 2
    turns = 1.5
    for s in range(strands):
        phase = (s / strands) * TAU
        r_bias = 0.62 + 0.08 * s

        def pos(u: float, v: float, _phase=phase, _rb=r_bias) -> tuple[float, float, float]:
            ang = _phase + u * turns * TAU
            taper = math.sin(math.pi * u) ** 0.7
            width = 0.22 * taper
            r = _rb + 0.30 * u
            y = 1.4 * u + (v - 0.5) * width
            return (math.cos(ang) * r, y, math.sin(ang) * r)

        g.add_grid(cols, rows, pos)
    return g


SHELL_DEFS: dict[str, dict[str, Any]] = {
    "slash_crescent": {"builder": _build_slash_crescent, "pivot": "center", "uvScrollAxis": "u"},
    "slash_double_arc": {"builder": _build_slash_double_arc, "pivot": "center", "uvScrollAxis": "u"},
    "slash_thrust_lance": {"builder": _build_slash_thrust_lance, "pivot": "base", "uvScrollAxis": "v"},
    "beam_cone": {"builder": _build_beam_cone, "pivot": "base", "uvScrollAxis": "v"},
    "beam_cylinder_ribbed": {"builder": _build_beam_cylinder_ribbed, "pivot": "base", "uvScrollAxis": "v"},
    "shockwave_ring": {"builder": _build_shockwave_ring, "pivot": "center", "uvScrollAxis": "v"},
    "shockwave_dome": {"builder": _build_shockwave_dome, "pivot": "center", "uvScrollAxis": "v"},
    "shockwave_torus": {"builder": _build_shockwave_torus, "pivot": "center", "uvScrollAxis": "u"},
    "vortex_spiral": {"builder": _build_vortex_spiral, "pivot": "base", "uvScrollAxis": "u"},
    "lightning_bolt": {"builder": _build_lightning_bolt, "pivot": "base", "uvScrollAxis": "v"},
    "aura_crown": {"builder": _build_aura_crown, "pivot": "base", "uvScrollAxis": "v"},
    "ground_crack_disc": {"builder": _build_ground_crack_disc, "pivot": "center", "uvScrollAxis": "none"},
    "ground_crater_bowl": {"builder": _build_ground_crater_bowl, "pivot": "center", "uvScrollAxis": "v"},
    "impact_starburst": {"builder": _build_impact_starburst, "pivot": "center", "uvScrollAxis": "v"},
    "energy_sphere_layered": {"builder": _build_energy_sphere_layered, "pivot": "center", "uvScrollAxis": "u"},
    "wind_ribbon_wrap": {"builder": _build_wind_ribbon_wrap, "pivot": "base", "uvScrollAxis": "u"},
}


def find_blender(asked: str | None = None) -> str | None:
    """Locate a Blender executable on PATH or standard install locations."""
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


def export_fbx_via_blender(
    obj_path: str,
    fbx_path: str,
    blender_exe: str | None = None,
) -> tuple[bool, str]:
    """Convert a generated .obj shell to .fbx using headless Blender (optional)."""
    exe = find_blender(blender_exe)
    if not exe:
        return False, "blender executable not found"
    py_expr = (
        "import bpy, sys; "
        "bpy.ops.wm.read_factory_settings(use_empty=True); "
        f"obj_p = {os.path.abspath(obj_path)!r}; fbx_p = {os.path.abspath(fbx_path)!r}; "
        "(bpy.ops.wm.obj_import(filepath=obj_p) if hasattr(bpy.ops.wm, 'obj_import') else bpy.ops.import_scene.obj(filepath=obj_p)); "
        "bpy.ops.export_scene.fbx(filepath=fbx_p, use_selection=False, path_mode='AUTO')"
    )
    res = subprocess.run(
        [exe, "-b", "--factory-startup", "--python-exit-code", "2", "--python-expr", py_expr],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if res.returncode != 0 or not os.path.isfile(fbx_path):
        tail = " | ".join(ln.strip() for ln in (res.stdout + "\n" + res.stderr).splitlines() if ln.strip())[-300:]
        return False, tail or f"blender exited with code {res.returncode}"
    return True, fbx_path


def build_shells(
    names: list[str] | None = None,
    out_dir: str = os.path.join("build", "vfxshells"),
    registry_path: str = os.path.join("assets", "effects", "_shells.json"),
    use_blender: bool = False,
    blender_exe: str | None = None,
) -> dict[str, Any]:
    """Generate requested static VFX shells (.obj, plus optional --blender .fbx) and update _shells.json."""
    targets = names if names else list(SHELL_DEFS.keys())
    unknown = [n for n in targets if n not in SHELL_DEFS]
    if unknown:
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"unknown shell(s): {', '.join(unknown)}",
            "next_action": f"choose from: {', '.join(SHELL_DEFS.keys())}",
            "shells": [],
        }

    existing: dict[str, Any] = {}
    if os.path.isfile(registry_path):
        try:
            with open(registry_path, encoding="utf-8") as fh:
                doc = json.load(fh)
            if isinstance(doc, dict) and isinstance(doc.get("shells"), dict):
                existing = doc["shells"]
        except (OSError, ValueError):
            existing = {}

    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(registry_path) or ".", exist_ok=True)

    shells_map = dict(existing)
    built: list[dict[str, Any]] = []
    fbx_exported: list[str] = []
    warnings: list[str] = []
    resolved_blender = find_blender(blender_exe) if use_blender else None
    if use_blender and not resolved_blender:
        warnings.append("blender not found; exported pure-Python .obj shells only")

    for name in targets:
        spec = SHELL_DEFS[name]
        geo = spec["builder"]()
        obj_path = os.path.join(out_dir, f"{name}.obj").replace("\\", "/")
        with open(obj_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(geo.to_obj(name))
        prev_id = ""
        if isinstance(existing.get(name), dict) and isinstance(existing[name].get("assetId"), str):
            prev_id = existing[name]["assetId"]
        entry: dict[str, Any] = {
            "name": name,
            "file": obj_path,
            "assetId": prev_id,
            "tris": len(geo.tris),
            "verts": len(geo.verts),
            "native": list(geo.bounds()),
            "uvScrollAxis": spec["uvScrollAxis"],
            "doubleSided": True,
            "pivot": spec["pivot"],
        }
        if use_blender and resolved_blender:
            fbx_path = os.path.join(out_dir, f"{name}.fbx").replace("\\", "/")
            ok_fbx, info = export_fbx_via_blender(obj_path, fbx_path, blender_exe=resolved_blender)
            if ok_fbx:
                entry["fbx"] = fbx_path
                fbx_exported.append(fbx_path)
            else:
                warnings.append(f"{name}: blender fbx export failed ({info})")
        shells_map[name] = entry
        built.append(entry)

    manifest = {
        "schema": 1,
        "_help": "Pre-baked static MeshPart VFX shell library (kit/vfx/shell_library.py). Upload each .obj/.fbx in Studio and set assetId.",
        "shells": shells_map,
    }
    with open(registry_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, indent=2)
        fh.write("\n")

    return {
        "schema": 1,
        "status": "pass",
        "summary": f"built {len(built)} static VFX shell(s) -> {registry_path}",
        "next_action": "none",
        "shells": built,
        "fbx_exported": fbx_exported,
        "warnings": warnings,
    }


def verify_registry(registry_path: str = os.path.join("assets", "effects", "_shells.json")) -> dict[str, Any]:
    """Verify _shells.json contains all 16 canonical shells and valid .obj geometry."""
    problems: list[str] = []
    if not os.path.isfile(registry_path):
        problems.append(f"missing shell registry: {registry_path}")
        return {
            "schema": 1,
            "status": "fail",
            "summary": problems[0],
            "next_action": "python kit/vfx/shell_library.py build",
            "problems": problems,
            "shells": [],
        }

    with open(registry_path, encoding="utf-8") as fh:
        doc = json.load(fh)
    shells = doc.get("shells") if isinstance(doc, dict) else None
    if not isinstance(shells, dict):
        problems.append("registry missing 'shells' object")
        return {
            "schema": 1,
            "status": "fail",
            "summary": problems[0],
            "next_action": "python kit/vfx/shell_library.py build",
            "problems": problems,
            "shells": [],
        }

    checked: list[dict[str, Any]] = []
    for name in SHELL_DEFS:
        entry = shells.get(name)
        if not isinstance(entry, dict):
            problems.append(f"missing canonical shell '{name}'")
            continue
        obj_file = entry.get("file", "")
        if not os.path.isfile(obj_file):
            problems.append(f"{name}: missing .obj file {obj_file!r}")
            continue
        if not entry.get("doubleSided"):
            problems.append(f"{name}: doubleSided must be true")
        if int(entry.get("tris", 0)) <= 0 or int(entry.get("tris", 0)) > 10000:
            problems.append(f"{name}: invalid tri count {entry.get('tris')}")
        checked.append(entry)

    ok = len(problems) == 0
    return {
        "schema": 1,
        "status": "pass" if ok else "fail",
        "summary": f"verified {len(checked)}/{len(SHELL_DEFS)} static VFX shell(s)" if ok else "; ".join(problems),
        "next_action": "none" if ok else "python kit/vfx/shell_library.py build",
        "problems": problems,
        "shells": checked,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="shell_library.py")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_build = sub.add_parser("build", help="Generate static VFX shell .obj files and _shells.json")
    p_build.add_argument("--out", default=os.path.join("build", "vfxshells"))
    p_build.add_argument("--registry", default=os.path.join("assets", "effects", "_shells.json"))
    p_build.add_argument("--blender", action="store_true", help="Also export .fbx via headless Blender when available")
    p_build.add_argument("--blender-exe", default=None, help="Explicit path to Blender executable")
    p_build.add_argument("names", nargs="*")

    p_ver = sub.add_parser("verify", help="Verify _shells.json and generated shell .obj files")
    p_ver.add_argument("--registry", default=os.path.join("assets", "effects", "_shells.json"))

    ns = parser.parse_args(argv)
    if ns.cmd == "build":
        res = build_shells(
            ns.names,
            out_dir=ns.out,
            registry_path=ns.registry,
            use_blender=ns.blender,
            blender_exe=ns.blender_exe,
        )
    else:
        res = verify_registry(registry_path=ns.registry)
    print(json.dumps(res))
    return 0 if res["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
