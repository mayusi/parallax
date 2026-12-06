"""Engine-agnostic VFX parity contract, tonemapping spec, and visual look evaluation."""

from __future__ import annotations

import os
import sys

_VFX_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "vfx"))
if _VFX_DIR not in sys.path:
    sys.path.insert(0, _VFX_DIR)

from look_gate import check_beat_clock, check_contrast, check_whiteout, evaluate as evaluate_look  # noqa: E402, F401
from parity_gate import compare_frames, compute_ssim, load_spec, validate_preset  # noqa: E402, F401

__all__ = [
    "check_beat_clock",
    "check_contrast",
    "check_whiteout",
    "compare_frames",
    "compute_ssim",
    "evaluate_look",
    "load_spec",
    "validate_preset",
]
