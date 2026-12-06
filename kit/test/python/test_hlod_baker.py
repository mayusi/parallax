"""test_hlod_baker.py — Tests for per-cell HLOD proxy MeshPart merging, silhouette
preservation (tall spires/towers & sloped WedgePart roofs), PBR skyline atlases
(color/normal/roughness), <= 2048-stud cell span enforcement, and unified horizon rings.
"""

import importlib.util
import json
import math
import os
import struct
import tempfile
import unittest
import zlib

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
BAKER_PATH = os.path.join(HERE, "..", "..", "world", "hlod_baker.py")

_spec = importlib.util.spec_from_file_location("kit_world_hlod_baker_test", BAKER_PATH)
HB = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(HB)

I3 = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]


def _read_png_rgb(path):
    """Minimal PNG RGB reader for asserting written atlas dimensions & pixel content."""
    with open(path, "rb") as fh:
        data = fh.read()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos = 8
    w = h = 0
    idat = bytearray()
    while pos < len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        tag = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            w, h = struct.unpack(">II", chunk[:8])
        elif tag == b"IDAT":
            idat.extend(chunk)
        elif tag == b"IEND":
            break
    raw = zlib.decompress(bytes(idat))
    stride = 1 + w * 3
    rows = [np.frombuffer(raw[y * stride + 1 : (y + 1) * stride], dtype=np.uint8) for y in range(h)]
    return np.stack(rows, axis=0).reshape(h, w, 3)


class HlodBakerTests(unittest.TestCase):
    def test_dense_city_bakes_into_decimated_proxies_and_skyline_atlas(self):
        parts = []
        # Populate 4 spatial cells (256x256 each) with > 600 parts -> > 7200 source tris
        rng_colors = ([165, 145, 120], [110, 96, 86], [76, 84, 96], [190, 160, 120])
        for cell_x in (0, 1):
            for cell_z in (0, 1):
                bx = cell_x * 256.0 + 20.0
                bz = cell_z * 256.0 + 20.0
                for i in range(160):
                    ox = (i % 16) * 12.0
                    oz = (i // 16) * 18.0
                    h = 14.0 + (i % 5) * 6.0
                    parts.append({
                        "name": f"Block_{cell_x}_{cell_z}_{i}",
                        "class": "WedgePart" if i % 9 == 0 else "Part",
                        "pos": [bx + ox, h * 0.5, bz + oz],
                        "size": [6.0, h, 8.0],
                        "rot": I3,
                        "color": rng_colors[(cell_x + cell_z + i) % len(rng_colors)],
                    })
        # Tiny pebble below min_part_size and invisible marker should be excluded
        parts.append({"name": "Pebble", "pos": [10, 0.2, 10], "size": [0.5, 0.4, 0.5], "rot": I3})
        parts.append({"name": "Trigger", "pos": [10, 2, 10], "size": [20, 4, 20], "transparency": 1.0, "rot": I3})

        world = {"name": "DenseCity", "parts": parts}
        max_tris = 400
        with tempfile.TemporaryDirectory() as td:
            res = HB.bake_world_hlod(world, td, cell_size=256.0, max_tris=max_tris, atlas_size=256)
            m = res["manifest"]
            self.assertEqual(m["proxy_cells"], 4)
            self.assertEqual(m["horizon_quarters"], 0)
            self.assertEqual(m["source_parts"], 640)
            self.assertGreater(m["source_tris"], 6000)
            self.assertGreater(m["reduction_ratio"], 2.0)

            for key in ("atlas", "atlas_normal", "atlas_roughness"):
                path = m[key]
                self.assertTrue(os.path.isfile(path), key)
                with open(path, "rb") as fh:
                    self.assertEqual(fh.read(8), b"\x89PNG\r\n\x1a\n")
            self.assertEqual(m["atlases"]["color"], m["atlas"])
            self.assertEqual(m["atlases"]["normal"], m["atlas_normal"])
            self.assertEqual(m["atlases"]["roughness"], m["atlas_roughness"])

            for desc, proxy in zip(m["descriptors"], res["proxies"]):
                self.assertLessEqual(proxy["tri_count"], max_tris)
                self.assertGreater(proxy["tri_count"], 0)
                for axis in proxy["size"]:
                    self.assertLessEqual(axis, HB.MAX_MESH_SIDE)
                self.assertEqual(desc["ClassName"], "MeshPart")
                props = desc["Properties"]
                self.assertFalse(props["CanCollide"])
                self.assertFalse(props["CanQuery"])
                self.assertFalse(props["CanTouch"])
                self.assertFalse(props["CastShadow"])
                self.assertEqual(props["RenderFidelity"], "Performance")
                self.assertTrue(os.path.isfile(desc["obj"]))
                self.assertTrue(os.path.isfile(desc["meshJson"]))

                # Every UV stays cleanly inside its cell's allocated skyline atlas rectangle
                u0, v0, u1, v1 = proxy["uv_rect"]
                for u, v in proxy["uvs"]:
                    self.assertTrue(u0 <= u <= u1 and v0 <= v <= v1, (u, v, proxy["uv_rect"]))

            # Verify manifest written to disk cleanly
            with open(res["manifest_file"], encoding="utf-8") as fh:
                disk_m = json.load(fh)
            self.assertEqual(disk_m["proxy_cells"], 4)
            self.assertEqual(disk_m["atlas_normal"], m["atlas_normal"])
            self.assertEqual(disk_m["atlas_roughness"], m["atlas_roughness"])

    def test_spire_and_sloped_wedge_roof_silhouettes_survive_clustering(self):
        parts = []
        # 150 low buildings clustered heavily (max_tris=320 forces box clustering of base blocks)
        for i in range(150):
            ox = 16.0 + (i % 15) * 14.0
            oz = 16.0 + (i // 15) * 20.0
            h = 14.0 + (i % 3) * 4.0
            parts.append({
                "name": f"House_{i}",
                "class": "Part",
                "pos": [ox, h * 0.5, oz],
                "size": [10.0, h, 10.0],
                "rot": I3,
                "color": [140, 128, 114],
                "material": "Cobblestone",
            })

        # Add 6 prominent pitched WedgePart roofs atop houses
        for k in range(6):
            rx = 30.0 + k * 32.0
            parts.append({
                "name": f"GableRoof_{k}",
                "class": "WedgePart",
                "pos": [rx, 24.0, 50.0],
                "size": [12.0, 10.0, 12.0],
                "rot": I3,
                "color": [120, 62, 48],
                "material": "Slate",
            })

        # Add a prominent tall narrow cathedral spire right among the houses
        parts.append({
            "name": "CathedralSpire",
            "class": "Part",
            "pos": [120.0, 60.0, 120.0],
            "size": [6.0, 120.0, 6.0],
            "rot": I3,
            "color": [195, 190, 180],
            "material": "SmoothPlastic",
        })

        world = {"name": "SpireTown", "parts": parts}
        with tempfile.TemporaryDirectory() as td:
            res = HB.bake_world_hlod(world, td, cell_size=256.0, max_tris=320, atlas_size=128)
            self.assertEqual(len(res["proxies"]), 1)
            proxy = res["proxies"][0]
            self.assertLessEqual(proxy["tri_count"], 320)
            self.assertGreaterEqual(proxy["preserved_spires"], 1)
            self.assertGreaterEqual(proxy["preserved_wedges"], 6)

            # Reconstruct world-space vertices from centered proxy
            anchor = np.asarray(proxy["anchor"], dtype=np.float64)
            verts = np.asarray(proxy["verts"], dtype=np.float64) + anchor

            # 1) Spire peak height preserved (top at y = 120) and upper shaft remains narrow (not bloated into a voxel box)
            self.assertGreaterEqual(float(verts[:, 1].max()), 119.5)
            spire_top_verts = verts[verts[:, 1] > 80.0]
            self.assertGreater(len(spire_top_verts), 0)
            self.assertLessEqual(float(spire_top_verts[:, 0].max() - spire_top_verts[:, 0].min()), 6.5)
            self.assertLessEqual(float(spire_top_verts[:, 2].max() - spire_top_verts[:, 2].min()), 6.5)

            # 2) Sloped WedgePart roof faces exist (face normals neither strictly horizontal nor strictly vertical)
            sloped_tris = 0
            for a, b, c in proxy["tris"]:
                va, vb, vc = verts[a], verts[b], verts[c]
                n = np.cross(vb - va, vc - va)
                length = float(np.linalg.norm(n))
                if length > 1e-6:
                    ny = float(n[1] / length)
                    if 0.15 < ny < 0.95:
                        sloped_tris += 1
            # 6 preserved wedges x 2 sloped roof triangles each = 12 sloped triangles
            self.assertGreaterEqual(sloped_tris, 12)

    def test_normal_and_roughness_atlas_content_reflects_materials(self):
        # Cell (0,0): glossy glass/metal skyscrapers; Cell (1,0): rough stone/grass village
        parts = [
            {"name": "GlassA", "pos": [40, 20, 40], "size": [16, 40, 16], "rot": I3, "color": [120, 165, 210], "material": "Glass"},
            {"name": "MetalA", "pos": [80, 18, 60], "size": [14, 36, 14], "rot": I3, "color": [150, 160, 175], "material": "Metal"},
            {"name": "StoneB", "pos": [300, 10, 40], "size": [14, 20, 14], "rot": I3, "color": [130, 118, 104], "material": "Cobblestone"},
            {"name": "GrassB", "pos": [340, 8, 60], "size": [16, 16, 16], "rot": I3, "color": [92, 124, 78], "material": "Grass"},
        ]
        world = {"name": "PbrContrast", "parts": parts}
        with tempfile.TemporaryDirectory() as td:
            res = HB.bake_world_hlod(world, td, cell_size=256.0, max_tris=400, atlas_size=128)
            m = res["manifest"]
            color_img = _read_png_rgb(m["atlas"])
            normal_img = _read_png_rgb(m["atlas_normal"])
            rough_img = _read_png_rgb(m["atlas_roughness"])

            self.assertEqual(color_img.shape, (128, 128, 3))
            self.assertEqual(normal_img.shape, (128, 128, 3))
            self.assertEqual(rough_img.shape, (128, 128, 3))

            # Tangent-space normal map: Z (blue) predominantly +Z (> 200) and X/Y show facade relief variation
            self.assertGreater(float(normal_img[:, :, 2].mean()), 220.0)
            self.assertGreater(float(normal_img[:, :, 0].std()), 1.0)
            self.assertGreater(float(normal_img[:, :, 1].std()), 1.0)

            # Roughness atlas: glossy cell_0_0 tile must be darker (lower roughness) than rough cell_1_0 tile
            uv_rects = res["atlas"]["uv_rects"]
            def tile_mean(img, rect):
                u0, v0, u1, v1 = rect
                h, w = img.shape[:2]
                x0, x1 = int(round(u0 * w)), int(round(u1 * w))
                y0, y1 = int(round((1.0 - v1) * h)), int(round((1.0 - v0) * h))
                return float(img[y0:y1, x0:x1, 0].mean())

            r_glossy = tile_mean(rough_img, uv_rects["cell_0_0"])
            r_rough = tile_mean(rough_img, uv_rects["cell_1_0"])
            self.assertLess(r_glossy + 40.0, r_rough)

    def test_optional_horizon_spec_wraps_hlod_ring_into_same_manifest(self):
        parts = [
            {"name": "Keep", "pos": [40, 20, 40], "size": [20, 40, 20], "rot": I3, "color": [150, 140, 130]},
            {"name": "Hall", "pos": [300, 15, 40], "size": [24, 30, 18], "rot": I3, "color": [135, 125, 118]},
        ]
        world = {"name": "VistaRealm", "parts": parts}
        horizon_spec = {"radius": 1500, "count": 24, "height": [200, 480], "seed": 7, "color": [105, 118, 142]}

        with tempfile.TemporaryDirectory() as td:
            res = HB.bake_world_hlod(
                world,
                td,
                cell_size=256.0,
                max_tris=1200,
                atlas_size=256,
                horizon_spec=horizon_spec,
            )
            m = res["manifest"]
            self.assertEqual(m["proxy_cells"], 2)
            self.assertEqual(m["horizon_quarters"], 4)
            self.assertEqual(m["total_proxies"], 6)
            self.assertEqual(len(m["descriptors"]), 6)

            cell_descs = [d for d in m["descriptors"] if d["kind"] == "cell"]
            horizon_descs = [d for d in m["descriptors"] if d["kind"] == "horizon"]
            self.assertEqual(len(cell_descs), 2)
            self.assertEqual(len(horizon_descs), 4)
            self.assertEqual([d["quadrant"] for d in horizon_descs], [1, 2, 3, 4])

            horizon_proxies = [p for p in res["proxies"] if p["kind"] == "horizon"]
            self.assertEqual(len(horizon_proxies), 4)
            max_peak = 0.0
            for hd, hp in zip(horizon_descs, horizon_proxies):
                self.assertLessEqual(hp["tri_count"], HB.MAX_TRIS)
                self.assertGreater(hp["tri_count"], 100)
                for axis in hp["size"]:
                    self.assertLessEqual(axis, HB.MAX_MESH_SIDE)
                self.assertTrue(os.path.isfile(hd["obj"]))
                self.assertTrue(os.path.isfile(hd["meshJson"]))
                u0, v0, u1, v1 = hp["uv_rect"]
                for u, v in hp["uvs"]:
                    self.assertTrue(u0 <= u <= u1 and v0 <= v <= v1)
                max_peak = max(max_peak, hp["anchor"][1] + hp["bounds_hi"][1])
            self.assertGreater(max_peak, 250.0)
            self.assertLessEqual(max_peak, 480.0 + 1e-3)

            # Oversized horizon ring (> 2048 studs a quarter) is still rejected cleanly by hlod.ring
            with self.assertRaises(ValueError):
                HB.bake_world_hlod(world, td, horizon_spec=dict(horizon_spec, radius=1800))


if __name__ == "__main__":
    unittest.main()
