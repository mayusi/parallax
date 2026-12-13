"""Pure-Python unit tests for kit/blender/unit_scale.py."""

from __future__ import annotations

import os
import sys
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "blender"))

import unit_scale as US  # noqa: E402


class _MockUnitSettings:
    def __init__(self, system="METRIC", scale_length=1.0):
        self.system = system
        self.scale_length = scale_length


class _MockScene:
    def __init__(self, unit_settings=None):
        self.unit_settings = unit_settings


class TestUnitScale(unittest.TestCase):
    def test_named_unit_scales(self):
        self.assertEqual(US.resolve_mm_per_unit("studs"), 280.0)
        self.assertEqual(US.resolve_mm_per_unit("stud"), 280.0)
        self.assertEqual(US.resolve_mm_per_unit("roblox"), 280.0)
        self.assertEqual(US.resolve_mm_per_unit("meters"), 1000.0)
        self.assertEqual(US.resolve_mm_per_unit("meter"), 1000.0)
        self.assertEqual(US.resolve_mm_per_unit("m"), 1000.0)
        self.assertEqual(US.resolve_mm_per_unit("cm"), 10.0)
        self.assertEqual(US.resolve_mm_per_unit("centimeters"), 10.0)
        self.assertEqual(US.resolve_mm_per_unit("mm"), 1.0)
        self.assertEqual(US.resolve_mm_per_unit("millimeters"), 1.0)
        self.assertAlmostEqual(US.resolve_mm_per_unit("inches"), 25.4)
        self.assertAlmostEqual(US.resolve_mm_per_unit("  MeTeRs  "), 1000.0)

    def test_precedence_and_numeric_scale(self):
        self.assertEqual(US.resolve_mm_per_unit(), 280.0)
        self.assertEqual(US.resolve_mm_per_unit(unit_scale=500.0), 500.0)
        self.assertEqual(US.resolve_mm_per_unit(unit_scale="meters", mm_per_unit=250.0), 250.0)
        self.assertEqual(US.resolve_mm_per_unit(unit_scale=500.0, mm_per_unit=125.0), 125.0)
        self.assertEqual(US.resolve_mm_per_unit(None, None, default="meters"), 1000.0)

    def test_invalid_scales_raise(self):
        with self.assertRaises(ValueError):
            US.resolve_mm_per_unit("furlongs")
        with self.assertRaises(ValueError):
            US.resolve_mm_per_unit(0.0)
        with self.assertRaises(ValueError):
            US.resolve_mm_per_unit(-10.0)
        with self.assertRaises(ValueError):
            US.resolve_mm_per_unit(mm_per_unit=0.0)
        with self.assertRaises(ValueError):
            US.resolve_mm_per_unit(mm_per_unit=-280.0)

    def test_mm_units_roundtrip(self):
        for scale in ("studs", "meters", "cm", "mm", "inches", 420.0):
            for mm_val in (0.0, 0.5, 12.7, 280.0, 1500.0):
                u = US.mm_to_units(mm_val, unit_scale=scale)
                back = US.units_to_mm(u, unit_scale=scale)
                self.assertAlmostEqual(back, mm_val, places=7)

        self.assertAlmostEqual(US.mm_to_units(280.0, "studs"), 1.0, places=7)
        self.assertAlmostEqual(US.mm_to_units(1000.0, "meters"), 1.0, places=7)
        self.assertAlmostEqual(US.units_to_mm(1.0, "studs"), 280.0, places=7)
        self.assertAlmostEqual(US.units_to_mm(2.5, "meters"), 2500.0, places=7)
        self.assertAlmostEqual(US.mm_to_units(50.0, mm_per_unit=200.0), 0.25, places=7)

    def test_detect_blender_unit_scale(self):
        self.assertEqual(US.detect_blender_unit_scale(None), ("studs", 280.0))
        self.assertEqual(US.detect_blender_unit_scale(types.SimpleNamespace()), ("studs", 280.0))
        self.assertEqual(
            US.detect_blender_unit_scale(_MockScene(_MockUnitSettings("METRIC", 0.28))),
            ("studs", 280.0),
        )
        self.assertEqual(
            US.detect_blender_unit_scale(_MockScene(_MockUnitSettings("METRIC", 1.0))),
            ("meters", 1000.0),
        )
        self.assertEqual(
            US.detect_blender_unit_scale(_MockScene(_MockUnitSettings("METRIC", 0.01))),
            ("cm", 10.0),
        )
        self.assertEqual(
            US.detect_blender_unit_scale(_MockScene(_MockUnitSettings("METRIC", 0.001))),
            ("mm", 1.0),
        )
        self.assertEqual(
            US.detect_blender_unit_scale(_MockScene(_MockUnitSettings("METRIC", 0.5))),
            ("custom", 500.0),
        )
        self.assertEqual(
            US.detect_blender_unit_scale(_MockScene(_MockUnitSettings("NONE", 1.0))),
            ("studs", 280.0),
        )


if __name__ == "__main__":
    unittest.main()
