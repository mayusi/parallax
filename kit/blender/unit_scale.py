"""Canonical physical unit-scale registry for Parallax 3D pipeline modules.

Parallax supports both Roblox-stud assets (280 mm/stud) and standard metric
assets (meters = 1000 mm, cm = 10 mm, mm = 1 mm) without hardcoded stud
assumptions. Every geometry, topology, LOD, cage-bake, and fidelity module
resolves physical millimeter tolerances through this module.
"""

from __future__ import annotations

UNIT_SCALES_MM: dict[str, float] = {
    "studs": 280.0,
    "stud": 280.0,
    "roblox": 280.0,
    "meters": 1000.0,
    "meter": 1000.0,
    "m": 1000.0,
    "cm": 10.0,
    "centimeters": 10.0,
    "mm": 1.0,
    "millimeters": 1.0,
    "inches": 25.4,
    "inch": 25.4,
    "in": 25.4,
}

DEFAULT_UNIT_SCALE = "studs"
DEFAULT_MM_PER_UNIT = UNIT_SCALES_MM[DEFAULT_UNIT_SCALE]


def resolve_mm_per_unit(
    unit_scale: str | float | int | None = None,
    mm_per_unit: float | None = None,
    default: str = DEFAULT_UNIT_SCALE,
) -> float:
    """Resolve millimeters per scene unit from explicit scale or name.

    Precedence:
    1. Explicit ``mm_per_unit`` if provided (> 0).
    2. Numeric ``unit_scale`` if int/float (> 0).
    3. Named ``unit_scale`` (``"studs"``, ``"meters"``, ``"cm"``, ``"mm"``, ...).
    4. Fallback to ``default`` (``"studs"`` = 280.0 mm/unit).
    """
    if mm_per_unit is not None:
        val = float(mm_per_unit)
        if val <= 0.0:
            raise ValueError(f"mm_per_unit must be positive, got {mm_per_unit!r}")
        return val
    if unit_scale is None:
        return UNIT_SCALES_MM[default]
    if isinstance(unit_scale, (int, float)):
        val = float(unit_scale)
        if val <= 0.0:
            raise ValueError(f"unit_scale must be positive, got {unit_scale!r}")
        return val
    key = str(unit_scale).strip().lower()
    if key not in UNIT_SCALES_MM:
        valid = ", ".join(sorted({"studs", "meters", "cm", "mm", "inches"}))
        raise ValueError(f"Unknown unit_scale {unit_scale!r}; expected one of: {valid}")
    return UNIT_SCALES_MM[key]


def mm_to_units(mm: float, unit_scale: str | float | None = None, mm_per_unit: float | None = None) -> float:
    """Convert a physical distance in millimeters to scene units."""
    scale = resolve_mm_per_unit(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    return float(mm) / scale


def units_to_mm(units: float, unit_scale: str | float | None = None, mm_per_unit: float | None = None) -> float:
    """Convert scene units to physical millimeters."""
    scale = resolve_mm_per_unit(unit_scale=unit_scale, mm_per_unit=mm_per_unit)
    return float(units) * scale


def detect_blender_unit_scale(scene=None) -> tuple[str, float]:
    """Infer ``(unit_name, mm_per_unit)`` from a Blender scene's unit_settings.

    Returns ``("studs", 280.0)`` if no scene is given or if the scene uses
    Parallax's default ``scale_length == 0.28`` Roblox stud convention.
    """
    if scene is None:
        return DEFAULT_UNIT_SCALE, DEFAULT_MM_PER_UNIT
    us = getattr(scene, "unit_settings", None)
    if us is None:
        return DEFAULT_UNIT_SCALE, DEFAULT_MM_PER_UNIT
    system = getattr(us, "system", "NONE")
    scale_len = float(getattr(us, "scale_length", 1.0) or 1.0)
    if abs(scale_len - 0.28) < 1e-3:
        return "studs", 280.0
    if system == "METRIC":
        mm = scale_len * 1000.0
        if abs(mm - 1000.0) < 1e-2:
            return "meters", 1000.0
        if abs(mm - 10.0) < 1e-2:
            return "cm", 10.0
        if abs(mm - 1.0) < 1e-2:
            return "mm", 1.0
        return "custom", mm
    return DEFAULT_UNIT_SCALE, DEFAULT_MM_PER_UNIT
