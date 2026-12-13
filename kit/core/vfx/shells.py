"""Engine-agnostic VFX static shell geometry and impact choreography planning."""

from __future__ import annotations

import os
import sys

_VFX_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "vfx"))
if _VFX_DIR not in sys.path:
    sys.path.insert(0, _VFX_DIR)

from impact_choreo import plan_impact, project_hit_to_screen, to_v3_layers, validate_choreography  # noqa: E402, F401
from shell_library import SHELL_DEFS, ShellGeo, build_shells, verify_registry  # noqa: E402, F401

__all__ = [
    "SHELL_DEFS",
    "ShellGeo",
    "build_shells",
    "plan_impact",
    "project_hit_to_screen",
    "to_v3_layers",
    "validate_choreography",
    "verify_registry",
]
