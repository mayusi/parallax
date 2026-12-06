"""Unity URP/HDRP scene & asset emitter for Parallax (Phase 7.3b).

Consumes ``kit/core/export_profiles.py`` (``unity`` profile):
  - Physical scale: meters (1000 mm/unit), ``+Y`` up, ``+Z`` forward
  - Normals: OpenGL ``+Y`` tangent space
  - Channel packing:
      - URP / Standard (default): **MetallicSmoothness** RGBA
        (``R=Metalness, G=0, B=0, A=1-Roughness``) + optional separate AO map
      - HDRP (``pipeline="hdrp"``): Unity **MaskMap** RGBA via
        ``export_profiles.pack_orm_channels(..., profile="unity")``
        (``R=Metalness, G=AO, B=1, A=1-Roughness``)
  - Collision naming: ``<Name>_Col`` (single) / ``<Name>_Col_01..N`` (multi-hull)
  - LOD naming: ``<Name>_LOD0..3``

Outputs:
  - ``<name>.fbx`` (meter-scaled FBX when inside Blender with ``export_fbx=True``)
  - Optional ``<name>.glb`` (when ``export_glb=True``)
  - ``textures/<name>_albedo.png``, ``textures/<name>_metallic_smoothness.png``,
    ``textures/<name>_normal.png`` (OpenGL ``+Y``), optional ``textures/<name>_ao.png``
  - ``<name>.mat`` (valid Unity YAML Material targeting URP Lit or HDRP Lit)
  - ``<name>.prefab`` (valid Unity YAML Prefab with ``LODGroup`` screen-relative
    transition heights + ``MeshCollider`` components)
  - Deterministic GUID ``<file>.meta`` sidecars for every exported asset file
"""

from __future__ import annotations

import hashlib
import os
import struct
import sys
import zlib
from typing import Any

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_KIT_DIR = os.path.dirname(_HERE)
_CORE_DIR = os.path.join(_KIT_DIR, "core")
if _CORE_DIR not in sys.path:
    sys.path.insert(0, _CORE_DIR)

import export_profiles  # noqa: E402

try:
    import bpy  # type: ignore
    from mathutils import Matrix  # type: ignore
except ImportError:  # pragma: no cover - pure Python mode
    bpy = None
    Matrix = None


DEFAULT_UNITY_LOD_HEIGHTS: tuple[float, ...] = (0.60, 0.30, 0.12, 0.03)
URP_LIT_SHADER_GUID = "933532a4fcc9baf4fa0491de14d08ed7"
HDRP_LIT_SHADER_GUID = "6e4ae4064600d784cac1e41a9e6f2e59"


# ---------------------------------------------------------------------------
# Pure-Python PNG I/O & Texture Helpers (zero PIL/GPU dependency)
# ---------------------------------------------------------------------------

def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _write_png_u8(path: str, img: np.ndarray) -> str:
    arr = np.asarray(img)
    if arr.dtype != np.uint8:
        f = arr.astype(np.float32)
        if f.size and float(np.nanmax(f)) <= 1.001:
            f = f * 255.0
        arr = np.clip(np.rint(f), 0, 255).astype(np.uint8)
    if arr.ndim == 2:
        h, w = arr.shape
        color_type = 0
        raw_rows = arr
    elif arr.ndim == 3 and arr.shape[2] == 3:
        h, w, _ = arr.shape
        color_type = 2
        raw_rows = arr.reshape(h, w * 3)
    elif arr.ndim == 3 and arr.shape[2] == 4:
        h, w, _ = arr.shape
        color_type = 6
        raw_rows = arr.reshape(h, w * 4)
    else:
        raise ValueError(f"Unsupported PNG array shape: {arr.shape}")

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    filtered = np.concatenate([np.zeros((h, 1), dtype=np.uint8), np.ascontiguousarray(raw_rows)], axis=1)
    compressed = zlib.compress(filtered.tobytes(), level=6)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, color_type, 0, 0, 0)
    payload = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", compressed) + _png_chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(payload)
    return os.path.abspath(path)


def _read_png_u8(path: str) -> np.ndarray:
    try:
        from PIL import Image  # type: ignore  # noqa: PLC0415

        with Image.open(path) as im:
            return np.asarray(im)
    except Exception:
        pass

    try:
        with open(path, "rb") as f:
            blob = f.read()
        if blob.startswith(b"\x89PNG\r\n\x1a\n"):
            pos = 8
            w = h = bit_depth = color_type = 0
            idat = bytearray()
            while pos + 8 <= len(blob):
                length = struct.unpack(">I", blob[pos : pos + 4])[0]
                ctype = blob[pos + 4 : pos + 8]
                cdata = blob[pos + 8 : pos + 8 + length]
                pos += 12 + length
                if ctype == b"IHDR":
                    w, h, bit_depth, color_type, _, _, _ = struct.unpack(">IIBBBBB", cdata)
                elif ctype == b"IDAT":
                    idat.extend(cdata)
                elif ctype == b"IEND":
                    break
            if bit_depth == 8 and color_type in (0, 2, 6):
                bpp = {0: 1, 2: 3, 6: 4}[color_type]
                raw = zlib.decompress(bytes(idat))
                stride = w * bpp
                out = np.zeros((h, stride), dtype=np.uint8)
                idx = 0
                for y in range(h):
                    flt = raw[idx]
                    idx += 1
                    row = np.frombuffer(raw[idx : idx + stride], dtype=np.uint8).astype(np.int32)
                    idx += stride
                    prev = out[y - 1].astype(np.int32) if y > 0 else np.zeros(stride, dtype=np.int32)
                    if flt == 0:
                        recon = row
                    elif flt == 1:
                        recon = row.copy()
                        for i in range(bpp, stride):
                            recon[i] = (recon[i] + recon[i - bpp]) & 0xFF
                    elif flt == 2:
                        recon = (row + prev) & 0xFF
                    elif flt == 3:
                        recon = row.copy()
                        for i in range(stride):
                            left = recon[i - bpp] if i >= bpp else 0
                            recon[i] = (recon[i] + ((left + prev[i]) >> 1)) & 0xFF
                    elif flt == 4:
                        recon = row.copy()
                        for i in range(stride):
                            a = recon[i - bpp] if i >= bpp else 0
                            b = prev[i]
                            c = prev[i - bpp] if i >= bpp else 0
                            p = a + b - c
                            pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                            pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                            recon[i] = (recon[i] + pr) & 0xFF
                    else:
                        raise ValueError(f"Unsupported PNG filter type {flt}")
                    out[y] = recon.astype(np.uint8)
                return out.reshape(h, w) if bpp == 1 else out.reshape(h, w, bpp)
    except Exception:
        if bpy is None:
            raise

    if bpy is not None:
        img = bpy.data.images.load(os.path.abspath(path), check_existing=False)
        try:
            w, h = int(img.size[0]), int(img.size[1])
            ch = int(img.channels)
            buf = np.empty(w * h * ch, dtype=np.float32)
            img.pixels.foreach_get(buf)
            arr = buf.reshape(h, w, ch)[::-1]
            return np.clip(np.rint(arr * 255.0), 0, 255).astype(np.uint8)
        finally:
            bpy.data.images.remove(img)
    raise ValueError(f"Unable to read image file: {path}")


def _resolve_texture_source(src: Any) -> np.ndarray | float | None:
    if src is None:
        return None
    if isinstance(src, (int, float, np.floating, np.integer)):
        return float(src)
    if isinstance(src, (str, os.PathLike)):
        return _read_png_u8(str(src))
    if bpy is not None and isinstance(src, bpy.types.Image):
        w, h = int(src.size[0]), int(src.size[1])
        ch = int(src.channels)
        buf = np.empty(w * h * ch, dtype=np.float32)
        src.pixels.foreach_get(buf)
        arr = buf.reshape(h, w, ch)[::-1]
        return np.clip(np.rint(arr * 255.0), 0, 255).astype(np.uint8)
    return np.asarray(src)


def _as_rgb_or_rgba_u8(arr: np.ndarray, *, force_rgb: bool = False) -> np.ndarray:
    a = np.asarray(arr)
    if a.dtype != np.uint8:
        f = a.astype(np.float32)
        if f.size and float(np.nanmax(f)) <= 1.001:
            f = f * 255.0
        a = np.clip(np.rint(f), 0, 255).astype(np.uint8)
    if a.ndim == 2:
        a = np.stack([a, a, a], axis=-1)
    if force_rgb and a.shape[-1] > 3:
        a = a[..., :3]
    return a


def _clean_name(name: str) -> str:
    return export_profiles._clean_base_name(name)


def _scale_factor_to_profile(source_unit_scale: str, target_profile: str | export_profiles.ExportProfile) -> float:
    """Resolve scale factor from a unit name ('meters', 'cm', 'studs') or profile name to ``target_profile``."""
    unit_to_profile = {
        "m": "godot4",
        "meter": "godot4",
        "meters": "godot4",
        "cm": "unreal5",
        "centimeter": "unreal5",
        "centimeters": "unreal5",
        "stud": "roblox",
        "studs": "roblox",
    }
    key = str(source_unit_scale or "meters").strip().lower()
    src_prof = unit_to_profile.get(key, source_unit_scale)
    return export_profiles.scale_factor_between(src_prof, target_profile)


# ---------------------------------------------------------------------------
# Unity Channel Packing & Deterministic GUID / YAML Generators
# ---------------------------------------------------------------------------

def deterministic_unity_guid(key: str) -> str:
    """Return a deterministic 32-char lowercase hex Unity GUID for ``key``."""
    norm = key.replace("\\", "/").strip()
    return hashlib.md5(f"parallax:unity:v1:{norm}".encode("utf-8")).hexdigest()


def pack_unity_metallic_smoothness(
    roughness: np.ndarray | float | None,
    metalness: np.ndarray | float | None,
    ao: np.ndarray | float | None = None,
    *,
    pipeline: str = "urp",
    as_uint8: bool = True,
) -> np.ndarray:
    """Pack Unity MetallicSmoothness (URP/Standard) or MaskMap (HDRP) RGBA texture.

    - ``pipeline="urp"`` (default, Standard & URP Lit ``_MetallicGlossMap``):
      ``R = Metalness``, ``G = 0``, ``B = 0``, ``A = 1 - Roughness`` (Smoothness).
    - ``pipeline="hdrp"`` (HDRP Lit ``_MaskMap``):
      ``R = Metalness``, ``G = AO``, ``B = 1`` (Detail Mask), ``A = 1 - Roughness``.
    """
    packed = export_profiles.pack_orm_channels(
        ao, roughness, metalness, profile="unity", as_uint8=False
    )
    if str(pipeline).strip().lower() != "hdrp":
        packed = packed.copy()
        packed[..., 1] = 0.0
        packed[..., 2] = 0.0
    if as_uint8:
        return np.clip(np.rint(packed * 255.0), 0, 255).astype(np.uint8)
    return packed.astype(np.float32)


def generate_unity_meta(
    file_rel_path: str,
    *,
    asset_type: str = "default",
    is_normal_map: bool = False,
    srgb: bool = True,
    scale_factor: float = 1.0,
) -> tuple[str, str]:
    """Generate a deterministic Unity ``.meta`` YAML sidecar returning ``(guid, yaml_text)``."""
    guid = deterministic_unity_guid(file_rel_path)
    kind = str(asset_type).strip().lower()
    if kind == "texture":
        tex_type = 1 if is_normal_map else 0
        srgb_int = 0 if is_normal_map else (1 if srgb else 0)
        text = (
            "fileFormatVersion: 2\n"
            f"guid: {guid}\n"
            "TextureImporter:\n"
            "  internalIDToNameTable: []\n"
            "  externalObjects: {}\n"
            "  serializedVersion: 12\n"
            "  mipmaps:\n"
            "    mipMapMode: 0\n"
            "    enableMipMap: 1\n"
            f"    sRGBTexture: {srgb_int}\n"
            "  textureType: " + str(tex_type) + "\n"
            "  textureShape: 1\n"
            "  alphaIsTransparency: 0\n"
            "  userData: parallax\n"
        )
    elif kind == "model":
        text = (
            "fileFormatVersion: 2\n"
            f"guid: {guid}\n"
            "ModelImporter:\n"
            "  serializedVersion: 21300\n"
            "  internalIDToNameTable: []\n"
            "  externalObjects: {}\n"
            "  meshes:\n"
            f"    globalScale: {float(scale_factor):.4g}\n"
            "    useFileScale: 1\n"
            "    importBlendShapes: 0\n"
            "    importNormals: 1\n"
            "    importTangents: 3\n"
            "  materials:\n"
            "    materialImportMode: 0\n"
            "  userData: parallax\n"
        )
    elif kind in ("material", "prefab"):
        text = (
            "fileFormatVersion: 2\n"
            f"guid: {guid}\n"
            "NativeFormatImporter:\n"
            "  externalObjects: {}\n"
            "  mainObjectFileID: 0\n"
            "  userData: parallax\n"
        )
    else:
        text = (
            "fileFormatVersion: 2\n"
            f"guid: {guid}\n"
            "DefaultImporter:\n"
            "  externalObjects: {}\n"
            "  userData: parallax\n"
        )
    return guid, text


def generate_unity_material(
    name: str,
    *,
    pipeline: str = "urp",
    albedo_guid: str | None = None,
    metallic_smoothness_guid: str | None = None,
    normal_guid: str | None = None,
    occlusion_guid: str | None = None,
    smoothness: float = 1.0,
    metallic: float = 1.0,
) -> str:
    """Generate a valid Unity YAML ``.mat`` Material targeting URP Lit or HDRP Lit."""
    clean = _clean_name(name)
    is_hdrp = str(pipeline).strip().lower() == "hdrp"
    shader_guid = HDRP_LIT_SHADER_GUID if is_hdrp else URP_LIT_SHADER_GUID
    shader_file_id = 4800000

    def _tex_ref(guid: str | None) -> str:
        if guid:
            return f"{{fileID: 2800000, guid: {guid}, type: 3}}"
        return "{fileID: 0}"

    keywords: list[str] = []
    if normal_guid:
        keywords.append("_NORMALMAP")
    if metallic_smoothness_guid:
        keywords.append("_MASKMAP" if is_hdrp else "_METALLICSPECGLOSSMAP")
    if occlusion_guid and not is_hdrp:
        keywords.append("_OCCLUSIONMAP")

    tex_entries = [
        ("_BaseMap", _tex_ref(albedo_guid)),
        ("_BumpMap", _tex_ref(normal_guid)),
        ("_MaskMap" if is_hdrp else "_MetallicGlossMap", _tex_ref(metallic_smoothness_guid)),
    ]
    if not is_hdrp:
        tex_entries.append(("_OcclusionMap", _tex_ref(occlusion_guid)))

    tex_block = "\n".join(
        f"    - {prop}:\n"
        f"        m_Texture: {ref}\n"
        f"        m_Scale: {{x: 1, y: 1}}\n"
        f"        m_Offset: {{x: 0, y: 0}}"
        for prop, ref in tex_entries
    )
    kw_line = " ".join(keywords)
    return (
        "%YAML 1.1\n"
        "%TAG !u! tag:unity3d.com,2011:\n"
        "--- !u!21 &2100000\n"
        "Material:\n"
        "  serializedVersion: 8\n"
        "  m_ObjectHideFlags: 0\n"
        f"  m_Name: {clean}\n"
        f"  m_Shader: {{fileID: {shader_file_id}, guid: {shader_guid}, type: 3}}\n"
        f"  m_ValidKeywords: [{', '.join(keywords)}]\n"
        f"  m_ShaderKeywords: {kw_line}\n"
        "  m_RenderQueue: 2000\n"
        "  m_SavedProperties:\n"
        "    serializedVersion: 3\n"
        "    m_TexEnvs:\n"
        f"{tex_block}\n"
        "    m_Floats:\n"
        "    - _BumpScale: 1\n"
        f"    - _Metallic: {float(metallic):.4g}\n"
        "    - _OcclusionStrength: 1\n"
        f"    - _Smoothness: {float(smoothness):.4g}\n"
        "    - _Surface: 0\n"
        "    m_Colors:\n"
        "    - _BaseColor: {r: 1, g: 1, b: 1, a: 1}\n"
    )


def generate_unity_prefab(
    name: str,
    *,
    model_guid: str,
    material_guid: str,
    lod_names: list[str] | None = None,
    lod_heights: list[float] | None = None,
    collision_names: list[str] | None = None,
) -> str:
    """Generate a valid Unity YAML ``.prefab`` with ``LODGroup`` + ``MeshCollider`` components."""
    clean = _clean_name(name)
    lods = list(lod_names) if lod_names else [export_profiles.format_lod_name(clean, 0, "unity")]
    cols = list(collision_names) if collision_names else []
    heights = list(lod_heights) if lod_heights else list(DEFAULT_UNITY_LOD_HEIGHTS)

    root_go_id = 100000
    root_tr_id = 400000
    lod_group_id = 2050000

    # Pre-allocate deterministic Unity YAML fileIDs for every child LOD and collision hull
    lod_records: list[dict[str, Any]] = []
    child_tr_ids: list[int] = []
    for i, lname in enumerate(lods):
        go_id = 100100 + i
        tr_id = 400100 + i
        mf_id = 3300100 + i
        mr_id = 2300100 + i
        mesh_file_id = 4300000 + i * 2
        h = heights[i] if i < len(heights) else round(max(0.01, 0.03 / (2 ** (i - len(heights) + 1))), 4)
        lod_records.append({
            "name": lname,
            "go_id": go_id,
            "tr_id": tr_id,
            "mf_id": mf_id,
            "mr_id": mr_id,
            "mesh_file_id": mesh_file_id,
            "height": float(h),
        })
        child_tr_ids.append(tr_id)

    col_records: list[dict[str, Any]] = []
    for i, cname in enumerate(cols):
        go_id = 100500 + i
        tr_id = 400500 + i
        mc_id = 6400500 + i
        mesh_file_id = 4300100 + i * 2
        col_records.append({
            "name": cname,
            "go_id": go_id,
            "tr_id": tr_id,
            "mc_id": mc_id,
            "mesh_file_id": mesh_file_id,
        })
        child_tr_ids.append(tr_id)

    docs: list[str] = ["%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:"]

    # Root GameObject
    docs.append(
        f"--- !u!1 &{root_go_id}\n"
        "GameObject:\n"
        "  serializedVersion: 6\n"
        "  m_Component:\n"
        f"  - component: {{fileID: {root_tr_id}}}\n"
        f"  - component: {{fileID: {lod_group_id}}}\n"
        "  m_Layer: 0\n"
        f"  m_Name: {clean}\n"
        "  m_IsActive: 1"
    )

    # Root Transform
    children_yaml = "\n".join(f"  - {{fileID: {cid}}}" for cid in child_tr_ids) if child_tr_ids else "  []"
    docs.append(
        f"--- !u!4 &{root_tr_id}\n"
        "Transform:\n"
        "  m_GameObject: {fileID: " + str(root_go_id) + "}\n"
        "  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}\n"
        "  m_LocalPosition: {x: 0, y: 0, z: 0}\n"
        "  m_LocalScale: {x: 1, y: 1, z: 1}\n"
        "  m_Children:\n"
        f"{children_yaml}\n"
        "  m_Father: {fileID: 0}"
    )

    # LODGroup component
    lod_yaml_items = []
    for rec in lod_records:
        lod_yaml_items.append(
            f"  - screenRelativeHeight: {rec['height']:.4g}\n"
            "    fadeTransitionWidth: 0.1\n"
            "    renderers:\n"
            f"    - renderer: {{fileID: {rec['mr_id']}}}"
        )
    docs.append(
        f"--- !u!205 &{lod_group_id}\n"
        "LODGroup:\n"
        f"  m_GameObject: {{fileID: {root_go_id}}}\n"
        "  m_LocalReferencePoint: {x: 0, y: 0, z: 0}\n"
        "  m_Size: 1\n"
        "  m_FadeMode: 1\n"
        "  m_AnimateCrossFading: 1\n"
        "  m_LODs:\n"
        + "\n".join(lod_yaml_items)
        + "\n  m_Enabled: 1"
    )

    # LOD child GameObjects + Transform + MeshFilter + MeshRenderer
    for rec in lod_records:
        docs.append(
            f"--- !u!1 &{rec['go_id']}\n"
            "GameObject:\n"
            "  serializedVersion: 6\n"
            "  m_Component:\n"
            f"  - component: {{fileID: {rec['tr_id']}}}\n"
            f"  - component: {{fileID: {rec['mf_id']}}}\n"
            f"  - component: {{fileID: {rec['mr_id']}}}\n"
            "  m_Layer: 0\n"
            f"  m_Name: {rec['name']}\n"
            "  m_IsActive: 1"
        )
        docs.append(
            f"--- !u!4 &{rec['tr_id']}\n"
            "Transform:\n"
            f"  m_GameObject: {{fileID: {rec['go_id']}}}\n"
            "  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}\n"
            "  m_LocalPosition: {x: 0, y: 0, z: 0}\n"
            "  m_LocalScale: {x: 1, y: 1, z: 1}\n"
            "  m_Children: []\n"
            f"  m_Father: {{fileID: {root_tr_id}}}"
        )
        docs.append(
            f"--- !u!33 &{rec['mf_id']}\n"
            "MeshFilter:\n"
            f"  m_GameObject: {{fileID: {rec['go_id']}}}\n"
            f"  m_Mesh: {{fileID: {rec['mesh_file_id']}, guid: {model_guid}, type: 3}}"
        )
        docs.append(
            f"--- !u!23 &{rec['mr_id']}\n"
            "MeshRenderer:\n"
            f"  m_GameObject: {{fileID: {rec['go_id']}}}\n"
            "  m_Enabled: 1\n"
            "  m_CastShadows: 1\n"
            "  m_ReceiveShadows: 1\n"
            "  m_Materials:\n"
            f"  - {{fileID: 2100000, guid: {material_guid}, type: 2}}"
        )

    # Collision hull child GameObjects + Transform + convex MeshCollider
    for rec in col_records:
        docs.append(
            f"--- !u!1 &{rec['go_id']}\n"
            "GameObject:\n"
            "  serializedVersion: 6\n"
            "  m_Component:\n"
            f"  - component: {{fileID: {rec['tr_id']}}}\n"
            f"  - component: {{fileID: {rec['mc_id']}}}\n"
            "  m_Layer: 0\n"
            f"  m_Name: {rec['name']}\n"
            "  m_IsActive: 1"
        )
        docs.append(
            f"--- !u!4 &{rec['tr_id']}\n"
            "Transform:\n"
            f"  m_GameObject: {{fileID: {rec['go_id']}}}\n"
            "  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}\n"
            "  m_LocalPosition: {x: 0, y: 0, z: 0}\n"
            "  m_LocalScale: {x: 1, y: 1, z: 1}\n"
            "  m_Children: []\n"
            f"  m_Father: {{fileID: {root_tr_id}}}"
        )
        docs.append(
            f"--- !u!64 &{rec['mc_id']}\n"
            "MeshCollider:\n"
            f"  m_GameObject: {{fileID: {rec['go_id']}}}\n"
            "  m_Enabled: 1\n"
            "  m_Convex: 1\n"
            "  m_CookingOptions: 30\n"
            f"  m_Mesh: {{fileID: {rec['mesh_file_id']}, guid: {model_guid}, type: 3}}"
        )

    return "\n".join(docs) + "\n"


# ---------------------------------------------------------------------------
# Blender Meter-Scaled FBX / GLB Exporter Helper
# ---------------------------------------------------------------------------

def _export_unity_meshes(
    clean_name: str,
    fbx_path: str | None,
    glb_path: str | None,
    lod_objs: list[Any],
    collision_objs: list[Any],
    *,
    source_unit_scale: str = "meters",
) -> tuple[list[str], list[str], float]:
    """Export meter-scaled LOD0..N + ``_Col`` collision hulls for Unity."""
    if bpy is None:
        raise RuntimeError("_export_unity_meshes requires Blender bpy")

    scale = _scale_factor_to_profile(source_unit_scale, "unity")
    scale_mat = Matrix.Scale(scale, 4)

    prev_sel = list(bpy.context.selected_objects)
    prev_act = bpy.context.view_layer.objects.active
    tmp_col = bpy.data.collections.new(f"_parallax_unity_export_{clean_name}")
    bpy.context.scene.collection.children.link(tmp_col)
    created_objs: list[Any] = []
    created_meshes: list[Any] = []

    lod_names: list[str] = []
    col_names: list[str] = []
    try:
        bpy.ops.object.select_all(action="DESELECT")

        for idx, src in enumerate(lod_objs):
            if src is None or getattr(src, "type", None) != "MESH":
                continue
            target_name = export_profiles.format_lod_name(clean_name, idx, "unity")
            dup_me = src.data.copy()
            dup_me.name = target_name
            dup = src.copy()
            dup.data = dup_me
            dup.name = target_name
            dup_me.transform(scale_mat @ src.matrix_world)
            dup.matrix_world = Matrix.Identity(4)
            tmp_col.objects.link(dup)
            dup.hide_viewport = False
            dup.hide_set(False)
            dup.select_set(True)
            created_objs.append(dup)
            created_meshes.append(dup_me)
            lod_names.append(target_name)

        is_single_col = len(collision_objs) == 1
        for idx, src in enumerate(collision_objs):
            if src is None or getattr(src, "type", None) != "MESH":
                continue
            target_name = export_profiles.format_collision_name(
                clean_name, idx, "unity", single=is_single_col
            )
            dup_me = src.data.copy()
            dup_me.name = target_name
            dup = src.copy()
            dup.data = dup_me
            dup.name = target_name
            dup_me.transform(scale_mat @ src.matrix_world)
            dup.matrix_world = Matrix.Identity(4)
            tmp_col.objects.link(dup)
            dup.hide_viewport = False
            dup.hide_set(False)
            dup.select_set(True)
            created_objs.append(dup)
            created_meshes.append(dup_me)
            col_names.append(target_name)

        if created_objs:
            bpy.context.view_layer.objects.active = created_objs[0]
            bpy.context.view_layer.update()
            if fbx_path:
                os.makedirs(os.path.dirname(os.path.abspath(fbx_path)), exist_ok=True)
                bpy.ops.export_scene.fbx(
                    filepath=os.path.abspath(fbx_path),
                    use_selection=True,
                    global_scale=1.0,
                    apply_unit_scale=True,
                    apply_scale_options="FBX_SCALE_ALL",
                    axis_forward="Z",
                    axis_up="Y",
                    mesh_smooth_type="FACE",
                    use_mesh_modifiers=True,
                    add_leaf_bones=False,
                    bake_anim=False,
                )
            if glb_path:
                os.makedirs(os.path.dirname(os.path.abspath(glb_path)), exist_ok=True)
                bpy.ops.export_scene.gltf(
                    filepath=os.path.abspath(glb_path),
                    export_format="GLB",
                    use_selection=True,
                    export_yup=True,
                    export_apply=True,
                )
        return lod_names, col_names, scale
    finally:
        for obj in created_objs:
            bpy.data.objects.remove(obj, do_unlink=True)
        for me in created_meshes:
            bpy.data.meshes.remove(me)
        bpy.data.collections.remove(tmp_col)
        bpy.ops.object.select_all(action="DESELECT")
        for obj in prev_sel:
            try:
                obj.select_set(True)
            except ReferenceError:
                pass
        if prev_act is not None:
            try:
                bpy.context.view_layer.objects.active = prev_act
            except ReferenceError:
                pass


# ---------------------------------------------------------------------------
# Main Public Entry Point
# ---------------------------------------------------------------------------

def emit_unity_asset(
    name: str,
    mesh_objs: Any,
    out_dir: str,
    textures: dict[str, Any] | None = None,
    lod_objs: list[Any] | None = None,
    collision_objs: list[Any] | None = None,
    export_fbx: bool = True,
    *,
    export_glb: bool = False,
    source_unit_scale: str = "meters",
    source_normal_y: str = "+Y",
    pipeline: str = "urp",
    lod_heights: list[float] | None = None,
) -> dict[str, Any]:
    """Emit a complete Unity URP/HDRP asset bundle (FBX, MetallicSmoothness, ``.mat``, ``.prefab``, ``.meta``)."""
    prof = export_profiles.get_profile("unity")
    clean = _clean_name(name)
    abs_out = os.path.abspath(out_dir)
    tex_dir = os.path.join(abs_out, "textures")
    os.makedirs(tex_dir, exist_ok=True)

    if mesh_objs is None:
        base_objs: list[Any] = []
    elif isinstance(mesh_objs, (list, tuple)):
        base_objs = list(mesh_objs)
    else:
        base_objs = [mesh_objs]

    effective_lods = list(lod_objs) if lod_objs is not None else list(base_objs)
    if not effective_lods:
        effective_lods = [export_profiles.format_lod_name(clean, 0, prof)]
    effective_cols = list(collision_objs) if collision_objs is not None else []

    written_textures: dict[str, str] = {}
    meta_paths: dict[str, str] = {}
    guids: dict[str, str] = {}
    tex = dict(textures or {})

    def _write_meta(rel_path: str, **meta_kwargs: Any) -> str:
        guid, text = generate_unity_meta(rel_path, **meta_kwargs)
        mpath = os.path.join(abs_out, rel_path + ".meta")
        os.makedirs(os.path.dirname(mpath), exist_ok=True)
        with open(mpath, "w", encoding="utf-8") as mf:
            mf.write(text)
        meta_paths[rel_path] = mpath
        guids[rel_path] = guid
        return guid

    # 1. Textures: Albedo, OpenGL (+Y) Normal, MetallicSmoothness RGBA (R=Metal, G=0, B=0, A=1-Rough)
    albedo_guid: str | None = None
    normal_guid: str | None = None
    ms_guid: str | None = None
    ao_guid: str | None = None

    albedo_src = _resolve_texture_source(tex.get("albedo") if "albedo" in tex else tex.get("base_color"))
    if isinstance(albedo_src, np.ndarray):
        albedo_rel = f"textures/{clean}_albedo.png"
        albedo_abs = _write_png_u8(os.path.join(abs_out, albedo_rel), _as_rgb_or_rgba_u8(albedo_src))
        written_textures["albedo"] = albedo_abs
        albedo_guid = _write_meta(albedo_rel, asset_type="texture", is_normal_map=False, srgb=True)

    normal_src = _resolve_texture_source(tex.get("normal"))
    if isinstance(normal_src, np.ndarray):
        # Unity uses +Y OpenGL tangent normal maps natively
        normal_gl = export_profiles.swizzle_normal_y(
            _as_rgb_or_rgba_u8(normal_src, force_rgb=True),
            from_y=source_normal_y,
            to_y=prof.normal_y,
        )
        normal_rel = f"textures/{clean}_normal.png"
        normal_abs = _write_png_u8(os.path.join(abs_out, normal_rel), normal_gl)
        written_textures["normal"] = normal_abs
        normal_guid = _write_meta(normal_rel, asset_type="texture", is_normal_map=True, srgb=False)

    ao_src = _resolve_texture_source(tex.get("ao"))
    rough_src = _resolve_texture_source(tex.get("roughness"))
    metal_src = _resolve_texture_source(tex.get("metalness") if "metalness" in tex else tex.get("metallic"))

    if any(x is not None for x in (rough_src, metal_src, ao_src)):
        ms_u8 = pack_unity_metallic_smoothness(
            rough_src, metal_src, ao_src, pipeline=pipeline, as_uint8=True
        )
        ms_rel = f"textures/{clean}_metallic_smoothness.png"
        ms_abs = _write_png_u8(os.path.join(abs_out, ms_rel), ms_u8)
        written_textures["metallic_smoothness"] = ms_abs
        ms_guid = _write_meta(ms_rel, asset_type="texture", is_normal_map=False, srgb=False)

    if isinstance(ao_src, np.ndarray) and str(pipeline).strip().lower() != "hdrp":
        ao_arr = ao_src[..., 0] if ao_src.ndim == 3 else ao_src
        ao_u8 = _as_rgb_or_rgba_u8(ao_arr, force_rgb=True)
        ao_rel = f"textures/{clean}_ao.png"
        ao_abs = _write_png_u8(os.path.join(abs_out, ao_rel), ao_u8)
        written_textures["ao"] = ao_abs
        ao_guid = _write_meta(ao_rel, asset_type="texture", is_normal_map=False, srgb=False)

    # 2. Export meter-scaled FBX / GLB (when running inside Blender)
    scale_factor = _scale_factor_to_profile(source_unit_scale, prof)
    fbx_rel = f"{clean}.fbx" if export_fbx else None
    glb_rel = f"{clean}.glb" if export_glb else None
    fbx_path: str | None = None
    glb_path: str | None = None

    has_blender_meshes = bpy is not None and any(
        getattr(o, "type", None) == "MESH" for o in (effective_lods + effective_cols)
    )
    if (export_fbx or export_glb) and has_blender_meshes:
        fbx_target = os.path.join(abs_out, fbx_rel) if fbx_rel else None
        glb_target = os.path.join(abs_out, glb_rel) if glb_rel else None
        lod_names, col_names, scale_factor = _export_unity_meshes(
            clean,
            fbx_target,
            glb_target,
            effective_lods,
            effective_cols,
            source_unit_scale=source_unit_scale,
        )
        if fbx_target and os.path.isfile(fbx_target):
            fbx_path = fbx_target
        if glb_target and os.path.isfile(glb_target):
            glb_path = glb_target
    else:
        lod_names = [export_profiles.format_lod_name(clean, i, prof) for i in range(len(effective_lods))]
        is_single_col = len(effective_cols) == 1
        col_names = [
            export_profiles.format_collision_name(clean, i, prof, single=is_single_col)
            for i in range(len(effective_cols))
        ]

    model_rel = fbx_rel or glb_rel or f"{clean}.fbx"
    model_guid = _write_meta(model_rel, asset_type="model", scale_factor=1.0)
    if glb_rel and glb_rel != model_rel:
        _write_meta(glb_rel, asset_type="model", scale_factor=1.0)

    # 3. Write <name>.mat + <name>.mat.meta
    mat_rel = f"{clean}.mat"
    mat_path = os.path.join(abs_out, mat_rel)
    mat_text = generate_unity_material(
        clean,
        pipeline=pipeline,
        albedo_guid=albedo_guid,
        metallic_smoothness_guid=ms_guid,
        normal_guid=normal_guid,
        occlusion_guid=ao_guid,
        smoothness=1.0 if ms_guid else (1.0 - float(rough_src) if isinstance(rough_src, float) else 0.5),
        metallic=1.0 if ms_guid else (float(metal_src) if isinstance(metal_src, float) else 0.0),
    )
    with open(mat_path, "w", encoding="utf-8") as f:
        f.write(mat_text)
    mat_guid = _write_meta(mat_rel, asset_type="material")

    # 4. Write <name>.prefab + <name>.prefab.meta
    prefab_rel = f"{clean}.prefab"
    prefab_path = os.path.join(abs_out, prefab_rel)
    prefab_text = generate_unity_prefab(
        clean,
        model_guid=model_guid,
        material_guid=mat_guid,
        lod_names=lod_names,
        lod_heights=lod_heights,
        collision_names=col_names,
    )
    with open(prefab_path, "w", encoding="utf-8") as f:
        f.write(prefab_text)
    prefab_guid = _write_meta(prefab_rel, asset_type="prefab")

    return {
        "engine": "unity",
        "pipeline": str(pipeline).strip().lower(),
        "profile": prof.to_dict(),
        "name": clean,
        "out_dir": abs_out,
        "fbx_path": fbx_path,
        "glb_path": glb_path,
        "prefab_path": prefab_path,
        "material_path": mat_path,
        "meta_paths": meta_paths,
        "guids": guids,
        "model_guid": model_guid,
        "material_guid": mat_guid,
        "prefab_guid": prefab_guid,
        "textures": written_textures,
        "lod_names": lod_names,
        "collision_names": col_names,
        "normal_y": prof.normal_y,
        "channel_packing": (
            {"R": "metalness", "G": "ao", "B": "detail_mask", "A": "smoothness"}
            if str(pipeline).strip().lower() == "hdrp"
            else {"R": "metalness", "G": "zero", "B": "zero", "A": "smoothness"}
        ),
        "scale_factor": scale_factor,
        "ok": True,
    }
