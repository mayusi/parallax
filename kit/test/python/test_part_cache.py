"""Unit tests for kit/blender/part_cache.py (Phase 6.3).

Runs in both pure Python 3.11 (cache + mock Cycles backend tests) and headless
Blender 5.2 (live Cycles device auto-detect + mesh object hashing).
"""

import os
import sys
import tempfile
import unittest
from types import SimpleNamespace

import numpy as np

_KIT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_BLENDER_DIR = os.path.join(_KIT_DIR, "blender")
if _BLENDER_DIR not in sys.path:
    sys.path.insert(0, _BLENDER_DIR)

import part_cache as pc  # noqa: E402

try:
    import bpy  # type: ignore
except ImportError:
    bpy = None


class _FakeDevice:
    def __init__(self, name, dev_type, use=False):
        self.name = name
        self.type = dev_type
        self.use = use


class _FakeCyclesPrefs:
    def __init__(self, devices_by_type, fail_types=()):
        self._devices = devices_by_type
        self._fail = set(fail_types)
        self.compute_device_type = "NONE"

    def get_devices_for_type(self, backend):
        if backend in self._fail:
            raise RuntimeError(f"Backend {backend} init failed")
        return self._devices.get(backend, [])


def _fake_scene():
    return SimpleNamespace(
        render=SimpleNamespace(engine="BLENDER_EEVEE"),
        cycles=SimpleNamespace(
            device="CPU",
            use_auto_tile=False,
            tile_size=64,
            use_denoising=False,
            denoiser="OPENIMAGEDENOISE",
            denoising_use_gpu=False,
        ),
    )


class TestPartHashAndCache(unittest.TestCase):
    def test_part_hash_determinism_and_dirty_detection(self):
        verts = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], dtype=np.float64)
        faces = [[0, 1, 2], [0, 1, 3], [1, 2, 3], [0, 2, 3]]
        params = {"ratio": 0.5, "bevel_mm": 1.2}
        mats = [{"name": "Steel", "roughness": 0.25}]

        h1 = pc.compute_part_hash("Hub", verts, faces, params=params, materials=mats, stage="retopo")
        # Reordered dict keys + tiny 1e-10 float noise -> identical hash
        h2 = pc.compute_part_hash(
            "Hub",
            verts + 1e-10,
            faces,
            params={"bevel_mm": 1.2, "ratio": 0.5},
            materials=[{"roughness": 0.25, "name": "Steel"}],
            stage="retopo",
        )
        self.assertEqual(len(h1), 64)
        self.assertEqual(h1, h2)

        # Geometry change -> dirty hash
        verts_moved = verts.copy()
        verts_moved[1, 0] = 1.05
        h_geo = pc.compute_part_hash("Hub", verts_moved, faces, params=params, materials=mats, stage="retopo")
        self.assertNotEqual(h1, h_geo)

        # Param change -> dirty hash
        h_param = pc.compute_part_hash("Hub", verts, faces, params={"ratio": 0.4, "bevel_mm": 1.2}, materials=mats, stage="retopo")
        self.assertNotEqual(h1, h_param)

        # Material change -> dirty hash
        h_mat = pc.compute_part_hash("Hub", verts, faces, params=params, materials=[{"name": "Steel", "roughness": 0.5}], stage="retopo")
        self.assertNotEqual(h1, h_mat)

        # Stage change -> dirty hash
        h_stage = pc.compute_part_hash("Hub", verts, faces, params=params, materials=mats, stage="uv_pack")
        self.assertNotEqual(h1, h_stage)

    def test_part_cache_put_get_tamper_invalidate_stats(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = pc.PartCache(root=os.path.join(tmp, "parts"))
            src_art = os.path.join(tmp, "bake_normal.bin")
            with open(src_art, "wb") as fh:
                fh.write(b"fake-normal-map-bytes-12345")

            key = pc.compute_part_hash("Bolt", [[0, 0, 0]], [], params={"lod": 0})
            self.assertIsNone(cache.get(key))

            stored = cache.put(
                key,
                payload={"tris": 120, "uv_coverage": 0.86},
                part_name="Bolt",
                stage="bake",
                artifacts={"normal": src_art},
            )
            self.assertTrue(cache.has(key))
            self.assertTrue(os.path.isfile(stored["artifacts"]["normal"]))

            hit = cache.get(key)
            self.assertIsNotNone(hit)
            self.assertEqual(hit["payload"]["tris"], 120)
            self.assertEqual(hit["stage"], "bake")

            # Corrupt stored artifact -> checksum verification invalidates lookup cleanly
            with open(hit["artifacts"]["normal"], "wb") as fh:
                fh.write(b"tampered")
            self.assertIsNone(cache.get(key, verify_files=True))

            st = cache.stats()
            self.assertEqual(st["entries"], 1)
            self.assertEqual(st["hits"], 1)
            self.assertEqual(st["misses"], 2)
            self.assertGreater(st["bytes"], 0)

            self.assertTrue(cache.invalidate(key))
            self.assertFalse(cache.has(key))
            self.assertEqual(cache.stats()["entries"], 0)


class TestCyclesDeviceAutoDetect(unittest.TestCase):
    def test_gpu_priority_prefers_optix_over_cuda(self):
        sc = _fake_scene()
        prefs = _FakeCyclesPrefs({
            "OPTIX": [_FakeDevice("RTX 5070", "OPTIX"), _FakeDevice("i5 CPU", "CPU")],
            "CUDA": [_FakeDevice("RTX 5070", "CUDA"), _FakeDevice("i5 CPU", "CPU")],
        })
        info = pc.configure_cycles_device(sc, prefer_gpu=True, cycles_prefs=prefs)
        self.assertEqual(info["device"], "GPU")
        self.assertEqual(info["backend"], "OPTIX")
        self.assertTrue(info["gpu_available"])
        self.assertEqual(sc.cycles.device, "GPU")
        self.assertEqual(prefs.compute_device_type, "OPTIX")

    def test_falls_back_through_failed_backends_to_hip(self):
        sc = _fake_scene()
        prefs = _FakeCyclesPrefs(
            {"HIP": [_FakeDevice("Radeon RX", "HIP")]},
            fail_types=("OPTIX", "CUDA"),
        )
        info = pc.configure_cycles_device(sc, prefer_gpu=True, cycles_prefs=prefs)
        self.assertEqual(info["device"], "GPU")
        self.assertEqual(info["backend"], "HIP")

    def test_clean_cpu_fallback_on_low_tier_no_gpu_machine(self):
        sc = _fake_scene()
        prefs = _FakeCyclesPrefs({}, fail_types=("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL"))
        info = pc.configure_cycles_device(sc, prefer_gpu=True, cycles_prefs=prefs, low_tier_cpu_tile_size=128)
        self.assertEqual(info["device"], "CPU")
        self.assertEqual(info["backend"], "CPU")
        self.assertFalse(info["gpu_available"])
        self.assertEqual(sc.cycles.device, "CPU")
        self.assertEqual(sc.cycles.tile_size, 128)
        self.assertTrue(sc.cycles.use_denoising)

    def test_prefer_gpu_false_forces_cpu(self):
        sc = _fake_scene()
        prefs = _FakeCyclesPrefs({"OPTIX": [_FakeDevice("RTX 5070", "OPTIX")]})
        info = pc.configure_cycles_device(sc, prefer_gpu=False, cycles_prefs=prefs)
        self.assertEqual(info["device"], "CPU")
        self.assertEqual(info["fallback_reason"], "prefer_gpu_false")


@unittest.skipIf(bpy is None, "Blender bpy not available")
class TestBlenderPartCacheIntegration(unittest.TestCase):
    def test_live_blender_cycles_auto_detect_and_object_hash(self):
        sc = bpy.context.scene
        info_cpu = pc.configure_cycles_device(sc, prefer_gpu=False)
        self.assertEqual(info_cpu["device"], "CPU")
        self.assertEqual(sc.render.engine, "CYCLES")

        info_auto = pc.configure_cycles_device(sc, prefer_gpu=True)
        self.assertIn(info_auto["device"], ("GPU", "CPU"))
        self.assertEqual(sc.render.engine, "CYCLES")

        bpy.ops.mesh.primitive_cube_add(size=1.0)
        cube = bpy.context.active_object
        h1 = pc.compute_blender_object_hash(cube, params={"lod": 0})
        h2 = pc.compute_blender_object_hash(cube, params={"lod": 0})
        self.assertEqual(h1, h2)
        cube.data.vertices[0].co.x += 0.25
        h3 = pc.compute_blender_object_hash(cube, params={"lod": 0})
        self.assertNotEqual(h1, h3)


if __name__ == "__main__":
    if bpy is not None:
        res = unittest.main(argv=[sys.argv[0], "-v"], exit=False)
        sys.exit(0 if res.result.wasSuccessful() else 1)
    unittest.main()
