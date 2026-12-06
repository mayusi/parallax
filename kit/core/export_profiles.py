"""Engine-agnostic declarative 3D export profiles for Parallax.

Supports Roblox, Godot 4, Unreal Engine 5, and Unity from a single neutral
asset pipeline:
  - Physical scale (studs / meters / centimeters) and mm_per_unit
  - Coordinate axes (up_axis, forward_axis)
  - Normal map green-channel convention (+Y OpenGL vs -Y DirectX)
  - ORM / PBR channel packing layout
  - Mesh triangle caps, LOD naming suffixes, collision naming rules, and formats

All image/channel utilities are pure-numpy and run locally on Tier 0-1 CPU PCs
with zero Blender or GPU dependencies.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import Any

import numpy as np


@dataclass(frozen=True)
class ExportProfile:
    """Declarative target-engine export contract."""

    name: str
    display_name: str
    unit_scale: str
    mm_per_unit: float
    up_axis: str
    forward_axis: str
    normal_y: str  # "+Y" (OpenGL) or "-Y" (DirectX)
    orm_packing: dict[str, str] | None  # e.g. {"R": "ao", "G": "roughness", "B": "metalness"} or None
    separate_pbr_maps: bool
    max_tris_per_mesh: int
    lod_suffixes: tuple[str, ...]
    collision_prefix: str
    collision_suffix: str
    collision_separator: str
    collision_zero_pad: int
    default_format: str  # "fbx" or "glb"
    supported_formats: tuple[str, ...]
    material_model: str
    notes: str = ""
    aliases: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        """Serialize profile to a JSON-safe dict."""
        data = asdict(self)
        data["lod_suffixes"] = list(self.lod_suffixes)
        data["supported_formats"] = list(self.supported_formats)
        data["aliases"] = list(self.aliases)
        return data


PROFILES: dict[str, ExportProfile] = {
    "roblox": ExportProfile(
        name="roblox",
        display_name="Roblox Studio",
        unit_scale="studs",
        mm_per_unit=280.0,
        up_axis="+Y",
        forward_axis="-Z",
        normal_y="+Y",
        orm_packing=None,
        separate_pbr_maps=True,
        max_tris_per_mesh=10_000,
        lod_suffixes=("_LOD0", "_LOD1", "_LOD2", "_LOD3"),
        collision_prefix="",
        collision_suffix="_Col",
        collision_separator="_",
        collision_zero_pad=2,
        default_format="fbx",
        supported_formats=("fbx", "glb"),
        material_model="SurfaceAppearance",
        notes="Roblox SurfaceAppearance uses separate ColorMap, NormalMap (+Y OpenGL), RoughnessMap, MetalnessMap.",
        aliases=("rbx", "roblox_studio"),
    ),
    "godot4": ExportProfile(
        name="godot4",
        display_name="Godot 4",
        unit_scale="meters",
        mm_per_unit=1000.0,
        up_axis="+Y",
        forward_axis="-Z",
        normal_y="+Y",
        orm_packing={"R": "ao", "G": "roughness", "B": "metalness"},
        separate_pbr_maps=False,
        max_tris_per_mesh=65_535,
        lod_suffixes=("_LOD0", "_LOD1", "_LOD2", "_LOD3"),
        collision_prefix="",
        collision_suffix="-col",
        collision_separator="",
        collision_zero_pad=0,
        default_format="glb",
        supported_formats=("glb", "gltf", "fbx"),
        material_model="StandardMaterial3D",
        notes="glTF 2.0 ORM channel packing (R=AO, G=Roughness, B=Metalness) and -col / -convcol import hints.",
        aliases=("godot", "godot_4"),
    ),
    "unreal5": ExportProfile(
        name="unreal5",
        display_name="Unreal Engine 5",
        unit_scale="cm",
        mm_per_unit=10.0,
        up_axis="+Z",
        forward_axis="+X",
        normal_y="-Y",
        orm_packing={"R": "ao", "G": "roughness", "B": "metalness"},
        separate_pbr_maps=False,
        max_tris_per_mesh=100_000,
        lod_suffixes=("_LOD0", "_LOD1", "_LOD2", "_LOD3"),
        collision_prefix="UCX_",
        collision_suffix="",
        collision_separator="_",
        collision_zero_pad=2,
        default_format="fbx",
        supported_formats=("fbx", "glb"),
        material_model="UnrealLitPBR",
        notes="DirectX normal maps (-Y green channel), centimeter units, UCX_<MeshName>_01 convex collision prefix.",
        aliases=("unreal", "ue5", "ue"),
    ),
    "unity": ExportProfile(
        name="unity",
        display_name="Unity (URP / HDRP)",
        unit_scale="meters",
        mm_per_unit=1000.0,
        up_axis="+Y",
        forward_axis="+Z",
        normal_y="+Y",
        orm_packing={"R": "metalness", "G": "ao", "B": "detail_mask", "A": "smoothness"},
        separate_pbr_maps=False,
        max_tris_per_mesh=65_535,
        lod_suffixes=("_LOD0", "_LOD1", "_LOD2", "_LOD3"),
        collision_prefix="",
        collision_suffix="_Col",
        collision_separator="_",
        collision_zero_pad=2,
        default_format="fbx",
        supported_formats=("fbx", "glb"),
        material_model="URP_Lit",
        notes="Meter units, OpenGL (+Y) normal maps, Metallic-Smoothness/MaskMap packing, _LOD0..3 LODGroup suffix.",
        aliases=("unity3d", "unity_urp", "unity_hdrp"),
    ),
}

_ALIAS_MAP: dict[str, str] = {}
for _key, _prof in PROFILES.items():
    _ALIAS_MAP[_key] = _key
    for _alias in _prof.aliases:
        _ALIAS_MAP[_alias.lower()] = _key


def list_profiles() -> list[str]:
    """Return sorted canonical profile names."""
    return sorted(PROFILES.keys())


def get_profile(name: str | ExportProfile | None = None) -> ExportProfile:
    """Look up an ExportProfile by canonical name or alias (default: ``'roblox'``)."""
    if isinstance(name, ExportProfile):
        return name
    if name is None or str(name).strip() == "":
        return PROFILES["roblox"]
    key = str(name).strip().lower()
    canonical = _ALIAS_MAP.get(key)
    if canonical is None:
        valid = ", ".join(list_profiles())
        raise KeyError(f"Unknown export profile {name!r}; expected one of: {valid}")
    return PROFILES[canonical]


def _normalize_y_sign(sign: str) -> str:
    s = str(sign).strip().upper()
    if s in ("+Y", "Y", "OPENGL", "GL"):
        return "+Y"
    if s in ("-Y", "DIRECTX", "DX"):
        return "-Y"
    raise ValueError(f"Expected normal_y '+Y' or '-Y', got {sign!r}")


def swizzle_normal_y(
    normal_rgb: np.ndarray,
    from_y: str = "+Y",
    to_y: str = "-Y",
) -> np.ndarray:
    """Convert tangent-space normal map between OpenGL (+Y) and DirectX (-Y).

    Accepts ``(H, W, 3)`` or ``(H, W, 4)`` arrays in either ``uint8`` ``[0, 255]``
    or floating-point ``[0.0, 1.0]`` range, returning a new array of the same
    shape and dtype. If ``from_y == to_y``, returns an unchanged copy.
    """
    arr = np.asarray(normal_rgb)
    if arr.ndim < 2 or arr.shape[-1] < 3:
        raise ValueError(f"normal_rgb must have last dimension >= 3, got shape {arr.shape}")
    src = _normalize_y_sign(from_y)
    dst = _normalize_y_sign(to_y)
    out = arr.copy()
    if src == dst:
        return out

    if np.issubdtype(arr.dtype, np.integer):
        info = np.iinfo(arr.dtype)
        max_val = int(info.max)
        out[..., 1] = (max_val - out[..., 1].astype(np.int64)).astype(arr.dtype)
    else:
        max_val = float(np.nanmax(arr[..., :3])) if arr.size else 1.0
        scale = 255.0 if max_val > 1.001 else 1.0
        out[..., 1] = np.clip(scale - out[..., 1], 0.0, scale).astype(arr.dtype)
    return out


def _as_channel_float(arr: np.ndarray | float | None, shape: tuple[int, int], default: float) -> np.ndarray:
    if arr is None:
        return np.full(shape, default, dtype=np.float32)
    if np.isscalar(arr):
        return np.full(shape, float(arr), dtype=np.float32)
    a = np.asarray(arr)
    if a.ndim == 3:
        a = a[..., 0]
    if a.shape != shape:
        raise ValueError(f"Channel shape {a.shape} does not match expected {shape}")
    if np.issubdtype(a.dtype, np.integer):
        max_val = float(np.iinfo(a.dtype).max)
        return np.clip(a.astype(np.float32) / max_val, 0.0, 1.0)
    f = a.astype(np.float32)
    if f.size and float(np.nanmax(f)) > 1.001:
        f = f / 255.0
    return np.clip(f, 0.0, 1.0)


def pack_orm_channels(
    ao: np.ndarray | float | None,
    roughness: np.ndarray | float | None,
    metalness: np.ndarray | float | None,
    *,
    profile: str | ExportProfile | None = None,
    as_uint8: bool = False,
) -> np.ndarray:
    """Pack ambient occlusion, roughness, and metalness into a single texture.

    Default (glTF 2.0 / Godot 4 / Unreal 5) channel layout is RGB:
      - ``R``: Ambient Occlusion (default 1.0)
      - ``G``: Roughness (default 0.5)
      - ``B``: Metalness (default 0.0)

    When ``profile="unity"``, packs Unity's 4-channel MaskMap (RGBA):
      - ``R``: Metalness
      - ``G``: Ambient Occlusion
      - ``B``: Detail Mask (1.0)
      - ``A``: Smoothness (``1.0 - roughness``)

    Returns float32 in ``[0.0, 1.0]`` (or uint8 in ``[0, 255]`` when ``as_uint8=True``).
    """
    shape: tuple[int, int] | None = None
    for src in (ao, roughness, metalness):
        if src is not None and not np.isscalar(src):
            a = np.asarray(src)
            if a.ndim not in (2, 3):
                raise ValueError(f"Expected 2D/3D image array, got shape {a.shape}")
            shape = (int(a.shape[0]), int(a.shape[1]))
            break
    if shape is None:
        shape = (1, 1)

    ao_c = _as_channel_float(ao, shape, 1.0)
    rough_c = _as_channel_float(roughness, shape, 0.5)
    metal_c = _as_channel_float(metalness, shape, 0.0)

    prof = get_profile(profile) if profile is not None else None
    mapping = (
        prof.orm_packing
        if (prof is not None and prof.orm_packing is not None)
        else {"R": "ao", "G": "roughness", "B": "metalness"}
    )

    sources = {
        "ao": ao_c,
        "roughness": rough_c,
        "smoothness": np.clip(1.0 - rough_c, 0.0, 1.0),
        "metalness": metal_c,
        "detail_mask": np.ones(shape, dtype=np.float32),
    }

    channels_order = ("R", "G", "B", "A") if "A" in mapping else ("R", "G", "B")
    stacked = np.stack(
        [sources[mapping[ch]] for ch in channels_order],
        axis=-1,
    ).astype(np.float32)

    if as_uint8:
        return np.clip(np.rint(stacked * 255.0), 0, 255).astype(np.uint8)
    return stacked


def _clean_base_name(base: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(base).strip()).strip("_")
    return cleaned or "Asset"


def format_lod_name(
    base: str,
    lod_idx: int,
    profile: str | ExportProfile = "roblox",
) -> str:
    """Format an engine-compliant LOD mesh name (e.g. ``Crate_LOD1``)."""
    prof = get_profile(profile)
    idx = int(lod_idx)
    if idx < 0:
        raise ValueError(f"lod_idx must be >= 0, got {lod_idx}")
    clean = _clean_base_name(base)
    if idx < len(prof.lod_suffixes):
        suffix = prof.lod_suffixes[idx]
    else:
        suffix = f"_LOD{idx}"
    return f"{clean}{suffix}"


def format_collision_name(
    base: str,
    hull_idx: int = 0,
    profile: str | ExportProfile = "roblox",
    *,
    single: bool = False,
) -> str:
    """Format an engine-compliant collision hull object name.

    Examples:
      - Unreal 5: ``UCX_Bracket_01`` (1-based two-digit index per UE FBX convention)
      - Godot 4:  ``Bracket-col`` (single) or ``Bracket_01-col`` (multi-hull)
      - Roblox / Unity: ``Bracket_Col`` (single) or ``Bracket_Col_01`` (multi-hull)
    """
    prof = get_profile(profile)
    idx = int(hull_idx)
    if idx < 0:
        raise ValueError(f"hull_idx must be >= 0, got {hull_idx}")
    clean = _clean_base_name(base)
    num_1based = idx + 1

    if prof.name == "unreal5":
        return f"{prof.collision_prefix}{clean}{prof.collision_separator}{num_1based:0{prof.collision_zero_pad}d}"
    if prof.name == "godot4":
        if single:
            return f"{clean}{prof.collision_suffix}"
        return f"{clean}_{num_1based:02d}{prof.collision_suffix}"
    # Roblox / Unity / generic suffix profiles
    if single:
        return f"{prof.collision_prefix}{clean}{prof.collision_suffix}"
    pad = max(prof.collision_zero_pad, 2)
    return f"{prof.collision_prefix}{clean}{prof.collision_suffix}{prof.collision_separator}{num_1based:0{pad}d}"


def scale_factor_between(
    from_profile: str | ExportProfile,
    to_profile: str | ExportProfile,
) -> float:
    """Return multiplicative scale factor converting vertex units from one profile to another."""
    src = get_profile(from_profile)
    dst = get_profile(to_profile)
    return float(src.mm_per_unit) / float(dst.mm_per_unit)
