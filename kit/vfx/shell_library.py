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
import struct
import subprocess
import sys
from typing import Any, Callable, Iterable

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
        self._smooth_verts: set[int] = set()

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
                self._smooth_verts.add(len(self.verts))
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

    def add_tri(
        self,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
        uv0: tuple[float, float] = (0.0, 0.0),
        uv1: tuple[float, float] = (1.0, 0.0),
        uv2: tuple[float, float] = (0.5, 1.0),
    ) -> None:
        """Append a single crisp flat-faceted double-sided triangle with unshared vertices."""
        base = len(self.verts)
        self.verts.extend((p0, p1, p2))
        self.uvs.extend(
            (
                (_clamp01(uv0[0]), _clamp01(uv0[1])),
                (_clamp01(uv1[0]), _clamp01(uv1[1])),
                (_clamp01(uv2[0]), _clamp01(uv2[1])),
            )
        )
        self.tris.append((base, base + 1, base + 2))
        self.tris.append((base, base + 2, base + 1))

    def count_degenerate_tris(self, eps: float = 1e-8) -> int:
        """Count faces whose edge cross-product magnitude <= eps (zero-area / NaN-normal risk)."""
        degen = 0
        for a, b, c in self.tris:
            ax, ay, az = self.verts[a]
            bx, by, bz = self.verts[b]
            cx, cy, cz = self.verts[c]
            e1x, e1y, e1z = bx - ax, by - ay, bz - az
            e2x, e2y, e2z = cx - ax, cy - ay, cz - az
            nx = e1y * e2z - e1z * e2y
            ny = e1z * e2x - e1x * e2z
            nz = e1x * e2y - e1y * e2x
            if math.sqrt(nx * nx + ny * ny + nz * nz) <= eps:
                degen += 1
        return degen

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

    def compute_normals(self) -> list[tuple[float, float, float]]:
        """Compute area-weighted unit vertex normals (seam-welded for smooth grids, flat for faceted tris)."""
        n = len(self.verts)
        acc = [[0.0, 0.0, 0.0] for _ in range(n)]
        seen: set[tuple[int, int, int]] = set()
        for a, b, c in self.tris:
            key = tuple(sorted((a, b, c)))
            if key in seen:
                continue
            seen.add(key)
            ax, ay, az = self.verts[a]
            bx, by, bz = self.verts[b]
            cx, cy, cz = self.verts[c]
            e1x, e1y, e1z = bx - ax, by - ay, bz - az
            e2x, e2y, e2z = cx - ax, cy - ay, cz - az
            nx = e1y * e2z - e1z * e2y
            ny = e1z * e2x - e1x * e2z
            nz = e1x * e2y - e1y * e2x
            mag = math.sqrt(nx * nx + ny * ny + nz * nz)
            if mag > 1e-10:
                # Area-weighted accumulation produces smoother curvature across non-uniform polar grids
                for idx in (a, b, c):
                    acc[idx][0] += nx
                    acc[idx][1] += ny
                    acc[idx][2] += nz

        # Weld normals across coincident UV-seam vertices on smooth add_grid surfaces (preserves flat add_tri creases!)
        if self._smooth_verts:
            pos_acc: dict[tuple[int, int, int], list[float]] = {}
            for idx in self._smooth_verts:
                px, py, pz = self.verts[idx]
                pk = (int(round(px * 10000.0)), int(round(py * 10000.0)), int(round(pz * 10000.0)))
                bucket = pos_acc.get(pk)
                if bucket is None:
                    pos_acc[pk] = [acc[idx][0], acc[idx][1], acc[idx][2]]
                else:
                    bucket[0] += acc[idx][0]
                    bucket[1] += acc[idx][1]
                    bucket[2] += acc[idx][2]
            for idx in self._smooth_verts:
                px, py, pz = self.verts[idx]
                pk = (int(round(px * 10000.0)), int(round(py * 10000.0)), int(round(pz * 10000.0)))
                acc[idx] = pos_acc[pk]

        out: list[tuple[float, float, float]] = []
        for nx, ny, nz in acc:
            mag = math.sqrt(nx * nx + ny * ny + nz * nz)
            if mag > 1e-8:
                out.append((nx / mag, ny / mag, nz / mag))
            else:
                out.append((0.0, 1.0, 0.0))
        return out

    def to_obj(self, name: str) -> str:
        normals = self.compute_normals()
        lines = [f"# Parallax static VFX shell: {name}", f"o {name}"]
        for x, y, z in self.verts:
            lines.append(f"v {x:.6f} {y:.6f} {z:.6f}")
        for u, v in self.uvs:
            lines.append(f"vt {u:.6f} {v:.6f}")
        for nx, ny, nz in normals:
            lines.append(f"vn {nx:.6f} {ny:.6f} {nz:.6f}")
        for a, b, c in self.tris:
            ia, ib, ic = a + 1, b + 1, c + 1
            lines.append(f"f {ia}/{ia}/{ia} {ib}/{ib}/{ib} {ic}/{ic}/{ic}")
        return "\n".join(lines) + "\n"

    def to_glb_bytes(self, name: str) -> bytes:
        """Encode double-sided mesh as a valid glTF 2.0 binary (.glb) buffer (zero external deps)."""
        normals = self.compute_normals()
        pos_bytes = bytearray()
        nrm_bytes = bytearray()
        uv_bytes = bytearray()
        min_p = [float("inf"), float("inf"), float("inf")]
        max_p = [float("-inf"), float("-inf"), float("-inf")]

        for (x, y, z), (nx, ny, nz), (u, v) in zip(self.verts, normals, self.uvs):
            pos_bytes.extend(struct.pack("<fff", float(x), float(y), float(z)))
            nrm_bytes.extend(struct.pack("<fff", float(nx), float(ny), float(nz)))
            # glTF 2.0 UV origin is top-left (flip V from OBJ bottom-left)
            uv_bytes.extend(struct.pack("<ff", _clamp01(u), _clamp01(1.0 - v)))
            if x < min_p[0]:
                min_p[0] = float(x)
            if y < min_p[1]:
                min_p[1] = float(y)
            if z < min_p[2]:
                min_p[2] = float(z)
            if x > max_p[0]:
                max_p[0] = float(x)
            if y > max_p[1]:
                max_p[1] = float(y)
            if z > max_p[2]:
                max_p[2] = float(z)

        if not self.verts:
            min_p = [0.0, 0.0, 0.0]
            max_p = [0.0, 0.0, 0.0]

        use_u16 = len(self.verts) < 65536
        idx_fmt = "<HHH" if use_u16 else "<III"
        idx_comp_type = 5123 if use_u16 else 5125
        idx_bytes = bytearray()
        for a, b, c in self.tris:
            idx_bytes.extend(struct.pack(idx_fmt, a, b, c))

        def _pad4(buf: bytearray, pad_byte: bytes = b"\x00") -> bytearray:
            rem = len(buf) % 4
            if rem:
                buf.extend(pad_byte * (4 - rem))
            return buf

        bin_buf = bytearray()
        pos_off = 0
        bin_buf.extend(pos_bytes)
        _pad4(bin_buf)

        nrm_off = len(bin_buf)
        bin_buf.extend(nrm_bytes)
        _pad4(bin_buf)

        uv_off = len(bin_buf)
        bin_buf.extend(uv_bytes)
        _pad4(bin_buf)

        idx_off = len(bin_buf)
        bin_buf.extend(idx_bytes)
        _pad4(bin_buf)

        gltf = {
            "asset": {"version": "2.0", "generator": "Parallax shell_library.py"},
            "scene": 0,
            "scenes": [{"nodes": [0]}],
            "nodes": [{"name": name, "mesh": 0}],
            "materials": [
                {
                    "name": f"{name}_mat",
                    "doubleSided": True,
                    "pbrMetallicRoughness": {
                        "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
                        "metallicFactor": 0.0,
                        "roughnessFactor": 0.5,
                    },
                }
            ],
            "meshes": [
                {
                    "name": name,
                    "primitives": [
                        {
                            "attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
                            "indices": 3,
                            "material": 0,
                            "mode": 4,
                        }
                    ],
                }
            ],
            "buffers": [{"byteLength": len(bin_buf)}],
            "bufferViews": [
                {"buffer": 0, "byteOffset": pos_off, "byteLength": len(pos_bytes), "target": 34962},
                {"buffer": 0, "byteOffset": nrm_off, "byteLength": len(nrm_bytes), "target": 34962},
                {"buffer": 0, "byteOffset": uv_off, "byteLength": len(uv_bytes), "target": 34962},
                {"buffer": 0, "byteOffset": idx_off, "byteLength": len(idx_bytes), "target": 34963},
            ],
            "accessors": [
                {
                    "bufferView": 0,
                    "componentType": 5126,
                    "count": len(self.verts),
                    "type": "VEC3",
                    "min": [round(min_p[0], 6), round(min_p[1], 6), round(min_p[2], 6)],
                    "max": [round(max_p[0], 6), round(max_p[1], 6), round(max_p[2], 6)],
                },
                {
                    "bufferView": 1,
                    "componentType": 5126,
                    "count": len(self.verts),
                    "type": "VEC3",
                },
                {
                    "bufferView": 2,
                    "componentType": 5126,
                    "count": len(self.verts),
                    "type": "VEC2",
                },
                {
                    "bufferView": 3,
                    "componentType": idx_comp_type,
                    "count": len(self.tris) * 3,
                    "type": "SCALAR",
                },
            ],
        }
        json_raw = bytearray(json.dumps(gltf, separators=(",", ":")).encode("utf-8"))
        _pad4(json_raw, b" ")

        total_len = 12 + 8 + len(json_raw) + 8 + len(bin_buf)
        header = struct.pack("<4sII", b"glTF", 2, total_len)
        json_chunk = struct.pack("<II", len(json_raw), 0x4E4F534A) + bytes(json_raw)
        bin_chunk = struct.pack("<II", len(bin_buf), 0x004E4942) + bytes(bin_buf)
        return header + json_chunk + bin_chunk

    def to_fbx_ascii(self, name: str) -> str:
        """Encode double-sided mesh as a valid pure-Python ASCII FBX 7.4 document."""
        normals = self.compute_normals()
        v_flat = ",".join(f"{x:.6f},{y:.6f},{z:.6f}" for x, y, z in self.verts)
        # FBX PolygonVertexIndex negates and subtracts 1 on the last vertex of each polygon
        idx_flat = ",".join(f"{a},{b},{-c - 1}" for a, b, c in self.tris)
        n_flat = ",".join(f"{nx:.6f},{ny:.6f},{nz:.6f}" for nx, ny, nz in normals)
        uv_flat = ",".join(f"{u:.6f},{v:.6f}" for u, v in self.uvs)
        uv_idx = ",".join(f"{a},{b},{c}" for a, b, c in self.tris)
        geom_id = 100001
        model_id = 200001
        return "\n".join(
            [
                "; FBX 7.4.0 project file",
                f"; Parallax static VFX shell: {name}",
                "FBXHeaderExtension:  {",
                "    FBXHeaderVersion: 1003",
                "    FBXVersion: 7400",
                '    Creator: "Parallax shell_library.py"',
                "}",
                "GlobalSettings:  {",
                "    Version: 1000",
                "    Properties70:  {",
                '        P: "UpAxis", "int", "Integer", "",1',
                '        P: "UpAxisSign", "int", "Integer", "",1',
                '        P: "FrontAxis", "int", "Integer", "",2',
                '        P: "FrontAxisSign", "int", "Integer", "",1',
                '        P: "CoordAxis", "int", "Integer", "",0',
                '        P: "CoordAxisSign", "int", "Integer", "",1',
                '        P: "UnitScaleFactor", "double", "Number", "",1',
                "    }",
                "}",
                "Objects:  {",
                f'    Geometry: {geom_id}, "Geometry::{name}", "Mesh" {{',
                f"        Vertices: *{len(self.verts) * 3} {{",
                f"            a: {v_flat}",
                "        }",
                f"        PolygonVertexIndex: *{len(self.tris) * 3} {{",
                f"            a: {idx_flat}",
                "        }",
                "        GeometryVersion: 124",
                "        LayerElementNormal: 0 {",
                "            Version: 101",
                '            Name: ""',
                '            MappingInformationType: "ByVertice"',
                '            ReferenceInformationType: "Direct"',
                f"            Normals: *{len(normals) * 3} {{",
                f"                a: {n_flat}",
                "            }",
                "        }",
                "        LayerElementUV: 0 {",
                "            Version: 101",
                '            Name: "UVMap"',
                '            MappingInformationType: "ByPolygonVertex"',
                '            ReferenceInformationType: "IndexToDirect"',
                f"            UV: *{len(self.uvs) * 2} {{",
                f"                a: {uv_flat}",
                "            }",
                f"            UVIndex: *{len(self.tris) * 3} {{",
                f"                a: {uv_idx}",
                "            }",
                "        }",
                "        Layer: 0 {",
                "            Version: 100",
                "            LayerElement:  {",
                '                Type: "LayerElementNormal"',
                "                TypedIndex: 0",
                "            }",
                "            LayerElement:  {",
                '                Type: "LayerElementUV"',
                "                TypedIndex: 0",
                "            }",
                "        }",
                "    }",
                f'    Model: {model_id}, "Model::{name}", "Mesh" {{',
                "        Version: 232",
                '        Shading: T',
                '        Culling: "CullingOff"',
                "    }",
                "}",
                "Connections:  {",
                f'    C: "OO",{geom_id},{model_id}',
                f'    C: "OO",{model_id},0',
                "}",
                "",
            ]
        )


def _build_slash_crescent() -> ShellGeo:
    g = ShellGeo()
    arc_rad = math.radians(170.0)
    cols, rows = 40, 4

    def pos(u: float, v: float) -> tuple[float, float, float]:
        ang = (u - 0.5) * arc_rad
        taper = max(0.015, math.sin(math.pi * u) ** 0.75)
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
        taper = max(0.015, math.sin(math.pi * u) ** 0.72)
        width = 0.38 * taper
        r = 1.0 + (v - 0.5) * width
        bow = math.sin(math.pi * v) * 0.045 * taper + 0.04
        return (math.sin(ang) * r, bow, -math.cos(ang) * r)

    g.add_grid(36, 4, pos_outer)

    # Secondary inner trailing crescent ribbon
    arc_inner = math.radians(145.0)

    def pos_inner(u: float, v: float) -> tuple[float, float, float]:
        ang = (u - 0.5) * arc_inner
        taper = max(0.015, math.sin(math.pi * u) ** 0.8)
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
        # Clamp polar latitude so top ring keeps non-zero radius (>= 0.018) and never emits NaN normals
        lat = v * (math.pi * 0.494)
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
                sw = (u - 0.5) * _w * max(0.002, (1.0 - v) ** 0.9) * min(1.0, v / 0.18 + 0.15)
                return (_ox * rad + _px * sw, _h * v, _oz * rad + _pz * sw)

            g.add_grid(1, rings, pos)
    return g


def _build_ground_crack_disc() -> ShellGeo:
    g = ShellGeo()
    cols, rows = 36, 4

    def pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        rad = max(0.008, v)
        return (math.cos(ang) * rad, 0.0, math.sin(ang) * rad)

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
        rad = max(0.008, v)
        if v < rim_split:
            t = v / rim_split
            y = -0.35 * (1.0 - t * t)
        else:
            t = (v - rim_split) / (1.0 - rim_split)
            jagged = 0.84 + 0.16 * math.sin(9.0 * ang + 0.7 * math.cos(5.0 * ang))
            y = 0.22 * math.sin(t * math.pi) * jagged
        return (math.cos(ang) * rad, y, math.sin(ang) * rad)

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
                profile = max(0.003, math.sin(math.pi * v) * ((1.0 - v) ** 0.45))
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
            lat = (v - 0.5) * (math.pi * 0.988)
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
            taper = max(0.003, math.sin(math.pi * u) ** 0.7)
            width = 0.22 * taper
            r = _rb + 0.30 * u
            y = 1.4 * u + (v - 0.5) * width
            return (math.cos(ang) * r, y, math.sin(ang) * r)

        g.add_grid(cols, rows, pos)
    return g


def _build_crystal_spire_cluster() -> ShellGeo:
    """5-prism jagged faceted crystal/ice spike cluster rising cleanly from y=0."""
    g = ShellGeo()
    # (ox, oz, base_r, height, tilt_x, tilt_z, yaw)
    spires = (
        (0.0, 0.0, 0.34, 2.0, 0.04, -0.03, 0.2),
        (0.32, 0.14, 0.24, 1.48, 0.32, 0.16, 0.7),
        (-0.30, 0.20, 0.22, 1.32, -0.34, 0.22, 1.4),
        (-0.22, -0.32, 0.23, 1.40, -0.20, -0.35, 2.1),
        (0.28, -0.26, 0.20, 1.16, 0.36, -0.28, 2.9),
    )
    for ox, oz, base_r, h, tx, tz, yaw in spires:
        def pos(
            u: float,
            v: float,
            _ox=ox,
            _oz=oz,
            _br=base_r,
            _h=h,
            _tx=tx,
            _tz=tz,
            _yaw=yaw,
        ) -> tuple[float, float, float]:
            ang = _yaw + u * TAU
            # Crisp faceted crystal shaft tapering cleanly above v=0.62 to a sharp point
            if v < 0.62:
                r = _br * (1.0 - 0.14 * (v / 0.62))
            else:
                t = (v - 0.62) / 0.38
                r = max(0.008, _br * 0.86 * (1.0 - t))
            y = _h * v
            cx = _ox + _tx * y
            cz = _oz + _tz * y
            return (cx + math.cos(ang) * r, y, cz + math.sin(ang) * r)

        g.add_grid(6, 4, pos)
    return g


def _build_claw_rake_triple() -> ShellGeo:
    """3 parallel curved tapered beast-claw slash arcs offset across vertical strata."""
    g = ShellGeo()
    arc_rad = math.radians(165.0)
    strata = (
        (-0.34, 0.94, 0.19, -0.05),
        (0.0, 1.04, 0.22, 0.04),
        (0.34, 0.94, 0.19, -0.05),
    )
    for y_off, r_mid, max_w, ang_shift in strata:
        def pos(
            u: float,
            v: float,
            _y=y_off,
            _rm=r_mid,
            _mw=max_w,
            _as=ang_shift,
        ) -> tuple[float, float, float]:
            ang = (u - 0.5) * arc_rad + _as
            taper = max(0.004, math.sin(math.pi * u) ** 0.72)
            width = _mw * taper
            r = _rm + (v - 0.5) * width
            camber = math.sin(math.pi * v) * 0.035 * taper
            return (math.sin(ang) * r, _y + camber, -math.cos(ang) * r)

        g.add_grid(32, 3, pos)
    return g


def _build_wave_crest_curl() -> ShellGeo:
    """3D curling crescent ocean wave wall with overhanging breaking lip rising from y=0."""
    g = ShellGeo()
    arc_rad = math.radians(115.0)

    def pos(u: float, v: float) -> tuple[float, float, float]:
        ang = (u - 0.5) * arc_rad
        end_taper = 0.25 + 0.75 * (math.sin(math.pi * u) ** 0.45)
        crest_ripple = 1.0 + 0.06 * math.sin(u * 5.0 * math.pi) * (v ** 1.5)
        # Concave curling wave profile: rises smoothly then curls forward over an overhanging lip
        curl_phase = v * math.pi * 0.88
        h = (math.sin(curl_phase) * 1.18 + 0.18 * v) * end_taper * crest_ripple
        r_base = 1.05
        # Pull radius inward as the wave curls over itself (overhanging barrel)
        r_curl = r_base - 0.48 * (1.0 - math.cos(curl_phase)) * end_taper
        return (math.sin(ang) * r_curl, max(0.0, h), -math.cos(ang) * r_curl)

    g.add_grid(36, 12, pos)
    return g


def _build_meteor_boulder() -> ShellGeo:
    """Irregular faceted jagged 3D asteroid/boulder rock centered at origin."""
    g = ShellGeo()
    cols, rows = 14, 8

    def pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        lat = (v - 0.5) * (math.pi * 0.999)
        cl = math.cos(lat)
        sx, sy, sz = math.cos(ang) * cl, math.sin(lat), math.sin(ang) * cl
        # Continuous 3D spherical-harmonic crags so u=0 and u=1 seams match identically
        crag = (
            0.16 * math.sin(3.0 * sx + 2.5 * sy - 2.0 * sz)
            + 0.12 * math.cos(5.0 * sy - 3.5 * sz + 2.0 * sx)
            + 0.08 * math.sin(7.0 * sz + 4.0 * sx - 3.0 * sy)
        )
        r = 0.84 + crag
        return (sx * r, sy * r * 0.92, sz * r)

    g.add_grid(cols, rows, pos)
    return g


def _build_tendril_whip() -> ShellGeo:
    """Tapered S-curved 3D serpentine dragon/whip/tentacle energy body rising from y=0."""
    g = ShellGeo()

    def center(v: float) -> tuple[float, float, float]:
        cx = 0.42 * math.sin(v * 2.0 * math.pi) * (0.25 + 0.75 * v)
        cy = 2.2 * v
        cz = 0.26 * math.sin(v * 3.0 * math.pi + 0.5) * v
        return (cx, cy, cz)

    def pos(u: float, v: float) -> tuple[float, float, float]:
        cx, cy, cz = center(v)
        dv = 0.01
        p0 = center(max(0.0, v - dv))
        p1 = center(min(1.0, v + dv))
        tx, ty, tz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        tm = math.sqrt(tx * tx + ty * ty + tz * tz) + 1e-8
        tx, ty, tz = tx / tm, ty / tm, tz / tm
        # Orthonormal frame around tangent
        ref = (1.0, 0.0, 0.0) if abs(tx) < 0.85 else (0.0, 0.0, 1.0)
        nx = ty * ref[2] - tz * ref[1]
        ny = tz * ref[0] - tx * ref[2]
        nz = tx * ref[1] - ty * ref[0]
        nm = math.sqrt(nx * nx + ny * ny + nz * nz) + 1e-8
        nx, ny, nz = nx / nm, ny / nm, nz / nm
        bx = ty * nz - tz * ny
        by = tz * nx - tx * nz
        bz = tx * ny - ty * nx

        ang = u * TAU
        r = max(0.014, 0.26 * ((1.0 - v) ** 0.85))
        ca, sa = math.cos(ang), math.sin(ang)
        return (
            cx + (nx * ca + bx * sa) * r,
            max(0.0, cy + (ny * ca + by * sa) * r),
            cz + (nz * ca + bz * sa) * r,
        )

    g.add_grid(12, 28, pos)
    return g


def _build_chain_link_helix() -> ShellGeo:
    """Interlocking stylized 3D arcane sealing chain ribbon helix rising from y=0."""
    g = ShellGeo()
    links = 10
    major_a = 0.14  # half-width of oval link
    major_b = 0.20  # half-height of oval link
    tube_r = 0.042

    for k in range(links):
        t_c = (k + 0.5) / links
        helix_ang = t_c * 1.25 * TAU
        helix_r = 0.35 + 0.12 * math.sin(t_c * math.pi)
        cx = math.cos(helix_ang) * helix_r
        cy = 0.20 + t_c * 2.0
        cz = math.sin(helix_ang) * helix_r
        # Alternate link planes by 90 degrees so consecutive links interlock
        plane_yaw = helix_ang + (0.0 if k % 2 == 0 else math.pi * 0.5)
        cyaw, syaw = math.cos(plane_yaw), math.sin(plane_yaw)

        def pos(
            u: float,
            v: float,
            _cx=cx,
            _cy=cy,
            _cz=cz,
            _cyaw=cyaw,
            _syaw=syaw,
        ) -> tuple[float, float, float]:
            theta = u * TAU
            phi = v * TAU
            # Oval link centerline in local XY plane + tube cross-section
            lx = (major_a + tube_r * math.cos(phi)) * math.cos(theta)
            ly = (major_b + tube_r * math.cos(phi)) * math.sin(theta)
            lz = tube_r * math.sin(phi)
            wx = _cx + lx * _cyaw - lz * _syaw
            wy = max(0.0, _cy + ly)
            wz = _cz + lx * _syaw + lz * _cyaw
            return (wx, wy, wz)

        g.add_grid(14, 4, pos)
    return g


def _build_portal_rift_tear() -> ShellGeo:
    """Jagged faceted diamond/lightning-edged dimensional space-crack aperture."""
    g = ShellGeo()
    cols, rows = 24, 6

    def pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        # Tall vertical diamond silhouette with jagged lightning perimeter teeth
        ca, sa = math.cos(ang), math.sin(ang)
        jag = 1.0 + 0.16 * math.sin(7.0 * ang + 0.4) + 0.10 * math.cos(13.0 * ang)
        # Diamond-like pinch toward top/bottom tips
        rx = 0.56 * (abs(ca) ** 1.25) * (1.0 if ca >= 0 else -1.0) * jag
        ry = 1.18 * (abs(sa) ** 0.85) * (1.0 if sa >= 0 else -1.0) * (0.94 + 0.06 * jag)
        # Radial ring v in [0, 1] with inward dimensional funnel depth at center (clamped >= 0.012)
        rv = max(0.012, v)
        depth = -0.24 * ((1.0 - v) ** 1.4) + 0.04 * math.sin(5.0 * ang) * v
        return (rx * rv, ry * rv, depth)

    def uv(u: float, v: float) -> tuple[float, float]:
        ang = u * TAU
        return (0.5 + 0.5 * math.cos(ang) * v, 0.5 + 0.5 * math.sin(ang) * v)

    g.add_grid(cols, rows, pos, uv)
    return g


def _build_shield_hex_dome() -> ShellGeo:
    """Faceted geodesic/hexagonal protective barrier hemisphere centered at origin."""
    g = ShellGeo()
    cols, rows = 18, 6

    def pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        lat = v * (math.pi * 0.494)
        # Subtle 6-fold hexagonal facet ridges on the dome surface
        hex_ridge = 1.0 + 0.025 * math.cos(6.0 * ang) * math.cos(lat)
        r = math.cos(lat) * hex_ridge
        y = math.sin(lat) * hex_ridge
        return (math.cos(ang) * r, y, math.sin(ang) * r)

    g.add_grid(cols, rows, pos)
    return g


def _build_wing_feather_fan() -> ShellGeo:
    """Layered arched energy-wing / seraph-pinion fan blade rising from root (0, 0, 0)."""
    g = ShellGeo()
    pinions = 7
    for k in range(pinions):
        frac = k / max(pinions - 1, 1)  # 0 inner lower -> 1 outer upper primary pinion
        length = 1.15 + 0.78 * (math.sin(frac * math.pi * 0.78 + 0.25))
        elev = math.radians(-12.0 + 62.0 * frac)
        sweep = math.radians(18.0 - 22.0 * frac)
        z_layer = (frac - 0.5) * 0.22
        max_w = 0.16 + 0.05 * (1.0 - abs(frac - 0.55))

        def pos(
            u: float,
            v: float,
            _len=length,
            _elev=elev,
            _sweep=sweep,
            _zl=z_layer,
            _mw=max_w,
        ) -> tuple[float, float, float]:
            # u runs root (0) -> feather tip (1); v runs feather width (0..1)
            arch = 0.24 * math.sin(u * math.pi)
            taper = max(0.004, math.sin(math.pi * (u ** 0.72)) ** 0.75)
            half_w = (v - 0.5) * _mw * taper
            px = math.cos(_elev) * (_len * u)
            py = max(0.0, math.sin(_elev) * (_len * u) + arch + half_w * math.cos(_elev))
            pz = _zl + math.sin(_sweep) * (_len * u) + math.sin(math.pi * v) * 0.025 * taper
            return (px, py, pz)

        g.add_grid(12, 2, pos)
    return g


def _build_flame_lick_crown() -> ShellGeo:
    """Sculpted asymmetric 7-tongue curling fire mantle hugging a fighter base at y=0."""
    g = ShellGeo()
    tongues = 7
    for k in range(tongues):
        base_ang = k * (TAU / tongues) + 0.14 * math.sin(k * 2.3)
        height = 1.45 + 0.72 * (0.5 + 0.5 * math.sin(k * 1.9 + 0.6))
        max_w = 0.28 + 0.10 * math.cos(k * 2.7)
        r_base = 0.68 + 0.10 * math.sin(k * 3.1)
        curl_dir = 1.0 if k % 2 == 0 else -1.0
        curl_amp = 0.42 + 0.16 * math.sin(k * 1.7)

        def pos(
            u: float,
            v: float,
            _ba=base_ang,
            _h=height,
            _mw=max_w,
            _rb=r_base,
            _cd=curl_dir,
            _ca=curl_amp,
        ) -> tuple[float, float, float]:
            # v runs base (0) -> curling licking flame tip (1); u runs across tongue width (0..1)
            # Concave waist pinch hugging body, then outward tip flick
            waist = 1.0 - 0.28 * math.sin(math.pi * (v ** 0.75)) + 0.32 * (v ** 2.1)
            r = _rb * waist
            ang = _ba + _cd * _ca * (v ** 1.6) + 0.14 * math.sin(v * math.pi * 2.2)
            # Tapered width with non-zero floor (zero degenerate tris!)
            taper = max(0.012, (math.sin(math.pi * (v ** 0.68)) ** 0.72) * (1.0 - 0.72 * (v ** 1.8)))
            half_w = (u - 0.5) * _mw * taper
            # Sculpted V-ridge cup across u so tongue catches 3D lighting from all angles
            cup = (1.0 - abs(2.0 * u - 1.0)) * 0.085 * taper
            ca, sa = math.cos(ang), math.sin(ang)
            tx, tz = -sa, ca
            px = ca * (r + cup) + tx * half_w
            py = max(0.0, _h * (v + 0.05 * math.sin(v * math.pi)))
            pz = sa * (r + cup) + tz * half_w
            return (px, py, pz)

        g.add_grid(4, 14, pos)
    return g


def _build_slash_smear_ribbon() -> ShellGeo:
    """Variable-width tapered 3D curved anime katana smear arc with corkscrew bank roll."""
    g = ShellGeo()
    cols, rows = 44, 4
    arc_rad = math.radians(215.0)

    def pos(u: float, v: float) -> tuple[float, float, float]:
        # u runs trailing whip tail (0) -> bold mid-smear -> razor leading tip (1)
        ang = (u - 0.52) * arc_rad
        # Dynamic variable radius: slight spiral flare toward leading edge
        r_mid = 1.08 + 0.14 * math.sin(u * math.pi) + 0.08 * (u - 0.5)
        # Asymmetric katana smear taper: narrow tail -> thick belly at u~0.68 -> razor tip (never 0)
        belly = math.sin(math.pi * (u ** 0.78)) ** 0.85
        w = max(0.012, 0.44 * belly)
        # Banked corkscrew roll along arc so silhouette reads richly in 3D from every POV
        bank = math.radians(24.0 * math.sin((u - 0.35) * math.pi) + 12.0 * (u - 0.5))
        s = (v - 0.5) * 2.0  # -1..1 across ribbon width
        # Slight concave hollow along blade cross-section
        cup_y = (1.0 - s * s) * 0.045 * belly
        dr = s * (w * 0.5) * math.cos(bank)
        dy = s * (w * 0.5) * math.sin(bank) + cup_y + 0.10 * math.sin(u * math.pi * 1.5)
        rr = max(0.12, r_mid + dr)
        return (math.sin(ang) * rr, dy, -math.cos(ang) * rr)

    g.add_grid(cols, rows, pos)
    return g


def _build_rift_curtain_tear() -> ShellGeo:
    """Asymmetric vertical dimensional slash veil: two crescent-torn curtain halves parting around a slender central rift."""
    g = ShellGeo()
    cols, rows = 8, 28
    # Build two asymmetric crescent-torn halves (left=-1, right=+1) with ZERO oval eyeholes
    for side, y_bias, w_scale, z_flip in ((-1.0, 0.04, 1.0, 1.0), (1.0, -0.04, 0.92, -0.85)):
        def pos(
            u: float,
            v: float,
            _side=side,
            _yb=y_bias,
            _ws=w_scale,
            _zf=z_flip,
        ) -> tuple[float, float, float]:
            # v runs bottom tip (0) -> top tip (1); u runs inner razor rift edge (0) -> outer tattered curtain wing (1)
            t = v * 2.0 - 1.0  # -1..1
            # Smooth crescent vertical envelope tapering sharply at top & bottom (non-zero floor -> 0 deg tris)
            env = max(0.015, math.sin(math.pi * v) ** 0.78)
            # Slender S-curved central rift line (leaves clean luminous dimensional slit between halves)
            slit_curve = 0.045 * math.sin(v * math.pi * 1.65) + 0.025 * (t * t - 0.5)
            inner_x = slit_curve + _side * (0.028 + 0.065 * env)
            # Torn irregular outer curtain wing width (sharp jagged tears along outer edge u=1)
            jag = 1.0 + 0.22 * math.sin(v * 15.0 + _side * 0.7) + 0.12 * math.cos(v * 23.0 - _side * 0.4)
            wing_w = (0.58 * _ws * env) * (0.30 + 0.70 * (u ** 0.85)) * (1.0 - 0.15 + 0.15 * jag * u)
            px = inner_x + _side * wing_w * u
            py = (t * 1.24 + _yb * env) * (0.97 + 0.03 * math.sin(u * math.pi))
            # 3D peeled-back crescent fold: curls forward slightly at the slit lip, sweeps backward into depth
            pz = _zf * (0.14 * math.sin(u * math.pi * 0.82) - 0.28 * (u ** 1.55)) * env + 0.05 * math.sin(v * 9.0 + _side) * u
            return (px, py, pz)

        def uv(u: float, v: float) -> tuple[float, float]:
            return (u, v)

        g.add_grid(cols, rows, pos, uv)
    return g


def _build_ornate_incense_censer() -> ShellGeo:
    """Sculpted 48-segment bronze temple tripod incense brazier: fluted lotus bowl, beaded rim, recessed ember bed,
    3 S-curved tripod legs, and 2 arched temple side handles, grounded at y=0."""
    g = ShellGeo()

    # 1. Main fluted lotus bowl + rolled beaded rim + recessed inner ember bed (48 radial x 18 profile rings)
    # Profile control points (radius, y, flute_weight) from bottom belly -> rim -> inner ember floor
    profile = [
        (0.05, 0.27, 0.00),
        (0.28, 0.28, 0.15),
        (0.48, 0.34, 0.55),
        (0.62, 0.44, 0.95),
        (0.66, 0.55, 1.00),
        (0.60, 0.65, 0.75),
        (0.51, 0.73, 0.25),  # pinched temple neck
        (0.57, 0.79, 0.10),  # flared collar
        (0.64, 0.84, 0.05),  # rolled beaded lip outer
        (0.62, 0.88, 0.00),  # lip crest
        (0.55, 0.87, 0.00),  # lip inner roll
        (0.48, 0.80, 0.00),  # inner wall drop
        (0.44, 0.66, 0.00),  # inner ember recess wall
        (0.36, 0.58, 0.00),  # inner ember bed rim
        (0.18, 0.56, 0.00),  # inner ember bed mid
        (0.04, 0.55, 0.00),  # inner center aperture (non-zero -> 0 deg tris)
    ]
    n_p = len(profile) - 1

    def bowl_pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        s = v * n_p
        idx = min(int(s), n_p - 1)
        f = s - idx
        r0, y0, fw0 = profile[idx]
        r1, y1, fw1 = profile[idx + 1]
        r = r0 + (r1 - r0) * f
        y = y0 + (y1 - y0) * f
        fw = fw0 + (fw1 - fw0) * f
        # 12 sculptural lotus petal flutes around the bronze belly
        flute = 1.0 + 0.048 * fw * math.cos(12.0 * ang)
        return (math.cos(ang) * r * flute, y, math.sin(ang) * r * flute)

    g.add_grid(48, n_p, bowl_pos)

    # 2. Three S-curved bronze tripod legs planted cleanly at y=0
    for k in range(3):
        leg_ang = k * (TAU / 3.0) + math.pi / 6.0
        ca, sa = math.cos(leg_ang), math.sin(leg_ang)
        tx, tz = -sa, ca

        def leg_pos(u: float, v: float, _ca=ca, _sa=sa, _tx=tx, _tz=tz) -> tuple[float, float, float]:
            # v=0 foot on ground (y=0) -> v=1 hip joining bowl belly (y=0.40)
            y = 0.0 + 0.40 * v
            # S-curve radial sweep: flared foot (0.52) -> graceful inward ankle (0.43) -> hip (0.46)
            rc = 0.52 - 0.09 * math.sin(v * math.pi * 0.9) - 0.05 * v
            rad = 0.058 + 0.022 * (1.0 - v) ** 1.6 + 0.028 * (v ** 1.8)
            th = u * TAU
            dr = math.cos(th) * rad
            dt = math.sin(th) * rad
            return (_ca * (rc + dr) + _tx * dt, y, _sa * (rc + dr) + _tz * dt)

        g.add_grid(8, 8, leg_pos)

    # 3. Two arched bronze temple ear handles at +/-X
    for side in (-1.0, 1.0):
        def handle_pos(u: float, v: float, _s=side) -> tuple[float, float, float]:
            # v runs lower shoulder attach (0) -> upper rim arch (1)
            arch_ang = v * math.pi
            cx = _s * (0.58 + 0.17 * math.sin(arch_ang))
            cy = 0.62 + 0.28 * v + 0.10 * math.sin(arch_ang)
            rad = 0.036 * (0.85 + 0.30 * math.sin(arch_ang))
            th = u * TAU
            # Tube around arch tangent (approximated cleanly in XY + Z)
            nx = _s * math.sin(arch_ang)
            ny = math.cos(arch_ang)
            return (cx + nx * math.cos(th) * rad, cy + ny * math.cos(th) * rad, math.sin(th) * rad)

        g.add_grid(8, 10, handle_pos)

    return g


def _build_spiral_torsion_ribbons() -> ShellGeo:
    """Smooth 64-segment intertwined 3-strand golden-ratio helical ribbon mesh clearing a 5.2-stud actor."""
    g = ShellGeo()
    phi = 1.618033988749895
    strands = (
        (0.0, 1.00, 2.25, 0.145, 0.00),
        (TAU / 3.0, 0.85, 2.55, 0.125, 0.06),
        (2.0 * TAU / 3.0, 0.72, 2.85, 0.105, 0.12),
    )
    for phase, r_scale, turns, max_w, y_off in strands:
        def pos(
            u: float,
            v: float,
            _ph=phase,
            _rs=r_scale,
            _turns=turns,
            _mw=max_w,
            _yo=y_off,
        ) -> tuple[float, float, float]:
            # u runs base (0) -> apex (1) along 64 segments; v runs ribbon width (0..1)
            ang = u * _turns * TAU + _ph
            # Wide Fibonacci envelope clearing a 5.2-stud actor cleanly (non-overlapping radii -> zero z-fighting!)
            r_base = (0.72 + 0.42 * (u ** 1.15) + 0.10 * math.sin(u * math.pi * 2.0)) * _rs
            taper = max(0.016, math.sin(math.pi * (u ** 0.82)) ** 0.70)
            s = (v - 0.5) * 2.0  # -1..1
            # Clean beveled V-ridge cross-section so helical strands catch crisp specular highlights
            bevel_r = (1.0 - abs(s)) * 0.048 * taper
            half_y = s * (_mw * 0.5) * taper
            py = max(0.0, _yo + 0.08 + u * 2.12 + half_y)
            rr = r_base + bevel_r
            return (math.cos(ang) * rr, py, math.sin(ang) * rr)

        g.add_grid(64, 4, pos)
    return g


def _build_water_bore_crest() -> ShellGeo:
    """Sculpted 48-segment curling breaking wave crest shell: concave barrel face + rolled foam lip."""
    g = ShellGeo()
    cols, rows = 48, 14
    arc_rad = math.radians(215.0)

    def pos(u: float, v: float) -> tuple[float, float, float]:
        # u sweeps along the 215-deg surging crescent front; v runs grounded foot (0) -> concave barrel -> curled lip (1)
        ang = (u - 0.5) * arc_rad
        flank = max(0.018, math.sin(math.pi * u) ** 0.55)
        crest_undul = 1.0 + 0.075 * math.sin(u * 7.0 * math.pi) * (v ** 1.2)
        # Concave sweeping wave curl profile: rises steeply from grounded apron, curls forward into overhanging lip
        curl_th = v * math.pi * 1.12
        # Vertical height rises from y=0 to crest peak at v~0.72 then hooks slightly downward into curling lip
        y = max(0.0, (math.sin(min(curl_th, math.pi * 0.96)) * 1.05 + 0.16 * (v ** 0.8)) * flank * crest_undul)
        # Radial barrel: outer grounded base (1.28) scoops inward into concave barrel and hooks forward at lip
        r_barrel = 1.28 - 0.42 * (1.0 - math.cos(curl_th * 0.88)) * flank + 0.12 * (v ** 2.2) * math.sin(curl_th) * flank
        return (math.sin(ang) * r_barrel, y, -math.cos(ang) * r_barrel)

    g.add_grid(cols, rows, pos)
    return g


def _build_water_crescent_wave() -> ShellGeo:
    """Bold, forward-rushing 160-deg ocean wave crescent: concave barrel face + curled overhanging lip + tapered horns."""
    g = ShellGeo()
    cols, rows = 52, 16
    arc_rad = math.radians(160.0)

    def pos(u: float, v: float) -> tuple[float, float, float]:
        # u sweeps along the 160-deg forward-rushing crescent; v runs grounded apron (0) -> barrel -> curled lip (1)
        ang = (u - 0.5) * arc_rad
        flank = max(0.025, math.sin(math.pi * u) ** 0.58)
        # Forward-sweeping crescent curvature: tips sweep forward (-Z) like crashing wave horns
        horn_fwd = 0.36 * (1.0 - flank)
        # Organic secondary crest undulation along the breaking lip
        undul = 1.0 + 0.055 * math.sin(u * 5.0 * math.pi + 0.4) * (v ** 1.1)
        # Concave curling barrel profile (v=0 grounded base -> v=0.68 steep wall -> v=1.0 overhanging curl lip)
        curl_th = v * math.pi * 1.18
        y = max(0.0, (math.sin(min(curl_th, math.pi * 0.94)) * 1.12 + 0.14 * (v ** 0.85)) * flank * undul)
        # Radial barrel scoops back slightly then throws the crest lip boldly forward (-Z)
        r_base = 1.18
        scoop = -0.34 * math.sin(v * math.pi * 0.78) * flank
        lip_throw = 0.42 * (v ** 1.85) * flank
        r_cur = r_base + scoop + lip_throw
        x = math.sin(ang) * r_cur * 1.15
        z = -math.cos(ang) * r_cur - horn_fwd + 0.35
        return (x, y, z)

    g.add_grid(cols, rows, pos)
    return g


def _build_water_splash_crown() -> ShellGeo:
    """Organic asymmetrical 48-segment upward-fanning liquid splash crown with sculpted tapered liquid fingers."""
    g = ShellGeo()
    cols, rows = 48, 16

    def pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        # Asymmetrical 9-finger crown height modulation using strictly integer harmonics (seamless wrap!)
        fingers = (
            0.52
            + 0.22 * math.sin(5.0 * ang + 0.4)
            + 0.18 * math.cos(7.0 * ang - 0.7)
            + 0.16 * math.sin(9.0 * ang + 1.2)
            + 0.10 * math.cos(3.0 * ang + 0.2)
        )
        fingers = max(0.32, fingers)
        # Height rises from grounded pool base (y=0) up to dramatic sculpted liquid fingers at v=1
        y_base = v * 0.62
        y_finger = (v ** 1.65) * 0.95 * fingers
        y = y_base + y_finger
        # Graceful concave splash-crown flare: narrows slightly at neck then fans outward into curled droplets/tips
        r_neck = 0.68 + 0.56 * (v ** 0.82) - 0.10 * math.sin(v * math.pi)
        # Fingers pinch slightly narrower radially at tips and flick outward at the rim
        r_mod = 1.0 + 0.14 * (v ** 1.3) * math.sin(9.0 * ang + 1.2) + 0.08 * (v ** 1.5) * math.cos(5.0 * ang + 0.4)
        rr = r_neck * r_mod
        # Slight splash-crown outward overhang lip on tallest fingers
        flick = 0.08 * (v ** 3.0) * fingers
        return (math.cos(ang) * (rr + flick), y, math.sin(ang) * (rr + flick))

    g.add_grid(cols, rows, pos)
    return g


def _build_vortex_lance_helix() -> ShellGeo:
    """Tapered conical 3-strand beveled helical vortex lance pointing +Y (orient forward via rotate) with clean UV."""
    g = ShellGeo()
    strands = (
        (0.0, 1.00, 2.75, 0.24),
        (TAU / 3.0, 0.92, 2.75, 0.21),
        (2.0 * TAU / 3.0, 0.84, 2.75, 0.19),
    )
    for phase, r_scale, turns, base_w in strands:
        def pos(
            u: float,
            v: float,
            _ph=phase,
            _rs=r_scale,
            _turns=turns,
            _bw=base_w,
        ) -> tuple[float, float, float]:
            # u runs base (0) -> razor-sharp spearhead tip (1); v runs beveled ribbon width (0..1)
            ang = u * _turns * TAU + _ph
            # Smooth conical envelope from wide swirling mouth (r=0.78) down to tight spearhead tip (r=0.025)
            cone = (1.0 - u) ** 0.86
            r_center = (0.025 + 0.76 * cone) * _rs
            # Ribbon width tapers gracefully at both base intake and spearhead apex (non-zero -> 0 degenerate tris)
            w_env = max(0.018, (math.sin(math.pi * (0.05 + 0.90 * u)) ** 0.65) * (0.28 + 0.72 * cone))
            s = (v - 0.5) * 2.0  # -1..1
            # Crisp beveled V-ridge cross-section catches specular highlights along the spiraling lance
            bevel_r = (1.0 - abs(s)) * 0.075 * w_env
            half_y = s * (_bw * 0.5) * w_env
            py = max(0.0, u * 2.55 + half_y)
            rr = r_center + bevel_r
            return (math.cos(ang) * rr, py, math.sin(ang) * rr)

        g.add_grid(64, 4, pos)
    return g


def _build_crescent_slash_blade() -> ShellGeo:
    """Sleek 150-deg beveled 3D action slash crescent: razor leading edge tapering to pointed tips + smooth inner tail."""
    g = ShellGeo()
    cols, rows = 48, 10
    arc_rad = math.radians(150.0)

    def pos(u: float, v: float) -> tuple[float, float, float]:
        # u runs tail (0) -> sweeping cutting tip (1); v runs trailing inner edge (0) -> razor leading blade edge (1)
        ang = (u - 0.5) * arc_rad
        # Asymmetric action-slash blade width: slender tail -> bold sweeping belly (u~0.62) -> razor pointed tip
        skew = math.sin(math.pi * (u ** 0.78))
        blade_w = max(0.022, 0.58 * (skew ** 0.72))
        # Outer cutting radius sweeps slightly outward toward the striking tip for kinetic anime velocity
        r_lead = 1.05 + 0.14 * math.sin(math.pi * u) + 0.06 * u
        r_tail = max(0.18, r_lead - blade_w)
        r = r_tail + (r_lead - r_tail) * v
        # Sculpted aerodynamic blade bevel: paper-thin at trailing edge (v=0) and leading edge (v=1), crisp ridge at v=0.72
        ridge = math.sin(math.pi * (v ** 1.35))
        bevel_y = 0.065 * ridge * (skew ** 0.85)
        # Subtle 3D dynamic camber tilt along the swing arc so it catches light from all angles
        camber_y = 0.08 * math.sin((u - 0.5) * math.pi) * (v - 0.35)
        x = math.sin(ang) * r
        z = -math.cos(ang) * r
        return (x, bevel_y + camber_y, z)

    g.add_grid(cols, rows, pos)
    return g


def _hex_radius(ang: float) -> float:
    """Exact regular hexagon radius at polar angle `ang` (point-top oriented, flat sides vertical)."""
    sector = math.pi / 3.0
    # Shift by pi/2 so hex vertices sit cleanly at top (+Y) and bottom (-Y)
    a = ((ang - math.pi * 0.5) % sector) - sector * 0.5
    # Slight smooth corner rounding keeps bevel normals ultra-clean without losing sharp hex silhouette
    return math.cos(math.pi / 6.0) / max(math.cos(a * 0.96), 0.2)


def _build_hex_aegis_buckler() -> ShellGeo:
    """Curved convex/concave hexagonal energy shield buckler (~2.4W x 2.6H) with beveled glowing rim ring & planar UV."""
    g = ShellGeo()
    cols, rows = 36, 10
    scale_x, scale_y = 1.18, 1.28

    # 1. Main curved hexagonal shield face with planar [0,1] UV for hex grids & concentric ripple impacts
    def face_pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        rn = 0.035 + 0.965 * v  # non-zero center aperture -> 0 degenerate tris
        hr = _hex_radius(ang) * rn
        x = math.cos(ang) * hr * scale_x
        y = math.sin(ang) * hr * scale_y
        # Smooth convex buckler dome bulging forward (-Z)
        z = -0.34 * (1.0 - rn * rn)
        return (x, y, z)

    def face_uv(u: float, v: float) -> tuple[float, float]:
        ang = u * TAU
        rn = 0.035 + 0.965 * v
        hr = _hex_radius(ang) * rn
        ux = 0.5 + math.cos(ang) * hr * 0.46
        vy = 0.5 + math.sin(ang) * hr * 0.46
        return (max(0.0, min(1.0, ux)), max(0.0, min(1.0, vy)))

    g.add_grid(cols, rows, face_pos, face_uv)

    # 2. Sculpted beveled outer hex rim frame (catches bright golden-cyan edge rim highlights!)
    rim_prof = (
        (0.93, -0.02),
        (0.97, -0.10),
        (1.03, -0.09),
        (1.06, 0.02),
        (0.98, 0.05),
    )
    n_rp = len(rim_prof) - 1

    def rim_pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        s = v * n_rp
        idx = min(int(s), n_rp - 1)
        f = s - idx
        rn = rim_prof[idx][0] + (rim_prof[idx + 1][0] - rim_prof[idx][0]) * f
        dz = rim_prof[idx][1] + (rim_prof[idx + 1][1] - rim_prof[idx][1]) * f
        hr = _hex_radius(ang) * rn
        x = math.cos(ang) * hr * scale_x
        y = math.sin(ang) * hr * scale_y
        z = -0.34 * max(0.0, 1.0 - min(rn, 1.0) ** 2) + dz
        return (x, y, z)

    g.add_grid(cols, n_rp, rim_pos)
    return g


def _build_lotus_petal_bloom() -> ShellGeo:
    """Unfurling botanical lotus crown: 2 staggered rings of 8 gracefully curved sculptural lotus petals, v=0..1 base-to-tip."""
    g = ShellGeo()
    rings = (
        # (count, phase, base_r, height, lean_out, max_w, curl_tip)
        (8, 0.0, 0.34, 1.48, 0.68, 0.44, 0.14),          # Inner upright cupping petals
        (8, math.pi / 8.0, 0.42, 1.18, 1.16, 0.50, 0.22),  # Outer lush unfurled petals
    )
    for count, phase, base_r, height, lean_out, max_w, curl_tip in rings:
        for k in range(count):
            ang = k * (TAU / count) + phase
            ca, sa = math.cos(ang), math.sin(ang)
            tx, tz = -sa, ca

            def petal_pos(
                u: float,
                v: float,
                _ca=ca,
                _sa=sa,
                _tx=tx,
                _tz=tz,
                _br=base_r,
                _h=height,
                _lo=lean_out,
                _mw=max_w,
                _ct=curl_tip,
            ) -> tuple[float, float, float]:
                # v runs base (0) -> pointed petal tip (1); u runs across petal width (-1..1)
                s = (u - 0.5) * 2.0
                # Iconic lotus petal teardrop outline: narrow stem base -> lush mid-belly (v~0.48) -> graceful pointed tip
                w_prof = max(0.018, (math.sin(math.pi * (v ** 0.78)) ** 0.82) * (1.0 - 0.15 * v))
                half_w = s * (_mw * 0.5) * w_prof
                # Concave spoon cupping across petal width (curves inward along center spine!)
                cup_r = (1.0 - s * s) * 0.14 * math.sin(v * math.pi)
                # Graceful outward botanical arch + slight outward tip curl
                r_out = _br + _lo * (v ** 1.25) + _ct * (v ** 3.2) - cup_r
                y = _h * (v ** 0.88) - 0.16 * _ct * (v ** 3.5)
                px = _ca * r_out + _tx * half_w
                pz = _sa * r_out + _tz * half_w
                return (px, max(0.0, y), pz)

            g.add_grid(6, 12, petal_pos)
    return g


def _build_glacial_crystal_cluster() -> ShellGeo:
    """Asymmetric cluster of 7 razor-faceted hexagonal glacial ice spires erupting upward at varied lean angles & heights."""
    g = ShellGeo()
    # (offset_x, offset_z, height, radius, lean_ang_rad, lean_tilt_rad, twist_rad)
    spires = (
        (0.00, 0.00, 2.68, 0.42, 0.45, 0.12, 0.10),   # Hero central spire
        (0.36, -0.18, 2.05, 0.33, 0.35, 0.30, 0.42),  # Mid-front-right
        (-0.38, -0.14, 1.92, 0.31, 2.75, 0.34, 0.85),  # Mid-front-left
        (0.06, 0.40, 1.78, 0.30, 1.52, 0.36, 0.25),   # Mid-back
        (0.54, 0.26, 1.34, 0.24, 0.85, 0.56, 0.60),   # Outer shard 1
        (-0.52, 0.28, 1.22, 0.23, 2.38, 0.60, 1.05),  # Outer shard 2
        (-0.08, -0.46, 1.06, 0.22, -1.65, 0.64, 0.30),  # Outer shard 3
    )
    # Hexagonal prism shaft + beveled crystal crown shoulder -> sharp pyramidal tip
    profile = (
        (0.00, 1.00),
        (0.35, 1.06),
        (0.72, 0.96),
        (0.86, 0.62),
        (0.95, 0.24),
        (1.00, 0.045),  # non-zero apex -> 0 degenerate tris
    )
    n_p = len(profile) - 1

    for ox, oz, height, rad, lean_ang, tilt, twist in spires:
        la_x, la_z = math.cos(lean_ang), math.sin(lean_ang)
        ct, st = math.cos(tilt), math.sin(tilt)
        # Orthonormal frame tilted along (la_x, la_z) by `tilt`
        up_x, up_y, up_z = la_x * st, ct, la_z * st
        # Right & forward axes perpendicular to tilted crystal spine
        r1_x, r1_y, r1_z = la_x * ct, -st, la_z * ct
        r2_x, r2_y, r2_z = -la_z, 0.0, la_x

        def spire_pos(
            u: float,
            v: float,
            _ox=ox,
            _oz=oz,
            _h=height,
            _rad=rad,
            _tw=twist,
            _ux=up_x,
            _uy=up_y,
            _uz=up_z,
            _r1x=r1_x,
            _r1y=r1_y,
            _r1z=r1_z,
            _r2x=r2_x,
            _r2y=r2_y,
            _r2z=r2_z,
        ) -> tuple[float, float, float]:
            ang = u * TAU + _tw
            s = v * n_p
            idx = min(int(s), n_p - 1)
            f = s - idx
            h_f = profile[idx][0] + (profile[idx + 1][0] - profile[idx][0]) * f
            r_f = profile[idx][1] + (profile[idx + 1][1] - profile[idx][1]) * f
            # Slight asymmetric crystal facet elongation for natural mineral realism
            rr = _rad * r_f * (1.0 + 0.08 * math.cos(2.0 * ang))
            ca, sa = math.cos(ang), math.sin(ang)
            dist_h = h_f * _h
            px = _ox + _ux * dist_h + (_r1x * ca + _r2x * sa) * rr
            py = max(0.0, _uy * dist_h + (_r1y * ca + _r2y * sa) * rr)
            pz = _oz + _uz * dist_h + (_r1z * ca + _r2z * sa) * rr
            return (px, py, pz)

        # 6 columns = crisp faceted hexagonal crystal prism!
        g.add_grid(6, n_p, spire_pos)
    return g


def _build_origami_crane_folded() -> ShellGeo:
    """Crisp architectural folded paper crane / origami glider sculpture (sharp creased planar facets, facing -Z)."""
    g = ShellGeo()

    def uv_of(p: tuple[float, float, float]) -> tuple[float, float]:
        return (_clamp01(0.5 + p[0] * 0.42), _clamp01(0.5 - p[2] * 0.45))

    def facet(a: tuple[float, float, float], b: tuple[float, float, float], c: tuple[float, float, float]) -> None:
        g.add_tri(a, b, c, uv_of(a), uv_of(b), uv_of(c))

    # Central folded diamond body (upper tent ridge + lower diamond keel)
    top_peak = (0.0, 0.34, 0.02)
    bot_keel = (0.0, -0.22, 0.02)
    chest = (0.0, 0.02, -0.44)
    rump = (0.0, 0.04, 0.48)

    for s in (-1.0, 1.0):
        hip = (s * 0.24, 0.06, 0.02)
        shoulder = (s * 0.20, 0.12, -0.22)
        wing_mid_f = (s * 0.72, 0.24, -0.14)
        wing_mid_b = (s * 0.64, 0.18, 0.24)
        wing_tip = (s * 1.18, 0.44, 0.08)

        # Body upper & lower creased facets
        facet(top_peak, chest, shoulder)
        facet(top_peak, shoulder, hip)
        facet(top_peak, hip, rump)
        facet(bot_keel, shoulder, chest)
        facet(bot_keel, hip, shoulder)
        facet(bot_keel, rump, hip)

        # Swept architectural folded origami wing (inner panel + outer dihedral crease panel)
        facet(shoulder, wing_mid_f, hip)
        facet(hip, wing_mid_f, wing_mid_b)
        facet(wing_mid_f, wing_tip, wing_mid_b)
        # Subtle under-wing structural paper gusset
        facet(bot_keel, hip, wing_mid_b)

        # Folded slender rising neck (two angled crease strips meeting at neck ridge)
        neck_base_side = (s * 0.075, 0.08, -0.34)
        neck_mid_front = (0.0, 0.56, -0.68)
        neck_mid_back = (0.0, 0.48, -0.52)
        neck_top = (0.0, 0.74, -0.78)
        beak_tip = (0.0, 0.64, -1.04)
        beak_side = (s * 0.045, 0.68, -0.76)

        facet(chest, neck_base_side, neck_mid_front)
        facet(neck_base_side, neck_mid_back, neck_mid_front)
        facet(neck_mid_front, neck_mid_back, neck_top)
        facet(neck_mid_front, beak_side, neck_top)
        facet(neck_top, beak_side, beak_tip)
        facet(neck_mid_front, beak_tip, beak_side)

        # Sharp swept folded origami tail rising aft (+Z, +Y)
        tail_side = (s * 0.075, 0.10, 0.36)
        tail_mid_back = (0.0, 0.46, 0.76)
        tail_mid_in = (0.0, 0.42, 0.58)
        tail_tip = (0.0, 0.80, 0.96)

        facet(rump, tail_mid_back, tail_side)
        facet(tail_side, tail_mid_back, tail_mid_in)
        facet(tail_mid_in, tail_mid_back, tail_tip)
        facet(tail_side, tail_mid_in, tail_tip)

    return g


def _build_time_mirror_shards() -> ShellGeo:
    """Asymmetric floating cloud of 14 razor-edged jagged crystalline mirror-glass air shards (y: 0.8..5.6)."""
    g = ShellGeo()
    # 14 explicitly asymmetric 3D floating glass shards (x, y, z, scale_len, scale_w, yaw, pitch, roll, seed)
    specs = (
        (-1.45, 1.05, -0.82, 0.54, 0.28, 0.35, 0.42, -0.25, 11),
        (1.62, 1.38, -0.45, 0.62, 0.31, -0.55, -0.30, 0.48, 17),
        (-0.88, 1.92, 1.25, 0.48, 0.25, 1.15, 0.52, -0.35, 23),
        (1.22, 2.35, 0.98, 0.72, 0.34, -1.25, 0.22, 0.62, 29),
        (-1.95, 2.68, -0.18, 0.66, 0.30, 0.78, -0.48, 0.28, 37),
        (0.55, 2.95, -1.58, 0.58, 0.29, -0.18, 0.65, -0.52, 41),
        (-1.12, 3.38, -1.32, 0.76, 0.36, 0.92, 0.28, 0.44, 47),
        (1.88, 3.62, -0.92, 0.52, 0.26, -0.85, -0.55, -0.38, 53),
        (-0.42, 3.95, 1.65, 0.64, 0.32, 1.55, 0.38, 0.22, 59),
        (1.18, 4.28, 0.42, 0.56, 0.27, -1.45, -0.24, -0.60, 67),
        (-1.58, 4.65, 0.65, 0.68, 0.33, 0.48, 0.58, -0.30, 71),
        (0.78, 4.92, -0.98, 0.50, 0.24, -0.62, 0.44, 0.50, 79),
        (-0.72, 5.28, -0.48, 0.60, 0.29, 1.28, -0.36, 0.18, 83),
        (0.28, 5.52, 0.85, 0.46, 0.23, -0.95, 0.50, -0.42, 97),
    )

    for cx, cy, cz, sl, sw, yaw, pitch, roll, sd in specs:
        # Build rotation matrix Rz(roll) @ Rx(pitch) @ Ry(yaw)
        cyw, syw = math.cos(yaw), math.sin(yaw)
        cp, sp = math.cos(pitch), math.sin(pitch)
        cr, sr = math.cos(roll), math.sin(roll)

        def xform(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
            # Ry
            x1 = lx * cyw + lz * syw
            y1 = ly
            z1 = -lx * syw + lz * cyw
            # Rx
            x2 = x1
            y2 = y1 * cp - z1 * sp
            z2 = y1 * sp + z1 * cp
            # Rz
            x3 = x2 * cr - y2 * sr
            y3 = x2 * sr + y2 * cr
            z3 = z2
            return (cx + x3, cy + y3, cz + z3)

        # 5-vertex jagged crystalline shard perimeter in local XY plane + thin beveled front/back centers!
        perim_2d = []
        base_angles = (0.0, 1.05, 2.35, 3.55, 4.95)
        for idx, ba in enumerate(base_angles):
            ang = ba + (_hash(idx, sd) - 0.5) * 0.35
            rad = 0.68 + _hash(idx + 10, sd) * 0.48
            lx = math.cos(ang) * sl * rad
            ly = math.sin(ang) * sw * rad
            perim_2d.append((lx, ly))

        thick = 0.036 * (0.8 + 0.4 * _hash(20, sd))
        c_front = xform(0.0, 0.0, thick)
        c_back = xform(0.0, 0.0, -thick)
        ring_3d = [xform(lx, ly, 0.0) for lx, ly in perim_2d]
        ring_uv = [(_clamp01(0.5 + lx / max(sl * 2.2, 0.1)), _clamp01(0.5 + ly / max(sw * 2.2, 0.1))) for lx, ly in perim_2d]
        n_v = len(ring_3d)
        for i in range(n_v):
            j = (i + 1) % n_v
            # Chiseled mirror-glass bevel faces (front pyramid + back pyramid -> catches glints from all angles!)
            g.add_tri(c_front, ring_3d[i], ring_3d[j], (0.5, 0.5), ring_uv[i], ring_uv[j])
            g.add_tri(c_back, ring_3d[j], ring_3d[i], (0.5, 0.5), ring_uv[j], ring_uv[i])

    return g


def _build_cymatic_wave_lens() -> ShellGeo:
    """Sculpted concentric 3D sinusoidal acoustic standing-wave ripple lens for pure transparent Glass refraction."""
    g = ShellGeo()
    cols, rows = 48, 24

    def pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        r_min, r_max = 0.045, 1.48
        rr = r_min + (r_max - r_min) * v
        # Crisp damped Bessel-like acoustic standing-wave pressure ripples in 3D!
        env = math.exp(-((v / 0.82) ** 2)) * (1.0 - v * v)
        wave1 = 0.24 * math.cos(v * 3.5 * math.pi) * env
        wave2 = 0.065 * math.cos(v * 7.5 * math.pi + 0.3) * (1.0 - v) ** 1.3
        # Subtle 4-fold Chladni harmonic ripple accent
        chladni = 0.028 * math.cos(4.0 * ang) * math.sin(v * 3.0 * math.pi) * env
        y = wave1 + wave2 + chladni
        return (math.cos(ang) * rr, y, math.sin(ang) * rr)

    g.add_grid(cols, rows, pos)
    return g


def _build_void_singularity_horizon() -> ShellGeo:
    """Sculpted gravitational event-horizon accretion ring + warped Einstein lensing halo around a central void orb."""
    g = ShellGeo()

    # 1. Razor-clean warped equatorial accretion ring (r = 0.62 .. 1.68)
    def disk_pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        rr = 0.62 + 1.06 * v
        # Subtle relativistic gravitational twist + wafer-thin inner photon-ring bevel
        warp_y = 0.065 * math.sin(2.0 * ang + v * 1.4) * (1.0 - 0.55 * v)
        bevel = 0.032 * math.sin(v * math.pi)
        return (math.cos(ang) * rr, warp_y + bevel, math.sin(ang) * rr)

    g.add_grid(56, 10, disk_pos)

    # 2. Upper & Lower gravitationally bent lensing halo arches curving over the back of the void singularity!
    for sign in (-1.0, 1.0):
        def halo_pos(u: float, v: float, _s=sign) -> tuple[float, float, float]:
            # u sweeps across 210-deg front-facing arch; v runs inner photon rim (0) -> warped outer flare (1)
            ang = (u - 0.5) * math.radians(210.0)
            flank = max(0.04, math.sin(u * math.pi) ** 0.55)
            # Arch rises vertically around the pitch-black central orb (r ~ 0.66..1.14) and bends smoothly into the disk!
            r_arch = 0.66 + 0.44 * v * flank
            x = math.sin(ang) * r_arch * 1.08
            y = _s * math.cos(ang) * r_arch * 0.96
            # Curves slightly back (+Z) over the top/bottom pole for dramatic 3D gravitational lensing depth
            z = 0.24 * math.cos(ang) * (0.4 + 0.6 * v)
            return (x, y, z)

        g.add_grid(40, 8, halo_pos)

    return g


def _build_marionette_crossbar_3d() -> ShellGeo:
    """Beveled gothic wooden puppeteer crossbar with tapered arms, central collar, and 4 eyelet rings."""
    g = ShellGeo()

    def add_beveled_bar(axis: str, half_len: float, hw: float, hh: float) -> None:
        # 12 axial stations with flared collar center, sleek tapered arms, and sculpted gothic spear finials
        stations = (
            (-1.00, 0.20, 0.20),
            (-0.92, 1.12, 1.12),
            (-0.82, 0.72, 0.76),
            (-0.74, 0.92, 0.94),
            (-0.22, 0.96, 0.98),
            (-0.10, 1.24, 1.26),
            (0.10, 1.24, 1.26),
            (0.22, 0.96, 0.98),
            (0.74, 0.92, 0.94),
            (0.82, 0.72, 0.76),
            (0.92, 1.12, 1.12),
            (1.00, 0.20, 0.20),
        )
        # Octagonal chamfered cross-section angles
        n_ring = 8
        rings = []
        for frac, sx, sy in stations:
            s_pos = frac * half_len
            ring = []
            for i in range(n_ring):
                ang = (i + 0.5) * (TAU / n_ring)
                ca, sa = math.cos(ang), math.sin(ang)
                a1 = ca * hw * sx
                a2 = sa * hh * sy
                if axis == "x":
                    ring.append((s_pos, a2, a1))
                else:
                    ring.append((a1, a2, s_pos))
            rings.append((frac, ring))

        # Side quads
        for r_i in range(len(rings) - 1):
            f0, ring0 = rings[r_i]
            f1, ring1 = rings[r_i + 1]
            v0 = 0.5 + 0.5 * f0
            v1 = 0.5 + 0.5 * f1
            for i in range(n_ring):
                j = (i + 1) % n_ring
                u0 = i / n_ring
                u1 = (i + 1) / n_ring
                g.add_tri(ring0[i], ring1[i], ring1[j], (u0, v0), (u0, v1), (u1, v1))
                g.add_tri(ring0[i], ring1[j], ring0[j], (u0, v0), (u1, v1), (u1, v0))

        # End caps (non-degenerate fan around sharp finial apex)
        for sign_end, ring_end in ((-1.0, rings[0][1]), (1.0, rings[-1][1])):
            tip = (sign_end * (half_len + 0.12), 0.0, 0.0) if axis == "x" else (0.0, 0.0, sign_end * (half_len + 0.12))
            for i in range(n_ring):
                j = (i + 1) % n_ring
                if sign_end > 0:
                    g.add_tri(ring_end[i], tip, ring_end[j], (0.5, 0.95), (0.5, 1.0), (0.6, 0.95))
                else:
                    g.add_tri(ring_end[j], tip, ring_end[i], (0.5, 0.05), (0.5, 0.0), (0.4, 0.05))

    # Main crossbar (X) + perpendicular secondary bar (Z)
    add_beveled_bar("x", 1.32, 0.105, 0.082)
    add_beveled_bar("z", 1.04, 0.095, 0.074)

    # Ornate central beveled octagonal collar block + top suspension ring
    c_cols, c_rows = 8, 4
    c_prof = ((-0.13, 0.15), (-0.09, 0.21), (0.09, 0.21), (0.13, 0.15))

    def collar_pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU + math.pi / 8.0
        idx_f = v * (len(c_prof) - 1)
        i0 = min(len(c_prof) - 2, int(idx_f))
        t = idx_f - i0
        yy = c_prof[i0][0] * (1.0 - t) + c_prof[i0 + 1][0] * t
        rr = c_prof[i0][1] * (1.0 - t) + c_prof[i0 + 1][1] * t
        return (math.cos(ang) * rr, yy, math.sin(ang) * rr)

    g.add_grid(c_cols, c_rows, collar_pos)

    def add_eyelet_torus(cx: float, cy: float, cz: float, major_r: float, minor_r: float, in_xy: bool = True) -> None:
        def t_pos(u: float, v: float) -> tuple[float, float, float]:
            a = u * TAU
            b = v * TAU
            r_tot = major_r + minor_r * math.cos(b)
            if in_xy:
                return (cx + math.cos(a) * r_tot, cy + math.sin(a) * r_tot, cz + minor_r * math.sin(b))
            return (cx + minor_r * math.sin(b), cy + math.sin(a) * r_tot, cz + math.cos(a) * r_tot)

        g.add_grid(16, 8, t_pos)

    # Top suspension ring + 4 downward eyelet tie-off rings beneath the 4 crossbar tips
    add_eyelet_torus(0.0, 0.22, 0.0, 0.11, 0.024, in_xy=True)
    add_eyelet_torus(-1.12, -0.145, 0.0, 0.085, 0.020, in_xy=True)
    add_eyelet_torus(1.12, -0.145, 0.0, 0.085, 0.020, in_xy=True)
    add_eyelet_torus(0.0, -0.140, -0.86, 0.085, 0.020, in_xy=False)
    add_eyelet_torus(0.0, -0.140, 0.86, 0.085, 0.020, in_xy=False)

    return g


def _build_glitch_rift_shard() -> ShellGeo:
    """Jagged stepped 3D spatial fracture prism cluster with displaced planar shatter steps."""
    g = ShellGeo()
    # 11 displaced stepped architectural glitch-shatter slabs forming a sharp diagonal spatial rift
    # (cx, cy, cz, half_w, half_h, half_d, shear_x, yaw, pitch, seed)
    slabs = (
        (0.00, 0.00, 0.00, 0.62, 0.24, 0.08, 0.16, 0.12, 0.05, 101),
        (-0.34, 0.34, 0.14, 0.56, 0.16, 0.06, -0.22, -0.18, 0.08, 107),
        (0.42, -0.32, -0.12, 0.58, 0.18, 0.07, 0.26, 0.22, -0.06, 113),
        (0.28, 0.64, -0.18, 0.48, 0.13, 0.055, 0.18, -0.10, 0.14, 127),
        (-0.46, -0.58, 0.20, 0.52, 0.15, 0.06, -0.20, 0.26, -0.12, 131),
        (-0.68, 0.88, 0.08, 0.36, 0.10, 0.045, -0.14, -0.32, 0.18, 137),
        (0.66, -0.86, -0.08, 0.38, 0.11, 0.05, 0.22, 0.34, -0.16, 139),
        (0.58, 0.22, 0.26, 0.34, 0.08, 0.04, 0.28, -0.24, 0.06, 149),
        (-0.64, -0.18, -0.24, 0.38, 0.09, 0.045, -0.26, 0.18, -0.10, 151),
        (0.14, 1.18, -0.06, 0.28, 0.09, 0.04, 0.15, 0.08, 0.22, 157),
        (-0.18, -1.16, 0.10, 0.30, 0.085, 0.04, -0.18, -0.14, -0.20, 163),
    )

    for idx, (cx, cy, cz, hw, hh, hd, shx, yaw, pitch, sd) in enumerate(slabs):
        cyw, syw = math.cos(yaw), math.sin(yaw)
        cp, sp = math.cos(pitch), math.sin(pitch)

        def xf(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
            # Apply stepped shear along X for razor glitch-tear look
            sx = lx + (ly / max(hh, 0.01)) * shx * 0.45
            x1 = sx * cyw + lz * syw
            y1 = ly
            z1 = -sx * syw + lz * cyw
            x2 = x1
            y2 = y1 * cp - z1 * sp
            z2 = y1 * sp + z1 * cp
            return (cx + x2, cy + y2, cz + z2)

        # Stepped 6-vertex jagged trapezoid profile in XY (stepped notch on one end for unmistakable glitch shift)
        notch = 0.22 + 0.18 * _hash(idx, sd)
        prof = (
            (-hw, -hh),
            (hw * (0.72 + 0.25 * _hash(idx + 3, sd)), -hh),
            (hw, -hh * 0.15),
            (hw * (1.0 - notch), hh),
            (-hw * (0.78 + 0.20 * _hash(idx + 7, sd)), hh),
            (-hw * 0.92, hh * 0.20),
        )
        front = [xf(px, py, hd) for px, py in prof]
        back = [xf(px, py, -hd) for px, py in prof]
        cf = xf(0.0, 0.0, hd * 1.18)
        cb = xf(0.0, 0.0, -hd * 1.18)
        p_uv = [(_clamp01(0.5 + px / (2.2 * hw)), _clamp01(0.5 + py / (2.2 * hh))) for px, py in prof]
        n_v = len(prof)
        for i in range(n_v):
            j = (i + 1) % n_v
            # Beveled front/back fracture facets + razor stepped rim sides
            g.add_tri(cf, front[i], front[j], (0.5, 0.5), p_uv[i], p_uv[j])
            g.add_tri(cb, back[j], back[i], (0.5, 0.5), p_uv[j], p_uv[i])
            u0, u1 = i / n_v, (i + 1) / n_v
            g.add_tri(front[i], back[i], back[j], (u0, 0.0), (u0, 1.0), (u1, 1.0))
            g.add_tri(front[i], back[j], front[j], (u0, 0.0), (u1, 1.0), (u1, 0.0))

    return g


def _build_abyssal_jelly_bell() -> ShellGeo:
    """Translucent scalloped domed deep-sea jellyfish bell (48 radial segments) + 8 curving inner oral arms."""
    g = ShellGeo()

    # 1. Scalloped dome bell (48 radial segments x 18 meridional bands) with delicate 16-lobe ribbed margin
    def bell_pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        # v=0: small non-degenerate apex crown; v=1: undulating 16-lobe scalloped skirt rim tucked slightly inward
        theta = 0.045 + v * (math.pi * 0.62)
        base_r = 1.24 * math.sin(theta)
        # Subtle graceful flare then slight tuck at very rim (classic Pelagia / Chrysaora bell silhouette!)
        tuck = 1.0 - 0.10 * max(0.0, (v - 0.82) / 0.18) ** 2
        scallop_amp = (v ** 1.9) * 0.072
        rib_amp = math.sin(v * math.pi) * 0.026
        rr = max(0.03, base_r * tuck + scallop_amp * math.cos(16.0 * ang) + rib_amp * math.cos(8.0 * ang))
        yy = 0.18 + 1.04 * math.cos(theta) + (v ** 2.2) * 0.052 * math.cos(16.0 * ang)
        return (math.cos(ang) * rr, yy, math.sin(ang) * rr)

    g.add_grid(48, 18, bell_pos)

    # 2. Translucent inner subumbrella diaphragm lip curving upward inside the bell
    def sub_pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        rr = 1.06 * (1.0 - 0.72 * v) + 0.045 * (1.0 - v) * math.cos(16.0 * ang)
        yy = -0.14 + 0.72 * math.sin(v * math.pi * 0.55)
        return (math.cos(ang) * rr, yy, math.sin(ang) * rr)

    g.add_grid(48, 6, sub_pos)

    # 3. 8 graceful sinuous inner oral arms / frilled ribbon streamers trailing beneath the bell
    for arm_i in range(8):
        a0 = arm_i * (TAU / 8.0) + 0.18
        r_root = 0.24 if (arm_i % 2 == 0) else 0.44
        arm_len = 1.78 if (arm_i % 2 == 0) else 1.48
        phase = arm_i * 0.95
        tw_dir = 1.0 if (arm_i % 2 == 0) else -1.0

        def arm_pos(
            u: float,
            v: float,
            _a0=a0,
            _rr=r_root,
            _len=arm_len,
            _ph=phase,
            _tw=tw_dir,
        ) -> tuple[float, float, float]:
            # v=0: attached inside subumbrella; v=1: gracefully tapering flowing ribbon tip
            yy = 0.36 - v * _len
            sway_ang = _a0 + _tw * (0.42 * v + 0.22 * math.sin(v * 5.2 + _ph))
            rad_c = _rr * (1.0 + 0.55 * v) + 0.14 * math.sin(v * 4.4 + _ph) * v
            cx = math.cos(sway_ang) * rad_c
            cz = math.sin(sway_ang) * rad_c
            # Ribbon half-width with organic ruffled edge along v
            half_w = (0.115 * (1.0 - 0.82 * v) + 0.022) * (1.0 + 0.25 * math.sin(v * 14.0 + _ph))
            s = (u - 0.5) * 2.0
            # Local tangent + slight helical ribbon twist
            tw_ang = sway_ang + 0.5 * math.pi + _tw * v * 2.6
            ox = math.cos(tw_ang) * half_w * s
            oz = math.sin(tw_ang) * half_w * s
            oy = 0.028 * math.sin(v * 12.0 + _ph) * s
            return (cx + ox, yy + oy, cz + oz)

        g.add_grid(4, 14, arm_pos)

    return g


def _build_ferrofluid_spike_crown() -> ShellGeo:
    """Smooth liquid ferrofluid pool erupting into 13 sharp magnetic Rosensweig cone spikes with concave base fillets."""
    g = ShellGeo()

    # 13 magnetic Rosensweig instability spikes: (sx, sz, height, fillet_sigma)
    spikes: list[tuple[float, float, float, float]] = [(0.0, 0.0, 1.48, 0.30)]
    for i in range(5):
        a = i * (TAU / 5.0) + 0.22
        r_s = 0.58
        spikes.append((math.cos(a) * r_s, math.sin(a) * r_s, 1.02 + 0.08 * math.sin(i * 2.1), 0.24))
    for i in range(7):
        a = i * (TAU / 7.0) + 0.55
        r_s = 1.02
        spikes.append((math.cos(a) * r_s, math.sin(a) * r_s, 0.64 + 0.09 * math.cos(i * 1.9), 0.20))

    # Continuous smooth polar surface (56 radial x 32 rings -> 7168 double-sided tris, silky liquid chrome normals!)
    def pool_pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        r_max = 1.56
        # Non-degenerate tiny pole radius r_min = 0.008 so apex is needle-sharp with zero degenerate tris
        rr = 0.008 + (r_max - 0.008) * (v ** 1.08)
        x = math.cos(ang) * rr
        z = math.sin(ang) * rr

        # Smooth rounded liquid meniscus pool base (drops cleanly to y=0 at perimeter r=r_max)
        edge_t = max(0.0, 1.0 - (rr / r_max) ** 2.4)
        base_h = 0.20 * (edge_t ** 0.58)

        # Sum smooth hyperbolic concave-fillet Rosensweig magnetic spikes
        spike_h = 0.0
        for sx, sz, sh, sig in spikes:
            d = math.hypot(x - sx, z - sz)
            # Hyperbolic cusp-like peak (smoothly differentiable everywhere, crisp liquid spike apex + concave base!)
            spike_h += sh * math.exp(-((d / sig) ** 1.32))

        # Slight pool rim containment so spikes never clip past perimeter
        y = max(0.0, base_h + spike_h * (edge_t ** 0.35))
        return (x, y, z)

    g.add_grid(56, 32, pool_pos)
    return g


def _build_cathedral_rose_window() -> ShellGeo:
    """Circular gothic tracery rose-window frame with radial stone ribs, outer ring molding, and recessed lancet panes."""
    g = ShellGeo()

    def uv_xy(x: float, y: float) -> tuple[float, float]:
        return (_clamp01(0.5 + x / 3.04), _clamp01(0.5 + y / 3.04))

    def add_stone_ring(r_in: float, r_out: float, half_z: float, segs: int) -> None:
        # 6-point molded stone cross-section around circumference in XY plane
        r_mid = 0.5 * (r_in + r_out)
        prof = (
            (r_in, -half_z * 0.55),
            (r_in + (r_out - r_in) * 0.22, -half_z),
            (r_out - (r_out - r_in) * 0.18, -half_z),
            (r_out, 0.0),
            (r_out - (r_out - r_in) * 0.18, half_z),
            (r_in + (r_out - r_in) * 0.22, half_z),
            (r_in, half_z * 0.55),
            (r_mid * 0.0 + r_in, 0.0),
        )
        n_p = len(prof)
        for i in range(segs):
            a0 = (i / segs) * TAU
            a1 = ((i + 1) / segs) * TAU
            c0, s0 = math.cos(a0), math.sin(a0)
            c1, s1 = math.cos(a1), math.sin(a1)
            for p_i in range(n_p):
                p_j = (p_i + 1) % n_p
                rp0, zp0 = prof[p_i]
                rp1, zp1 = prof[p_j]
                p00 = (c0 * rp0, s0 * rp0, zp0)
                p10 = (c1 * rp0, s1 * rp0, zp0)
                p11 = (c1 * rp1, s1 * rp1, zp1)
                p01 = (c0 * rp1, s0 * rp1, zp1)
                g.add_tri(p00, p10, p11, uv_xy(p00[0], p00[1]), uv_xy(p10[0], p10[1]), uv_xy(p11[0], p11[1]))
                g.add_tri(p00, p11, p01, uv_xy(p00[0], p00[1]), uv_xy(p11[0], p11[1]), uv_xy(p01[0], p01[1]))

    # 1. Outer gothic stone bezel ring + middle tracery ring + inner oculus ring
    add_stone_ring(1.34, 1.50, 0.105, 48)
    add_stone_ring(0.86, 0.94, 0.068, 48)
    add_stone_ring(0.32, 0.41, 0.082, 32)

    # 2. 12 sculpted radial stone mullion ribs + 12 outer gothic pointed lancet arch ribs
    def add_rib_bar(x0: float, y0: float, x1: float, y1: float, half_w: float, half_z: float) -> None:
        dx, dy = x1 - x0, y1 - y0
        ln = math.hypot(dx, dy)
        if ln < 1e-4:
            return
        tx, ty = -dy / ln, dx / ln
        # 4-sided diamond/beveled stone mullion cross-section
        offs = ((tx * half_w, ty * half_w, 0.0), (0.0, 0.0, half_z), (-tx * half_w, -ty * half_w, 0.0), (0.0, 0.0, -half_z))
        for k in range(4):
            kn = (k + 1) % 4
            ox0, oy0, oz0 = offs[k]
            ox1, oy1, oz1 = offs[kn]
            a = (x0 + ox0, y0 + oy0, oz0)
            b = (x1 + ox0, y1 + oy0, oz0)
            c = (x1 + ox1, y1 + oy1, oz1)
            d = (x0 + ox1, y0 + oy1, oz1)
            g.add_tri(a, b, c, uv_xy(a[0], a[1]), uv_xy(b[0], b[1]), uv_xy(c[0], c[1]))
            g.add_tri(a, c, d, uv_xy(a[0], a[1]), uv_xy(c[0], c[1]), uv_xy(d[0], d[1]))

    n_spokes = 12
    for i in range(n_spokes):
        ang = i * (TAU / n_spokes)
        ca, sa = math.cos(ang), math.sin(ang)
        add_rib_bar(ca * 0.36, sa * 0.36, ca * 1.40, sa * 1.40, 0.036, 0.072)

        # Pointed gothic arch between adjacent mullions across the outer lancet gallery
        ang_next = (i + 1) * (TAU / n_spokes)
        ang_mid = 0.5 * (ang + ang_next)
        p_l = (math.cos(ang) * 0.92, math.sin(ang) * 0.92)
        p_r = (math.cos(ang_next) * 0.92, math.sin(ang_next) * 0.92)
        p_apex = (math.cos(ang_mid) * 1.36, math.sin(ang_mid) * 1.36)
        add_rib_bar(p_l[0], p_l[1], p_apex[0], p_apex[1], 0.026, 0.056)
        add_rib_bar(p_r[0], p_r[1], p_apex[0], p_apex[1], 0.026, 0.056)

    # 3. Recessed stained-glass lancet pane plane (r = 0.02..1.37 at z = 0.0, planar UV aligned 1:1 with cathedral_stained_rose)
    def pane_pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        rr = 0.02 + 1.35 * v
        return (math.cos(ang) * rr, math.sin(ang) * rr, 0.0)

    def pane_uv(u: float, v: float) -> tuple[float, float]:
        px, py, _ = pane_pos(u, v)
        return uv_xy(px, py)

    g.add_grid(48, 8, pane_pos, uv_fn=pane_uv)
    return g


def _rot_xyz(p: tuple[float, float, float], rx: float, ry: float, rz: float) -> tuple[float, float, float]:
    x, y, z = p
    cx, sx = math.cos(rx), math.sin(rx)
    y, z = y * cx - z * sx, y * sx + z * cx
    cy, sy = math.cos(ry), math.sin(ry)
    x, z = x * cy + z * sy, -x * sy + z * cy
    cz, sz = math.cos(rz), math.sin(rz)
    x, y = x * cz - y * sz, x * sz + y * cz
    return (x, y, z)


def _build_orrery_armillary_rings() -> ShellGeo:
    """Nested 3-axis beveled astronomical brass armillary rings + 3 orbiting planetary spheres on slender stems."""
    g = ShellGeo()

    def add_beveled_ring(
        major_r: float,
        band_w: float,
        band_t: float,
        rx: float,
        ry: float,
        rz: float,
        segs: int = 44,
        notches: int = 0,
    ) -> None:
        # Chamfered octagonal brass band cross-section (8 profile points around circumference)
        hw, ht = band_w * 0.5, band_t * 0.5
        ch = 0.28
        prof = (
            (-ht, -hw * (1.0 - ch)),
            (-ht * (1.0 - ch), -hw),
            (ht * (1.0 - ch), -hw),
            (ht, -hw * (1.0 - ch)),
            (ht, hw * (1.0 - ch)),
            (ht * (1.0 - ch), hw),
            (-ht * (1.0 - ch), hw),
            (-ht, hw * (1.0 - ch)),
        )
        n_p = len(prof)

        def r_pos(u: float, v: float) -> tuple[float, float, float]:
            ang = u * TAU
            idx_f = (v % 1.0) * n_p
            i0 = int(idx_f) % n_p
            i1 = (i0 + 1) % n_p
            tf = idx_f - int(idx_f)
            dr = prof[i0][0] * (1.0 - tf) + prof[i1][0] * tf
            dy = prof[i0][1] * (1.0 - tf) + prof[i1][1] * tf
            # Subtle engraved degree-notch reliefs along ecliptic outer edge
            if notches > 0 and dr > 0.0:
                notch = max(0.0, math.cos(ang * notches) ** 6.0) * 0.022
                dr += notch
            rr = major_r + dr
            return _rot_xyz((math.cos(ang) * rr, dy, math.sin(ang) * rr), rx, ry, rz)

        g.add_grid(segs, n_p, r_pos)

    # 1. Outer Meridian Ring (upright), Tilted Ecliptic Band (with 24 degree notches), Inner Equatorial Ring
    add_beveled_ring(1.48, 0.095, 0.055, math.radians(90.0), math.radians(16.0), 0.0, segs=44, notches=0)
    add_beveled_ring(1.30, 0.165, 0.048, math.radians(23.5), math.radians(-12.0), math.radians(14.0), segs=48, notches=24)
    add_beveled_ring(1.02, 0.082, 0.046, math.radians(-14.0), math.radians(28.0), math.radians(-18.0), segs=40, notches=0)

    # 2. Central brass solar boss + slender polar spindle rod
    def add_sphere(cx: float, cy: float, cz: float, rad: float, scols: int = 16, srows: int = 10) -> None:
        def s_pos(u: float, v: float) -> tuple[float, float, float]:
            lon = u * TAU
            lat = 0.06 + v * (math.pi - 0.12)
            sr = math.sin(lat) * rad
            return (cx + math.cos(lon) * sr, cy + math.cos(lat) * rad, cz + math.sin(lon) * sr)

        g.add_grid(scols, srows, s_pos)

    def add_stem(p0: tuple[float, float, float], p1: tuple[float, float, float], rad: float) -> None:
        dx, dy, dz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        ln = math.sqrt(dx * dx + dy * dy + dz * dz)
        if ln < 1e-4:
            return
        ax, ay, az = dx / ln, dy / ln, dz / ln
        up = (0.0, 1.0, 0.0) if abs(ay) < 0.9 else (1.0, 0.0, 0.0)
        tx = ay * up[2] - az * up[1]
        ty = az * up[0] - ax * up[2]
        tz = ax * up[1] - ay * up[0]
        tl = math.sqrt(tx * tx + ty * ty + tz * tz)
        tx, ty, tz = tx / tl, ty / tl, tz / tl
        bx = ay * tz - az * ty
        by = az * tx - ax * tz
        bz = ax * ty - ay * tx

        def t_pos(u: float, v: float) -> tuple[float, float, float]:
            ang = u * TAU
            ca, sa = math.cos(ang) * rad, math.sin(ang) * rad
            return (
                p0[0] + dx * v + tx * ca + bx * sa,
                p0[1] + dy * v + ty * ca + by * sa,
                p0[2] + dz * v + tz * ca + bz * sa,
            )

        g.add_grid(8, 2, t_pos)

    # Central sun orb & polar axis spindle
    add_sphere(0.0, 0.0, 0.0, 0.20, scols=16, srows=10)
    p_top = _rot_xyz((0.0, 1.46, 0.0), math.radians(23.5), math.radians(-12.0), math.radians(14.0))
    p_bot = _rot_xyz((0.0, -1.46, 0.0), math.radians(23.5), math.radians(-12.0), math.radians(14.0))
    add_stem(p_bot, p_top, 0.022)

    # 3 orbiting planetary spheres mounted on slender radial brass arm stems
    planets = (
        ((0.76, 0.24, 0.34), 0.145),
        ((-0.54, -0.18, 0.42), 0.115),
        ((-0.38, 0.32, -1.04), 0.105),
    )
    for pos, prad in planets:
        add_stem((0.0, 0.0, 0.0), pos, 0.018)
        add_sphere(pos[0], pos[1], pos[2], prad, scols=14, srows=8)

    return g


def _build_kintsugi_vessel_shards() -> ShellGeo:
    """Classical ovoid porcelain vessel cleanly fractured into 10 slightly-exploded curved shards with wall thickness."""
    g = ShellGeo()

    def vase_r(v_norm: float) -> float:
        # Classical Song/Ming ovoid porcelain silhouette (y = 0..2.40): foot -> full belly -> slender neck -> flared lip
        if v_norm < 0.12:
            t = v_norm / 0.12
            return 0.42 + 0.06 * math.sin(t * math.pi * 0.5)
        if v_norm < 0.72:
            t = (v_norm - 0.12) / 0.60
            return 0.48 + 0.44 * (max(0.0, math.sin(t * math.pi * 0.88)) ** 0.85)
        t = (v_norm - 0.72) / 0.28
        # Concave neck waist dipping to r=0.35 then flaring gracefully to r=0.47 lip
        return 0.56 - 0.21 * math.sin(t * math.pi * 0.78) + 0.12 * (t ** 2.2)

    # 10 organic kintsugi shards across 3 vertical tiers (a0_deg, a1_deg, v0, v1, dr_exp, dy_exp, tilt_deg, seed)
    shard_specs = (
        # Lower belly tier (3 shards)
        (4.0, 122.0, 0.02, 0.36, 0.09, 0.02, 3.5, 11),
        (126.0, 244.0, 0.02, 0.35, 0.11, 0.03, -4.0, 17),
        (248.0, 360.0, 0.02, 0.37, 0.08, 0.02, 3.0, 23),
        # Mid belly hero tier (4 shards — largest explosion gaps so molten gold glows through!)
        (-12.0, 76.0, 0.38, 0.72, 0.15, 0.08, 5.5, 29),
        (80.0, 172.0, 0.37, 0.71, 0.13, 0.06, -5.0, 37),
        (176.0, 266.0, 0.38, 0.73, 0.16, 0.09, 4.5, 41),
        (270.0, 344.0, 0.39, 0.71, 0.14, 0.07, -4.2, 47),
        # Upper shoulder & flared neck tier (3 shards)
        (12.0, 130.0, 0.74, 0.99, 0.12, 0.14, 6.0, 53),
        (134.0, 250.0, 0.73, 0.99, 0.14, 0.16, -5.5, 59),
        (254.0, 368.0, 0.75, 0.99, 0.11, 0.13, 4.8, 67),
    )

    h_total = 2.40
    wall_t = 0.072

    for a0_d, a1_d, v0, v1, dr_e, dy_e, tilt_d, sd in shard_specs:
        a0, a1 = math.radians(a0_d), math.radians(a1_d)
        a_mid = 0.5 * (a0 + a1)
        v_mid = 0.5 * (v0 + v1)
        off_x = math.cos(a_mid) * dr_e
        off_z = math.sin(a_mid) * dr_e
        tilt = math.radians(tilt_d)

        def shard_pt(u: float, v: float, inner: bool) -> tuple[float, float, float]:
            # Organic jagged kintsugi fault edge perturbation along shard boundaries!
            jit_a = 0.065 * math.sin(v * math.pi * 2.3 + sd) * (1.0 - 2.0 * abs(u - 0.5)) * 0.0
            edge_a = 0.048 * math.sin(v * math.pi * 3.0 + sd * 0.7) * (1.0 - u) + 0.048 * math.cos(v * math.pi * 2.5 + sd) * u
            edge_v = 0.022 * math.sin(u * math.pi * 2.8 + sd * 1.1) * (1.0 - v) + 0.022 * math.cos(u * math.pi * 2.4 + sd) * v
            ang = a0 + (a1 - a0) * u + edge_a + jit_a
            vn = max(0.0, min(1.0, v0 + (v1 - v0) * v + edge_v))
            rr = max(0.12, vase_r(vn) - (wall_t if inner else 0.0))
            yy = vn * h_total
            # Subtle radial outward tilt around shard midpoint
            dy_loc = yy - v_mid * h_total
            rr_t = rr + dy_loc * math.sin(tilt) * 0.35
            return (math.cos(ang) * rr_t + off_x, yy + dy_e, math.sin(ang) * rr_t + off_z)

        cols, rows = 8, 6
        # Smooth outer porcelain face + smooth inner porcelain face
        g.add_grid(cols, rows, lambda u, v, _sp=shard_pt: _sp(u, v, False))
        g.add_grid(cols, rows, lambda u, v, _sp=shard_pt: _sp(u, v, True))

        # Crisp fractured ceramic thickness rim walls along all 4 perimeter edges of the shard!
        def add_rim_edge(pts_out: list[tuple[float, float, float]], pts_in: list[tuple[float, float, float]]) -> None:
            m = len(pts_out)
            for i in range(m - 1):
                u0, u1 = i / (m - 1), (i + 1) / (m - 1)
                g.add_tri(pts_out[i], pts_out[i + 1], pts_in[i + 1], (u0, 0.0), (u1, 0.0), (u1, 1.0))
                g.add_tri(pts_out[i], pts_in[i + 1], pts_in[i], (u0, 0.0), (u1, 1.0), (u0, 1.0))

        # Bottom, Top, Left, Right fracture walls
        add_rim_edge([shard_pt(i / cols, 0.0, False) for i in range(cols + 1)], [shard_pt(i / cols, 0.0, True) for i in range(cols + 1)])
        add_rim_edge([shard_pt(i / cols, 1.0, False) for i in range(cols + 1)], [shard_pt(i / cols, 1.0, True) for i in range(cols + 1)])
        add_rim_edge([shard_pt(0.0, j / rows, False) for j in range(rows + 1)], [shard_pt(0.0, j / rows, True) for j in range(rows + 1)])
        add_rim_edge([shard_pt(1.0, j / rows, False) for j in range(rows + 1)], [shard_pt(1.0, j / rows, True) for j in range(rows + 1)])

    return g


def _build_aurora_curtain_ribbon() -> ShellGeo:
    """Tall, soaring, multi-pleated S-curved vertical sinusoidal ribbon sheet (64x24 grid) for polar aurora curtains."""
    g = ShellGeo()

    def curtain_pos(u: float, v: float) -> tuple[float, float, float]:
        # u in [0, 1] sweeps horizontally along serpentine multi-pleated drapery; v in [0, 1] rises vertically!
        s = (u - 0.5) * 2.0  # -1..1
        # Sweeping serpentine polar ribbon path with 3 graceful aurora pleats
        x = s * 2.35 + 0.34 * math.sin(u * 3.0 * math.pi + 0.35) + 0.14 * math.sin(u * 6.0 * math.pi)
        z = (
            0.78 * math.sin(u * 2.5 * math.pi - 0.4)
            + 0.36 * math.cos(u * 5.0 * math.pi + 0.6)
            + 0.16 * math.sin(u * 8.0 * math.pi)
        )
        # Upper-altitude geomagnetic field-line drift sway as curtain rises
        x += 0.22 * (v ** 1.6) * math.cos(u * 2.5 * math.pi)
        z += 0.28 * (v ** 1.5) * math.sin(u * 3.0 * math.pi + 0.5)

        # Undulating luminous bottom hem rising into soaring vertical aurora rays
        y_bot = 0.22 + 0.28 * math.sin(u * 3.5 * math.pi + 0.2) + 0.12 * math.cos(u * 7.0 * math.pi)
        h_local = 3.25 + 0.42 * math.sin(u * math.pi) + 0.18 * math.cos(u * 5.0 * math.pi)
        y = y_bot + v * h_local
        return (x, y, z)

    g.add_grid(64, 24, curtain_pos)
    return g


def _build_clockwork_butterfly_wing() -> ShellGeo:
    """Sculpted 3D spread-wing swallowtail butterfly (~24 deg dihedral lift) with symmetric planar UVs aligned 1:1 with butterfly_filigree_opal."""
    g = ShellGeo()

    # Planar UV bounds matching butterfly_filigree_opal 1:1: x_flat in [-1.62, 1.62], z_flat in [-1.25, 1.25]
    def wing_uv(xf: float, zf: float) -> tuple[float, float]:
        return (_clamp01(0.5 + xf / 3.28), _clamp01(0.5 - zf / 2.56))

    # Build symmetric Left (-1) and Right (+1) forewings + swallowtail hindwings!
    dihedral = math.radians(24.0)
    cd, sd = math.cos(dihedral), math.sin(dihedral)

    for side in (-1.0, 1.0):
        # 1. Forewing (sweeping arched upper wing: x_flat 0.08..1.52, z_flat -1.04..0.18)
        def fw_flat(u: float, v: float, _s=side) -> tuple[float, float]:
            # u: root (0) -> outer wingtip (1); v: leading edge (0) -> trailing edge (1)
            # Rounded graceful monarch/swallowtail leading edge sweeping forward & outward
            z_lead = -0.22 - 0.84 * (u ** 0.78) + 0.26 * (u ** 2.6)
            z_trail = 0.18 - 0.24 * (u ** 1.15) - 0.36 * (u ** 3.2)
            # Slight scalloped outer wingtip rounding
            x_max = 1.52 * (1.0 - 0.18 * (v ** 1.7))
            xf = _s * (0.07 + u * (x_max - 0.07))
            zf = z_lead * (1.0 - v) + z_trail * v
            return (xf, zf)

        def fw_pos(u: float, v: float, _s=side) -> tuple[float, float, float]:
            xf, zf = fw_flat(u, v)
            ax = abs(xf)
            # Gentle graceful dihedral lift (~24 deg) + subtle aerodynamic wing camber arch
            camber = 0.085 * math.sin(v * math.pi) * math.sin(u * math.pi)
            rx = _s * (ax * cd)
            ry = ax * sd + camber
            return (rx, ry, zf)

        g.add_grid(14, 10, fw_pos, uv_fn=lambda u, v, _f=fw_flat: wing_uv(*_f(u, v)))

        # 2. Hindwing with iconic scalloped margin & elongated swallowtail streamer!
        def hw_flat(u: float, v: float, _s=side) -> tuple[float, float]:
            # Polar-like fan from thorax anchor (0.06, 0.12) sweeping across rear sector [0.06*pi .. 0.46*pi]
            ang = 0.08 + v * (math.pi * 0.44)
            # Scalloped hindwing outline + unmistakable elongated swallowtail tip around v = 0.62!
            scallop = 0.045 * math.sin(v * 5.0 * math.pi)
            tail = 0.38 * math.exp(-(((v - 0.62) / 0.11) ** 2))
            r_outer = (0.98 - 0.16 * v) * (0.86 + 0.14 * math.sin(v * math.pi)) + scallop + tail
            rr = 0.06 + u * r_outer
            xf = _s * (0.05 + math.cos(ang) * rr)
            zf = 0.06 + math.sin(ang) * rr
            return (xf, zf)

        def hw_pos(u: float, v: float, _s=side) -> tuple[float, float, float]:
            xf, zf = hw_flat(u, v)
            ax = abs(xf)
            # Slightly softer dihedral (~19 deg) so forewing overlaps hindwing gracefully in 3D
            dh = math.radians(19.0)
            camber = 0.05 * math.sin(u * math.pi) * math.sin(v * math.pi) - 0.025
            return (_s * (ax * math.cos(dh)), ax * math.sin(dh) + camber, zf)

        g.add_grid(14, 14, hw_pos, uv_fn=lambda u, v, _f=hw_flat: wing_uv(*_f(u, v)))

        # 3. Delicate curved clockwork antenna sweeping forward & gently outward from head
        def ant_pos(u: float, v: float, _s=side) -> tuple[float, float, float]:
            ang = u * TAU
            rad = 0.015 * (1.0 - 0.45 * v) + 0.008 * (v ** 4.0)
            cx = _s * (0.03 + 0.24 * (v ** 1.35))
            cy = 0.03 + 0.14 * math.sin(v * math.pi * 0.72)
            cz = -0.44 - 0.56 * v
            return (cx + math.cos(ang) * rad, cy + math.sin(ang) * rad, cz)

        g.add_grid(6, 8, ant_pos)

    # 4. Slender sculpted central butterfly head, thorax & tapering abdomen along Z (-0.48 .. +0.62)
    def body_pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        zz = -0.46 + v * 1.06
        # Head bulb (v~0.08), robust thorax (v~0.32), slender tapered abdomen (v~0.55..1.0)
        head = 0.065 * math.exp(-(((v - 0.07) / 0.08) ** 2))
        thorax = 0.095 * math.exp(-(((v - 0.30) / 0.15) ** 2))
        abdom = 0.062 * (max(0.0, math.sin(max(0.0, (v - 0.35) / 0.65) * math.pi)) ** 0.75)
        rad = max(0.016, head + thorax + abdom)
        return (math.cos(ang) * rad * 0.92, math.sin(ang) * rad * 0.85, zz)

    g.add_grid(12, 16, body_pos, uv_fn=lambda u, v: wing_uv(0.0, -0.46 + v * 1.06))
    return g


def _build_basalt_hex_pillars() -> ShellGeo:
    """Sculpted cluster of 11 interlocking hexagonal volcanic basalt columns at staggered heights with beveled top caps."""
    g = ShellGeo()

    # Tight honeycomb layout with intentional 0.055-stud volcanic magma fault crevices between columns!
    # (cx, cz, radius, height, cap_tilt_x, cap_tilt_z)
    pitch = 0.76
    dy_hex = pitch * math.sqrt(3.0) * 0.5
    pillars = (
        # Hero central spire cluster
        (0.00, 0.00, 0.385, 2.82, 0.08, -0.05),
        (pitch, 0.00, 0.375, 2.26, -0.07, 0.06),
        (-pitch, 0.00, 0.375, 2.42, 0.06, 0.08),
        (pitch * 0.5, dy_hex, 0.372, 1.96, -0.05, -0.09),
        (-pitch * 0.5, dy_hex, 0.372, 2.12, 0.09, -0.04),
        (pitch * 0.5, -dy_hex, 0.372, 1.78, -0.08, 0.05),
        (-pitch * 0.5, -dy_hex, 0.372, 1.54, 0.05, 0.07),
        # Stepped outer terraced columns creating dramatic volcanic caldera silhouette
        (pitch * 1.5, dy_hex, 0.360, 1.24, -0.06, -0.06),
        (-pitch * 1.5, -dy_hex, 0.360, 1.12, 0.07, 0.05),
        (0.00, dy_hex * 2.0, 0.355, 0.94, -0.04, -0.08),
        (0.00, -dy_hex * 2.0, 0.355, 0.76, 0.06, 0.06),
    )

    for cx, cz, rad, h, tx, tz in pillars:
        bevel_h = 0.11
        rad_top = rad * 0.84
        base_ring = []
        shaft_top = []
        cap_ring = []
        for i in range(6):
            ang = i * (TAU / 6.0) + math.radians(30.0)
            ca, sa = math.cos(ang), math.sin(ang)
            px_b, pz_b = cx + ca * rad, cz + sa * rad
            px_t, pz_t = cx + ca * rad_top, cz + sa * rad_top
            tilt_y = ca * rad * tx + sa * rad * tz
            base_ring.append((px_b, 0.0, pz_b))
            shaft_top.append((px_b, max(0.25, h - bevel_h + tilt_y), pz_b))
            cap_ring.append((px_t, max(0.32, h + tilt_y * 0.85), pz_t))

        cap_center = (cx, h + 0.025, cz)
        for i in range(6):
            j = (i + 1) % 6
            u0, u1 = i / 6.0, (i + 1) / 6.0
            # Vertical hexagonal basalt shaft wall (v=0 base -> v=0.88 shoulder)
            g.add_tri(base_ring[i], base_ring[j], shaft_top[j], (u0, 0.0), (u1, 0.0), (u1, 0.88))
            g.add_tri(base_ring[i], shaft_top[j], shaft_top[i], (u0, 0.0), (u1, 0.88), (u0, 0.88))
            # Crisp chamfered hexagonal bevel collar (v=0.88 -> 0.96)
            g.add_tri(shaft_top[i], shaft_top[j], cap_ring[j], (u0, 0.88), (u1, 0.88), (u1, 0.96))
            g.add_tri(shaft_top[i], cap_ring[j], cap_ring[i], (u0, 0.88), (u1, 0.96), (u0, 0.96))
            # Top volcanic fracture cap fan
            g.add_tri(cap_ring[i], cap_ring[j], cap_center, (u0, 0.96), (u1, 0.96), (0.5, 1.0))

    return g


def _build_mycelium_canopy_cluster() -> ShellGeo:
    """Cluster of 5 graceful curved bioluminescent forest mushrooms with fluted bell caps, concave gill undersides & slender curving stems."""
    g = ShellGeo()

    # 5 organic forest mushrooms: (root_x, root_z, height, cap_r, cap_h, lean_ang, lean_dist, cap_tilt)
    mushrooms = (
        (0.00, 0.00, 2.52, 0.88, 0.56, 0.35, 0.34, 0.22),
        (0.38, -0.26, 1.88, 0.66, 0.44, -0.75, 0.56, 0.30),
        (-0.42, 0.20, 1.54, 0.58, 0.38, 2.35, 0.52, 0.28),
        (0.18, 0.44, 1.06, 0.42, 0.28, 1.25, 0.46, 0.34),
        (-0.34, -0.36, 0.76, 0.34, 0.22, -2.25, 0.38, 0.32),
    )

    for idx, (rx0, rz0, h, cap_r, cap_h, l_ang, l_dist, c_tilt) in enumerate(mushrooms):
        ca_l, sa_l = math.cos(l_ang), math.sin(l_ang)

        def stem_center(v: float) -> tuple[float, float, float]:
            # Graceful S-curving organic stem rising from root base (y=0) to cap apex attachment
            sway = l_dist * (max(0.0, math.sin(v * math.pi * 0.72)) ** 1.15)
            lat = 0.08 * math.sin(v * math.pi * 1.4 + idx)
            cx = rx0 + ca_l * sway - sa_l * lat
            cz = rz0 + sa_l * sway + ca_l * lat
            cy = v * h
            return (cx, cy, cz)

        # 1. Slender curving stem (flares gently at mycelium root base y=0, narrows near cap collar)
        def stem_pos(u: float, v: float, _sc=stem_center, _cr=cap_r) -> tuple[float, float, float]:
            ang = u * TAU
            cx, cy, cz = _sc(v)
            base_r = _cr * 0.16
            rad = base_r * (1.45 - 0.78 * (v ** 0.55) + 0.18 * (v ** 3.0))
            return (cx + math.cos(ang) * rad, cy, cz + math.sin(ang) * rad)

        g.add_grid(10, 8, stem_pos)

        # Cap anchor & orientation basis (tilts gracefully outward along lean direction!)
        top_x, top_y, top_z = stem_center(1.0)
        ct, st = math.cos(c_tilt), math.sin(c_tilt)

        def to_cap_world(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
            # Rotate in lean plane (local +X along lean_ang, local +Y up)
            rx_l = lx * ct + ly * st
            ry_l = -lx * st + ly * ct
            wx = top_x + rx_l * ca_l - lz * sa_l
            wy = top_y + ry_l
            wz = top_z + rx_l * sa_l + lz * ca_l
            return (wx, wy, wz)

        # 2. Fluted organic bell cap top dome (v=0 apex -> v=1 scalloped margin)
        def cap_top_pos(u: float, v: float, _cr=cap_r, _ch=cap_h, _idx=idx) -> tuple[float, float, float]:
            ang = u * TAU
            flute = 1.0 + 0.055 * (v ** 1.8) * math.cos(14.0 * ang + _idx)
            rr = max(0.015, _cr * (v ** 0.88) * flute)
            # Graceful bell dome with slight upturned translucent mushroom margin
            ly = _ch * (max(0.0, math.cos(v * math.pi * 0.49)) ** 0.85) + 0.04 * _ch * math.cos(14.0 * ang + _idx) * (v ** 2.2) - _ch * 0.24
            return to_cap_world(math.cos(ang) * rr, ly, math.sin(ang) * rr)

        g.add_grid(20, 8, cap_top_pos)

        # 3. Concave radial bioluminescent gill underside tucking from margin into upper stem
        def gill_pos(u: float, v: float, _cr=cap_r, _ch=cap_h, _idx=idx) -> tuple[float, float, float]:
            ang = u * TAU
            flute = 1.0 + 0.055 * ((1.0 - v) ** 1.8) * math.cos(14.0 * ang + _idx)
            # v=0: outer cap rim -> v=1: inner stem collar
            rr = (_cr * (1.0 - 0.86 * v) + _cr * 0.04) * flute
            ly = -_ch * 0.24 + _ch * 0.34 * math.sin(v * math.pi * 0.65) + 0.018 * _ch * math.cos(24.0 * ang) * (1.0 - v)
            return to_cap_world(math.cos(ang) * rr, ly, math.sin(ang) * rr)

        def gill_uv(u: float, v: float) -> tuple[float, float]:
            ang = u * TAU
            r_uv = 0.45 * (1.0 - 0.82 * v)
            return (_clamp01(0.5 + math.cos(ang) * r_uv), _clamp01(0.5 + math.sin(ang) * r_uv))

        g.add_grid(20, 5, gill_pos, uv_fn=gill_uv)

    return g


def _build_leviathan_dragon_head() -> ShellGeo:
    """Horned celestial serpent/dragon skull facing -Z forward with swept antler-horns, armored brow, open jaw & flowing mane crest."""
    g = ShellGeo()

    # 1. Sculpted armored upper cranium & elongated snout facing -Z (z: +0.58 occiput -> -1.32 snout tip)
    def upper_skull_pos(u: float, v: float) -> tuple[float, float, float]:
        # u around upper arch [0..1] -> ang from -pi (left cheek) over 0 (top ridge) to +pi (right cheek)
        ang = (u - 0.5) * TAU
        ca, sa = math.cos(ang), math.sin(ang)
        zz = 0.58 - v * 1.90  # v=0 back of skull -> v=1 nose tip
        # Profile: broad armored cranium at v=0.25, sculpted eye-socket taper at v=0.50, sleek flaring dragon snout at v=0.82, pointed tip at v=1.0
        w_prof = 0.42 * math.sin(max(0.02, v * 0.94 + 0.04) * math.pi) ** 0.55 + 0.14 * math.exp(-(((v - 0.24) / 0.18) ** 2))
        w_prof *= 1.0 - 0.65 * (v ** 3.8) + 0.12 * math.exp(-(((v - 0.84) / 0.10) ** 2))
        h_prof = 0.32 * math.sin(max(0.02, v * 0.95 + 0.03) * math.pi) ** 0.60 + 0.14 * math.exp(-(((v - 0.22) / 0.16) ** 2))
        h_prof *= 1.0 - 0.55 * (v ** 3.2)
        # Flattened palate underside (ca < 0 -> jaw roof) + sculpted twin armored brow ridges (|sa| ~ 0.65, ca > 0)
        brow = 0.085 * math.exp(-(((v - 0.38) / 0.14) ** 2)) * max(0.0, math.sin(abs(ang) * 1.5)) * (1.0 if ca > -0.1 else 0.0)
        keel = 0.055 * (max(0.0, ca) ** 3.0) * (1.0 - 0.4 * v)
        xx = sa * max(0.03, w_prof)
        yy = (ca * h_prof + brow + keel) if ca >= 0.0 else (ca * h_prof * 0.28)
        # Slight proud lift at snout tip + curved cranial dome
        yy += 0.12 + 0.07 * math.sin(v * math.pi * 1.1) - 0.06 * (v ** 2.2)
        return (xx, yy, zz)

    g.add_grid(24, 16, upper_skull_pos)

    # 2. Sculpted open lower jaw hinged downward (~22 deg open, z: +0.26 -> -1.16)
    def lower_jaw_pos(u: float, v: float) -> tuple[float, float, float]:
        ang = (u - 0.5) * TAU
        ca, sa = math.cos(ang), math.sin(ang)
        zz = 0.26 - v * 1.42
        w_j = 0.33 * (1.0 - 0.72 * (v ** 1.6)) * (0.35 + 0.65 * math.sin(max(0.04, v * 0.92 + 0.06) * math.pi) ** 0.4)
        h_j = 0.14 * (1.0 - 0.55 * (v ** 1.8))
        xx = sa * max(0.025, w_j)
        # Flat upper tongue bed, armored keel chin underneath
        yy_loc = (ca * h_j * 0.25) if ca > 0.0 else (ca * h_j)
        # Jaw pivots open downward as it extends forward toward -Z!
        yy = -0.06 - 0.44 * (v ** 1.15) + yy_loc
        return (xx, yy, zz)

    g.add_grid(18, 12, lower_jaw_pos)

    # 3. Twin swept celestial stag/antler horns + secondary branching tines arching dramatically upward & aft!
    def add_horn_tube(pts_fn, rad_fn, cols: int = 10, rows: int = 14) -> None:
        def h_pos(u: float, v: float) -> tuple[float, float, float]:
            ang = u * TAU
            p = pts_fn(v)
            p_next = pts_fn(min(1.0, v + 0.015))
            p_prev = pts_fn(max(0.0, v - 0.015))
            tx, ty, tz = p_next[0] - p_prev[0], p_next[1] - p_prev[1], p_next[2] - p_prev[2]
            tl = max(math.sqrt(tx * tx + ty * ty + tz * tz), 1e-6)
            tx, ty, tz = tx / tl, ty / tl, tz / tl
            up = (0.0, 1.0, 0.0) if abs(ty) < 0.9 else (1.0, 0.0, 0.0)
            bx = ty * up[2] - tz * up[1]
            by = tz * up[0] - tx * up[2]
            bz = tx * up[1] - ty * up[0]
            bl = max(math.sqrt(bx * bx + by * by + bz * bz), 1e-6)
            bx, by, bz = bx / bl, by / bl, bz / bl
            nx = by * tz - bz * ty
            ny = bz * tx - bx * tz
            nz = bx * ty - by * tx
            r = max(0.012, rad_fn(v))
            ca, sa = math.cos(ang) * r, math.sin(ang) * r
            return (p[0] + bx * ca + nx * sa, p[1] + by * ca + ny * sa, p[2] + bz * ca + nz * sa)

        g.add_grid(cols, rows, h_pos)

    for side in (-1.0, 1.0):
        # Main sweeping imperial stag horn
        def main_horn(v: float, _s=side) -> tuple[float, float, float]:
            x = _s * (0.20 + 0.56 * (v ** 1.15) + 0.10 * math.sin(v * math.pi * 1.4))
            y = 0.34 + 0.86 * (v ** 0.85) + 0.12 * math.sin(v * math.pi)
            z = 0.16 + 1.32 * (v ** 1.08)
            return (x, y, z)

        add_horn_tube(main_horn, lambda v: 0.085 * ((1.0 - 0.84 * v) ** 0.9), cols=10, rows=12)

        # Upper branching antler tine springing out at v=0.45 of main horn
        p_fork = main_horn(0.45)

        def tine_horn(v: float, _s=side, _pf=p_fork) -> tuple[float, float, float]:
            return (
                _pf[0] + _s * (0.28 * v),
                _pf[1] + 0.44 * (v ** 0.85),
                _pf[2] + 0.24 * v,
            )

        add_horn_tube(tine_horn, lambda v: 0.045 * (1.0 - 0.78 * v), cols=8, rows=6)

        # Swept armored cheek-fin flange flaring back behind jaw hinge
        def cheek_fin(u: float, v: float, _s=side) -> tuple[float, float, float]:
            # v=0 root on cheek -> v=1 swept sharp trailing fin edge
            x = _s * (0.34 + 0.36 * (v ** 0.9))
            y = -0.05 + (u - 0.5) * (0.38 * (1.0 - 0.65 * v) + 0.06) + 0.14 * v
            z = 0.08 + 0.82 * v + (u - 0.5) * 0.14
            return (x, y, z)

        g.add_grid(4, 6, cheek_fin)

        # Razor upper & lower dragon fangs (crisp faceted 4-sided pyramids via add_tri)
        for fz, fy, fdir, flen in ((-0.88, 0.04, -1.0, 0.22), (-0.64, 0.02, -1.0, 0.16), (-0.82, -0.34, 1.0, 0.18)):
            fx = side * 0.16
            r_f = 0.036
            tip = (fx, fy + fdir * flen, fz)
            b_ring = [(fx + r_f, fy, fz), (fx, fy, fz + r_f), (fx - r_f, fy, fz), (fx, fy, fz - r_f)]
            for fi in range(4):
                fj = (fi + 1) % 4
                g.add_tri(b_ring[fi], b_ring[fj], tip, (0.2, 0.0), (0.8, 0.0), (0.5, 1.0))

    # 4. Flowing imperial dorsal mane crest (3 swept curved crest blades fanning aft from crown along +Z)
    for m_off, m_h, m_len in ((0.0, 0.62, 1.15), (-0.16, 0.44, 0.94), (0.16, 0.44, 0.94)):
        def mane_pos(u: float, v: float, _ox=m_off, _mh=m_h, _ml=m_len) -> tuple[float, float, float]:
            # u: base on skull ridge (0) -> razor sweeping crest tip (1); v: front brow (0) -> flowing back tail (1)
            env = math.sin(max(0.02, v * 0.96 + 0.02) * math.pi) ** 0.65
            x = _ox * (1.0 + 0.7 * u) + 0.04 * math.sin(v * 5.0 + _ox * 6.0) * u
            y = 0.36 + u * _mh * env + 0.10 * (v ** 1.6) * u
            z = -0.10 + v * _ml + u * 0.28 * (v ** 0.8)
            return (x, y, z)

        g.add_grid(4, 10, mane_pos)

    return g


def _build_leviathan_spine_seg() -> ShellGeo:
    """Tapered dorsal-finned articulated body vertebra with swept lateral celestial fins (aligned along Z for VfxTech.chain)."""
    g = ShellGeo()

    # 1. Sculpted armored elliptical serpentine torso segment aligned along Z (-0.88 front -> +0.88 rear)
    def torso_pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU
        ca, sa = math.cos(ang), math.sin(ang)
        zz = -0.88 + v * 1.76
        # Slight armored overlap bulge near front shoulder tapering gracefully toward rear ball-joint
        taper = 0.86 + 0.20 * math.sin(v * math.pi) - 0.14 * v
        # Crisp dorsal keel ridge at top (sa > 0) + subtle armored lateral scale chine
        keel = 0.075 * (max(0.0, sa) ** 4.0) * (0.6 + 0.4 * math.sin(v * math.pi))
        rx = 0.44 * taper
        ry = 0.36 * taper + keel
        return (ca * rx, sa * ry, zz)

    g.add_grid(24, 14, torso_pos)

    # 2. Tall sculpted swept dorsal fin crest rising along top spine (z: -0.68..+0.96)
    def dorsal_fin_pos(u: float, v: float) -> tuple[float, float, float]:
        # u: thickness/height along fin (0=spine root -> 1=razor swept fin tip); v: front -> back along vertebra
        env = math.sin(max(0.02, v * 0.94 + 0.03) * math.pi) ** 0.65
        scallop = 1.0 + 0.12 * math.sin(v * 3.0 * math.pi) * (u ** 1.4)
        # Subtle graceful thickness near root tapering to razor edge
        half_t = 0.055 * (1.0 - 0.82 * u)
        z_local = -0.66 + v * 1.44 + u * 0.34
        y_local = 0.36 + u * 0.64 * env * scallop
        return (half_t * math.sin(v * 2.0 * math.pi) * 0.25, y_local, z_local)

    # Two angled side faces for crisp sculpted fin volume (left + right slope meeting at razor crest)
    for s_side in (-1.0, 1.0):
        def d_side(u: float, v: float, _s=s_side) -> tuple[float, float, float]:
            env = math.sin(max(0.02, v * 0.94 + 0.03) * math.pi) ** 0.65
            scallop = 1.0 + 0.12 * math.sin(v * 3.0 * math.pi) * (u ** 1.4)
            x = _s * 0.068 * ((1.0 - u) ** 1.35) * (0.4 + 0.6 * env)
            y = 0.34 + u * 0.64 * env * scallop
            z = -0.66 + v * 1.42 + u * 0.34
            return (x, y, z)

        g.add_grid(4, 12, d_side)

    # 3. Pair of swept lateral celestial winglet fins flaring symmetrically from flanks
    for side in (-1.0, 1.0):
        def lat_fin_pos(u: float, v: float, _s=side) -> tuple[float, float, float]:
            # u: root on flank (0) -> outer swept tip (1); v: leading edge (0) -> trailing edge (1)
            chord = (0.86 * (1.0 - 0.58 * u) + 0.18) * (0.7 + 0.3 * math.sin(u * math.pi))
            z_lead = -0.52 + 0.78 * (u ** 1.15)
            z = z_lead + v * chord
            x = _s * (0.36 + u * 0.72 * (1.0 - 0.14 * (v ** 1.5)))
            # Gentle graceful aerodynamic camber & dihedral lift
            y = -0.02 + 0.16 * (u ** 1.2) + 0.045 * math.sin(v * math.pi) * (1.0 - 0.5 * u)
            return (x, y, z)

        g.add_grid(8, 8, lat_fin_pos)

    return g


def _build_chain_link_spiked() -> ShellGeo:
    """Heavy beveled forged gothic iron chain link with central collar spikes."""
    g = ShellGeo()

    # 1. Heavy stadium/racetrack forged octagonal iron chain link in XZ plane (length along Z: -1.04..+1.04, width along X: -0.58..+0.58)
    # Parametric stadium spine with straight side rails (z in [-0.46..+0.46]) and semi-circular ends (r_arc = 0.44)
    straight_half = 0.46
    r_arc = 0.44
    bar_r = 0.138

    def stadium_frame(u: float) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        # Returns (center_xyz, outward_normal_xz) smoothly around the full closed stadium loop u in [0, 1]
        s_len = 2.0 * straight_half
        a_len = math.pi * r_arc
        perim = 2.0 * s_len + 2.0 * a_len
        d = (u % 1.0) * perim
        if d < s_len:
            # Right straight rail (+X, running -Z -> +Z)
            f = d / s_len
            return ((r_arc, 0.0, -straight_half + f * s_len), (1.0, 0.0, 0.0))
        d -= s_len
        if d < a_len:
            # Rear semicircle (+Z end, ang 0 -> pi)
            ang = (d / a_len) * math.pi
            return ((math.cos(ang) * r_arc, 0.0, straight_half + math.sin(ang) * r_arc), (math.cos(ang), 0.0, math.sin(ang)))
        d -= a_len
        if d < s_len:
            # Left straight rail (-X, running +Z -> -Z)
            f = d / s_len
            return ((-r_arc, 0.0, straight_half - f * s_len), (-1.0, 0.0, 0.0))
        d -= s_len
        # Front semicircle (-Z end, ang pi -> 2*pi)
        ang = math.pi + (d / a_len) * math.pi
        return ((math.cos(ang) * r_arc, 0.0, -straight_half + math.sin(ang) * r_arc), (math.cos(ang), 0.0, math.sin(ang)))

    def link_pos(u: float, v: float) -> tuple[float, float, float]:
        (cx, cy, cz), (nx, ny, nz) = stadium_frame(u)
        # Chamfered forged octagonal cross-section
        ang = v * TAU + math.pi / 8.0
        # Slight central waist swell for forged collar reinforcement near z=0
        collar_swell = 1.0 + 0.18 * math.exp(-((cz / 0.18) ** 2))
        r_loc = bar_r * collar_swell
        ca, sa = math.cos(ang) * r_loc, math.sin(ang) * r_loc
        return (cx + nx * ca, cy + sa, cz + nz * ca)

    g.add_grid(48, 8, link_pos)

    # 2. Central forged iron stud bridge clamping the two straight rails together at z = 0
    def stud_pos(u: float, v: float) -> tuple[float, float, float]:
        ang = u * TAU + math.pi / 8.0
        xx = -r_arc + v * (2.0 * r_arc)
        # Hourglass forged waist stud (wider at rail junctions, sculpted center collar band)
        rad = 0.115 * (1.18 - 0.25 * math.sin(v * math.pi) + 0.28 * math.exp(-(((v - 0.5) / 0.14) ** 2)))
        return (xx, math.sin(ang) * rad, math.cos(ang) * rad)

    g.add_grid(8, 10, stud_pos)

    # 3. 6 razor-sharp forged gothic pyramidal spikes radiating from the central collar & rail shoulders (crisp flat add_tri!)
    def add_spike(base_c: tuple[float, float, float], axis: tuple[float, float, float], length: float, b_rad: float) -> None:
        ax, ay, az = axis
        al = max(math.sqrt(ax * ax + ay * ay + az * az), 1e-6)
        ax, ay, az = ax / al, ay / al, az / al
        up = (0.0, 1.0, 0.0) if abs(ay) < 0.9 else (1.0, 0.0, 0.0)
        tx = ay * up[2] - az * up[1]
        ty = az * up[0] - ax * up[2]
        tz = ax * up[1] - ay * up[0]
        tl = max(math.sqrt(tx * tx + ty * ty + tz * tz), 1e-6)
        tx, ty, tz = tx / tl, ty / tl, tz / tl
        bx = ay * tz - az * ty
        by = az * tx - ax * tz
        bz = ax * ty - ay * tx
        tip = (base_c[0] + ax * length, base_c[1] + ay * length, base_c[2] + az * length)
        ring = []
        for i in range(4):
            a = i * (TAU / 4.0) + math.pi / 4.0
            ca, sa = math.cos(a) * b_rad, math.sin(a) * b_rad
            ring.append((base_c[0] + tx * ca + bx * sa, base_c[1] + ty * ca + by * sa, base_c[2] + tz * ca + bz * sa))
        for i in range(4):
            j = (i + 1) % 4
            g.add_tri(ring[i], ring[j], tip, (0.2, 0.0), (0.8, 0.0), (0.5, 1.0))

    # Left & Right outer rail spikes + Top & Bottom central collar spikes + diagonal guard spikes
    add_spike((r_arc + 0.12, 0.0, 0.0), (1.0, 0.0, 0.0), 0.34, 0.105)
    add_spike((-r_arc - 0.12, 0.0, 0.0), (-1.0, 0.0, 0.0), 0.34, 0.105)
    add_spike((0.0, 0.11, 0.0), (0.0, 1.0, 0.0), 0.28, 0.092)
    add_spike((0.0, -0.11, 0.0), (0.0, -1.0, 0.0), 0.28, 0.092)
    add_spike((r_arc + 0.10, 0.0, 0.32), (0.92, 0.0, 0.38), 0.24, 0.075)
    add_spike((-r_arc - 0.10, 0.0, -0.32), (-0.92, 0.0, -0.38), 0.24, 0.075)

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
    "crystal_spire_cluster": {"builder": _build_crystal_spire_cluster, "pivot": "base", "uvScrollAxis": "v"},
    "claw_rake_triple": {"builder": _build_claw_rake_triple, "pivot": "center", "uvScrollAxis": "u"},
    "wave_crest_curl": {"builder": _build_wave_crest_curl, "pivot": "base", "uvScrollAxis": "u"},
    "meteor_boulder": {"builder": _build_meteor_boulder, "pivot": "center", "uvScrollAxis": "none"},
    "tendril_whip": {"builder": _build_tendril_whip, "pivot": "base", "uvScrollAxis": "v"},
    "chain_link_helix": {"builder": _build_chain_link_helix, "pivot": "base", "uvScrollAxis": "v"},
    "portal_rift_tear": {"builder": _build_portal_rift_tear, "pivot": "center", "uvScrollAxis": "v"},
    "shield_hex_dome": {"builder": _build_shield_hex_dome, "pivot": "center", "uvScrollAxis": "v"},
    "wing_feather_fan": {"builder": _build_wing_feather_fan, "pivot": "base", "uvScrollAxis": "u"},
    "flame_lick_crown": {"builder": _build_flame_lick_crown, "pivot": "base", "uvScrollAxis": "v"},
    "slash_smear_ribbon": {"builder": _build_slash_smear_ribbon, "pivot": "center", "uvScrollAxis": "u"},
    "rift_curtain_tear": {"builder": _build_rift_curtain_tear, "pivot": "center", "uvScrollAxis": "v"},
    "ornate_incense_censer": {"builder": _build_ornate_incense_censer, "pivot": "base", "uvScrollAxis": "none"},
    "spiral_torsion_ribbons": {"builder": _build_spiral_torsion_ribbons, "pivot": "base", "uvScrollAxis": "u"},
    "water_bore_crest": {"builder": _build_water_bore_crest, "pivot": "base", "uvScrollAxis": "u"},
    "water_crescent_wave": {"builder": _build_water_crescent_wave, "pivot": "base", "uvScrollAxis": "u"},
    "water_splash_crown": {"builder": _build_water_splash_crown, "pivot": "base", "uvScrollAxis": "v"},
    "vortex_lance_helix": {"builder": _build_vortex_lance_helix, "pivot": "base", "uvScrollAxis": "u"},
    "crescent_slash_blade": {"builder": _build_crescent_slash_blade, "pivot": "center", "uvScrollAxis": "u"},
    "hex_aegis_buckler": {"builder": _build_hex_aegis_buckler, "pivot": "center", "uvScrollAxis": "none"},
    "lotus_petal_bloom": {"builder": _build_lotus_petal_bloom, "pivot": "base", "uvScrollAxis": "v"},
    "glacial_crystal_cluster": {"builder": _build_glacial_crystal_cluster, "pivot": "base", "uvScrollAxis": "v"},
    "origami_crane_folded": {"builder": _build_origami_crane_folded, "pivot": "center", "uvScrollAxis": "none"},
    "time_mirror_shards": {"builder": _build_time_mirror_shards, "pivot": "base", "uvScrollAxis": "none"},
    "cymatic_wave_lens": {"builder": _build_cymatic_wave_lens, "pivot": "center", "uvScrollAxis": "v"},
    "void_singularity_horizon": {"builder": _build_void_singularity_horizon, "pivot": "center", "uvScrollAxis": "u"},
    "marionette_crossbar_3d": {"builder": _build_marionette_crossbar_3d, "pivot": "center", "uvScrollAxis": "none"},
    "glitch_rift_shard": {"builder": _build_glitch_rift_shard, "pivot": "center", "uvScrollAxis": "v"},
    "abyssal_jelly_bell": {"builder": _build_abyssal_jelly_bell, "pivot": "center", "uvScrollAxis": "v"},
    "ferrofluid_spike_crown": {"builder": _build_ferrofluid_spike_crown, "pivot": "base", "uvScrollAxis": "none"},
    "cathedral_rose_window": {"builder": _build_cathedral_rose_window, "pivot": "center", "uvScrollAxis": "none"},
    "orrery_armillary_rings": {"builder": _build_orrery_armillary_rings, "pivot": "center", "uvScrollAxis": "u"},
    "kintsugi_vessel_shards": {"builder": _build_kintsugi_vessel_shards, "pivot": "base", "uvScrollAxis": "none"},
    "aurora_curtain_ribbon": {"builder": _build_aurora_curtain_ribbon, "pivot": "base", "uvScrollAxis": "u"},
    "clockwork_butterfly_wing": {"builder": _build_clockwork_butterfly_wing, "pivot": "center", "uvScrollAxis": "none"},
    "basalt_hex_pillars": {"builder": _build_basalt_hex_pillars, "pivot": "base", "uvScrollAxis": "v"},
    "mycelium_canopy_cluster": {"builder": _build_mycelium_canopy_cluster, "pivot": "base", "uvScrollAxis": "v"},
    "leviathan_dragon_head": {"builder": _build_leviathan_dragon_head, "pivot": "center", "uvScrollAxis": "none"},
    "leviathan_spine_seg": {"builder": _build_leviathan_spine_seg, "pivot": "center", "uvScrollAxis": "v"},
    "chain_link_spiked": {"builder": _build_chain_link_spiked, "pivot": "center", "uvScrollAxis": "none"},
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


def export_glb(geo: ShellGeo, name: str, glb_path: str) -> str:
    """Write a pure-Python glTF 2.0 binary (.glb) file with POSITION, NORMAL, TEXCOORD_0, indices."""
    os.makedirs(os.path.dirname(glb_path) or ".", exist_ok=True)
    data = geo.to_glb_bytes(name)
    with open(glb_path, "wb") as fh:
        fh.write(data)
    return glb_path


def export_fbx_via_blender(
    obj_path: str,
    fbx_path: str,
    blender_exe: str | None = None,
) -> tuple[bool, str]:
    """Convert a generated .obj shell to binary .fbx using headless Blender (optional)."""
    exe = find_blender(blender_exe)
    if not exe:
        return False, "blender executable not found"
    py_expr = (
        "import bpy; "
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


def export_fbx_batch_via_blender(
    pairs: list[tuple[str, str]],
    blender_exe: str,
) -> dict[str, tuple[bool, str]]:
    """Batch-convert multiple (obj_path, fbx_path) pairs to binary FBX in one headless Blender session."""
    if not pairs:
        return {}
    abs_pairs = [(os.path.abspath(o), os.path.abspath(f)) for o, f in pairs]
    py_expr = (
        "import bpy\n"
        f"pairs = {abs_pairs!r}\n"
        "for obj_p, fbx_p in pairs:\n"
        "    bpy.ops.wm.read_factory_settings(use_empty=True)\n"
        "    if hasattr(bpy.ops.wm, 'obj_import'):\n"
        "        bpy.ops.wm.obj_import(filepath=obj_p)\n"
        "    else:\n"
        "        bpy.ops.import_scene.obj(filepath=obj_p)\n"
        "    bpy.ops.export_scene.fbx(filepath=fbx_p, use_selection=False, path_mode='AUTO')\n"
    )
    res = subprocess.run(
        [blender_exe, "-b", "--factory-startup", "--python-exit-code", "2", "--python-expr", py_expr],
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    out: dict[str, tuple[bool, str]] = {}
    tail = " | ".join(ln.strip() for ln in (res.stdout + "\n" + res.stderr).splitlines() if ln.strip())[-300:]
    for obj_p, fbx_p in pairs:
        if res.returncode == 0 and os.path.isfile(fbx_p) and os.path.getsize(fbx_p) > 0:
            out[fbx_p] = (True, fbx_p)
        else:
            out[fbx_p] = (False, tail or f"blender exited with code {res.returncode}")
    return out


def export_fbx(
    geo: ShellGeo,
    name: str,
    fbx_path: str,
    use_blender: bool = False,
    blender_exe: str | None = None,
    obj_path: str | None = None,
) -> tuple[bool, str]:
    """Export a shell to .fbx (Blender binary FBX when use_blender=True and available, else ASCII FBX 7.4)."""
    os.makedirs(os.path.dirname(fbx_path) or ".", exist_ok=True)
    if use_blender:
        exe = find_blender(blender_exe)
        if exe and obj_path and os.path.isfile(obj_path):
            ok, info = export_fbx_via_blender(obj_path, fbx_path, blender_exe=exe)
            if ok:
                return True, fbx_path
    with open(fbx_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(geo.to_fbx_ascii(name))
    return True, fbx_path


def validate_glb(glb_path: str) -> list[str]:
    """Validate a glTF 2.0 binary (.glb) file header, chunks, attributes, and doubleSided flag."""
    problems: list[str] = []
    if not os.path.isfile(glb_path):
        return [f"missing .glb file {glb_path!r}"]
    data = open(glb_path, "rb").read()
    if len(data) < 20:
        return [f"{glb_path}: file too short ({len(data)} bytes)"]
    magic, version, total_len = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF":
        problems.append(f"{glb_path}: invalid GLB magic {magic!r}")
    if version != 2:
        problems.append(f"{glb_path}: unsupported glTF version {version}")
    if total_len != len(data):
        problems.append(f"{glb_path}: header length {total_len} != file size {len(data)}")
    if problems:
        return problems
    j_len, j_type = struct.unpack_from("<II", data, 12)
    if j_type != 0x4E4F534A:
        return [f"{glb_path}: first chunk is not JSON"]
    try:
        doc = json.loads(data[20 : 20 + j_len].decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        return [f"{glb_path}: invalid JSON chunk ({exc})"]
    b_off = 20 + j_len
    if b_off + 8 > len(data):
        return [f"{glb_path}: missing BIN chunk"]
    b_len, b_type = struct.unpack_from("<II", data, b_off)
    if b_type != 0x004E4942 or b_off + 8 + b_len > len(data):
        problems.append(f"{glb_path}: invalid BIN chunk")
    meshes = doc.get("meshes") or []
    if not meshes or not meshes[0].get("primitives"):
        problems.append(f"{glb_path}: missing mesh primitive")
    else:
        attrs = meshes[0]["primitives"][0].get("attributes") or {}
        for req in ("POSITION", "NORMAL", "TEXCOORD_0"):
            if req not in attrs:
                problems.append(f"{glb_path}: missing attribute {req}")
        if "indices" not in meshes[0]["primitives"][0]:
            problems.append(f"{glb_path}: missing primitive indices")
    mats = doc.get("materials") or []
    if not mats or not mats[0].get("doubleSided"):
        problems.append(f"{glb_path}: material doubleSided must be true")
    return problems


def validate_fbx(fbx_path: str) -> list[str]:
    """Validate an FBX file (binary Kaydara FBX 7.x or ASCII FBX 7.4)."""
    if not os.path.isfile(fbx_path):
        return [f"missing .fbx file {fbx_path!r}"]
    data = open(fbx_path, "rb").read()
    if len(data) < 27:
        return [f"{fbx_path}: file too short ({len(data)} bytes)"]
    if data.startswith(b"Kaydara FBX Binary  \x00"):
        return []
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return [f"{fbx_path}: unrecognized binary FBX header"]
    problems: list[str] = []
    if "; FBX 7.4" not in text:
        problems.append(f"{fbx_path}: missing ASCII FBX 7.4 header")
    for token in ("Geometry:", "Vertices:", "PolygonVertexIndex:"):
        if token not in text:
            problems.append(f"{fbx_path}: missing {token}")
    return problems


def _normalize_formats(formats: str | Iterable[str] | None) -> tuple[str, ...]:
    if formats is None:
        return ("obj",)
    if isinstance(formats, str):
        key = formats.strip().lower()
        if key == "all":
            return ("obj", "glb", "fbx")
        return (key,)
    out: list[str] = []
    for f in formats:
        k = str(f).strip().lower()
        if k == "all":
            for item in ("obj", "glb", "fbx"):
                if item not in out:
                    out.append(item)
        elif k not in out:
            out.append(k)
    return tuple(out) or ("obj",)


def build_shells(
    names: list[str] | None = None,
    out_dir: str = os.path.join("build", "vfxshells"),
    registry_path: str = os.path.join("assets", "effects", "_shells.json"),
    use_blender: bool = False,
    blender_exe: str | None = None,
    formats: str | Iterable[str] = ("obj",),
) -> dict[str, Any]:
    """Generate requested static VFX shells (.obj / .glb / .fbx) and update _shells.json."""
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

    fmt_set = _normalize_formats(formats)
    bad_fmt = [f for f in fmt_set if f not in ("obj", "glb", "fbx")]
    if bad_fmt:
        return {
            "schema": 1,
            "status": "fail",
            "summary": f"unknown format(s): {', '.join(bad_fmt)}",
            "next_action": "choose from: obj, glb, fbx, all",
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
    glb_exported: list[str] = []
    fbx_exported: list[str] = []
    warnings: list[str] = []

    want_obj = "obj" in fmt_set
    want_glb = "glb" in fmt_set
    want_fbx_explicit = "fbx" in fmt_set
    resolved_blender = find_blender(blender_exe) if use_blender else None
    if use_blender and not resolved_blender:
        warnings.append("blender not found; exported pure-Python shells only")

    geos: dict[str, ShellGeo] = {}
    blender_pairs: list[tuple[str, str, str]] = []  # (name, obj_path, fbx_path)

    for name in targets:
        spec = SHELL_DEFS[name]
        geo = spec["builder"]()
        geos[name] = geo

        prev_entry = existing.get(name) if isinstance(existing.get(name), dict) else {}
        prev_id = prev_entry.get("assetId", "") if isinstance(prev_entry.get("assetId"), str) else ""

        obj_path = os.path.join(out_dir, f"{name}.obj").replace("\\", "/")
        need_obj_disk = want_obj or (use_blender and resolved_blender is not None)
        if need_obj_disk:
            with open(obj_path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(geo.to_obj(name))

        file_field = obj_path if want_obj else str(prev_entry.get("file") or obj_path)
        entry: dict[str, Any] = {
            "name": name,
            "file": file_field,
            "assetId": prev_id,
            "tris": len(geo.tris),
            "verts": len(geo.verts),
            "native": list(geo.bounds()),
            "uvScrollAxis": spec["uvScrollAxis"],
            "doubleSided": True,
            "pivot": spec["pivot"],
        }
        if want_obj:
            entry["obj"] = obj_path
        elif isinstance(prev_entry.get("obj"), str):
            entry["obj"] = prev_entry["obj"]

        if want_glb:
            glb_path = os.path.join(out_dir, f"{name}.glb").replace("\\", "/")
            export_glb(geo, name, glb_path)
            entry["glb"] = glb_path
            glb_exported.append(glb_path)
        elif isinstance(prev_entry.get("glb"), str):
            entry["glb"] = prev_entry["glb"]

        if use_blender and resolved_blender:
            fbx_path = os.path.join(out_dir, f"{name}.fbx").replace("\\", "/")
            blender_pairs.append((name, obj_path, fbx_path))
        elif want_fbx_explicit:
            fbx_path = os.path.join(out_dir, f"{name}.fbx").replace("\\", "/")
            export_fbx(geo, name, fbx_path, use_blender=False)
            entry["fbx"] = fbx_path
            fbx_exported.append(fbx_path)
        elif isinstance(prev_entry.get("fbx"), str):
            entry["fbx"] = prev_entry["fbx"]

        shells_map[name] = entry
        built.append(entry)

    # Run Blender binary FBX export (single-shell uses export_fbx_via_blender, multi-shell batches in 1 process)
    if blender_pairs and resolved_blender:
        if len(blender_pairs) == 1:
            nm, op, fp = blender_pairs[0]
            ok_fbx, info = export_fbx_via_blender(op, fp, blender_exe=resolved_blender)
            if ok_fbx:
                shells_map[nm]["fbx"] = fp
                fbx_exported.append(fp)
            elif want_fbx_explicit:
                export_fbx(geos[nm], nm, fp, use_blender=False)
                shells_map[nm]["fbx"] = fp
                fbx_exported.append(fp)
                warnings.append(f"{nm}: blender fbx failed ({info}); fell back to ASCII FBX 7.4")
            else:
                warnings.append(f"{nm}: blender fbx export failed ({info})")
        else:
            batch_res = export_fbx_batch_via_blender([(op, fp) for _, op, fp in blender_pairs], resolved_blender)
            for nm, _op, fp in blender_pairs:
                ok_fbx, info = batch_res.get(fp, (False, "missing batch output"))
                if ok_fbx:
                    shells_map[nm]["fbx"] = fp
                    fbx_exported.append(fp)
                elif want_fbx_explicit:
                    export_fbx(geos[nm], nm, fp, use_blender=False)
                    shells_map[nm]["fbx"] = fp
                    fbx_exported.append(fp)
                    warnings.append(f"{nm}: blender fbx failed ({info}); fell back to ASCII FBX 7.4")
                else:
                    warnings.append(f"{nm}: blender fbx export failed ({info})")

    manifest = {
        "schema": 1,
        "_help": "Pre-baked static MeshPart VFX shell library (kit/vfx/shell_library.py). Upload each .fbx/.obj in Studio or via Open Cloud and set assetId.",
        "shells": shells_map,
    }
    tmp_reg = f"{registry_path}.tmp.{os.getpid()}"
    with open(tmp_reg, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, indent=2)
        fh.write("\n")
    os.replace(tmp_reg, registry_path)

    return {
        "schema": 1,
        "status": "pass",
        "summary": f"built {len(built)} static VFX shell(s) ({','.join(fmt_set)}) -> {registry_path}",
        "next_action": "none",
        "formats": list(fmt_set),
        "shells": built,
        "glb_exported": glb_exported,
        "fbx_exported": fbx_exported,
        "warnings": warnings,
    }


def generate_all(
    names: list[str] | None = None,
    out_dir: str = os.path.join("build", "shells"),
    registry_path: str = os.path.join("assets", "effects", "_shells.json"),
    formats: str | Iterable[str] = ("obj", "glb", "fbx"),
    use_blender: bool = False,
    blender_exe: str | None = None,
) -> dict[str, Any]:
    """Generate all canonical VFX shells across requested formats (default obj + glb + fbx) preserving assetIds."""
    return build_shells(
        names=names,
        out_dir=out_dir,
        registry_path=registry_path,
        use_blender=use_blender,
        blender_exe=blender_exe,
        formats=formats,
    )


def count_obj_degenerate_tris(obj_path: str, eps: float = 1e-8) -> int:
    """Parse an .obj file and count faces whose cross-product magnitude <= eps."""
    verts: list[tuple[float, float, float]] = []
    degen = 0
    with open(obj_path, encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("v "):
                parts = line.split()
                if len(parts) >= 4:
                    verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif line.startswith("f "):
                parts = line.split()[1:]
                if len(parts) < 3:
                    continue
                idxs = [int(p.split("/")[0]) - 1 for p in parts[:3]]
                ax, ay, az = verts[idxs[0]]
                bx, by, bz = verts[idxs[1]]
                cx, cy, cz = verts[idxs[2]]
                e1x, e1y, e1z = bx - ax, by - ay, bz - az
                e2x, e2y, e2z = cx - ax, cy - ay, cz - az
                nx = e1y * e2z - e1z * e2y
                ny = e1z * e2x - e1x * e2z
                nz = e1x * e2y - e1y * e2x
                if math.sqrt(nx * nx + ny * ny + nz * nz) <= eps:
                    degen += 1
    return degen


def verify_registry(registry_path: str = os.path.join("assets", "effects", "_shells.json")) -> dict[str, Any]:
    """Verify _shells.json contains all 25 canonical shells and valid non-degenerate .obj/.glb/.fbx geometry."""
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
    total_degen = 0
    for name in SHELL_DEFS:
        entry = shells.get(name)
        if not isinstance(entry, dict):
            problems.append(f"missing canonical shell '{name}'")
            continue
        obj_file = entry.get("obj") or entry.get("file", "")
        if not os.path.isfile(obj_file):
            problems.append(f"{name}: missing .obj file {obj_file!r}")
            continue
        if not entry.get("doubleSided"):
            problems.append(f"{name}: doubleSided must be true")
        if int(entry.get("tris", 0)) <= 0 or int(entry.get("tris", 0)) > 10000:
            problems.append(f"{name}: invalid tri count {entry.get('tris')}")
        degen = count_obj_degenerate_tris(obj_file)
        total_degen += degen
        if degen > 0:
            problems.append(f"{name}: {degen} degenerate zero-area triangle(s) in {obj_file!r}")
        if entry.get("glb"):
            problems.extend(validate_glb(entry["glb"]))
        if entry.get("fbx"):
            problems.extend(validate_fbx(entry["fbx"]))
        checked.append(entry)

    ok = len(problems) == 0
    return {
        "schema": 1,
        "status": "pass" if ok else "fail",
        "summary": f"verified {len(checked)}/{len(SHELL_DEFS)} static VFX shell(s) (degenerate_tris={total_degen})" if ok else "; ".join(problems),
        "next_action": "none" if ok else "python kit/vfx/shell_library.py build --format all --out build/shells",
        "degenerate_tris": total_degen,
        "problems": problems,
        "shells": checked,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="shell_library.py")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_build = sub.add_parser("build", help="Generate static VFX shell .obj/.glb/.fbx files and _shells.json")
    p_build.add_argument("--out", default=os.path.join("build", "vfxshells"))
    p_build.add_argument("--registry", default=os.path.join("assets", "effects", "_shells.json"))
    p_build.add_argument("--format", default="obj", choices=("obj", "glb", "fbx", "all"), help="Output mesh format(s)")
    p_build.add_argument("--blender", action="store_true", help="Export binary .fbx via headless Blender when available")
    p_build.add_argument("--blender-exe", default=None, help="Explicit path to Blender executable")
    p_build.add_argument("names", nargs="*")

    p_ver = sub.add_parser("verify", help="Verify _shells.json and generated shell geometry files")
    p_ver.add_argument("--registry", default=os.path.join("assets", "effects", "_shells.json"))

    ns = parser.parse_args(argv)
    if ns.cmd == "build":
        res = build_shells(
            ns.names,
            out_dir=ns.out,
            registry_path=ns.registry,
            use_blender=ns.blender,
            blender_exe=ns.blender_exe,
            formats=ns.format,
        )
    else:
        res = verify_registry(registry_path=ns.registry)
    print(json.dumps(res))
    return 0 if res["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
