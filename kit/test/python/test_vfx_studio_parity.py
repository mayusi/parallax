"""Unit & integration tests for kit/vfx/studio_parity.py, kit/vfx/showcase.py, and player.js clean mode."""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
PLAYER_JS = os.path.join(ROOT, "kit", "vfx", "player", "player.js")
sys.path.insert(0, os.path.join(HERE, "..", "..", "vfx"))

import showcase as SC  # noqa: E402
import studio_parity as SP  # noqa: E402


def _save_frame(dirpath: str, name: str, arr: np.ndarray) -> None:
    os.makedirs(dirpath, exist_ok=True)
    Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).save(os.path.join(dirpath, name))


def _make_vfx_frame(h: int = 90, w: int = 160, peak: float = 190.0, tint: tuple[float, float, float] = (1.0, 0.72, 0.35)) -> np.ndarray:
    yy, xx = np.mgrid[0:h, 0:w]
    cy, cx = h / 2.0, w / 2.0
    dist = np.sqrt(((xx - cx) / 26.0) ** 2 + ((yy - cy) / 16.0) ** 2)
    glow = np.exp(-dist * dist)
    arr = np.zeros((h, w, 3), dtype=np.float64)
    arr[..., 0] = 16.0 + glow * peak * tint[0]
    arr[..., 1] = 18.0 + glow * peak * tint[1]
    arr[..., 2] = 24.0 + glow * peak * tint[2]
    return arr


class TestStudioParity(unittest.TestCase):
    def test_matched_multi_view_frames_pass_and_write_all_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            br_dir = os.path.join(tmp, "browser")
            st_dir = os.path.join(tmp, "studio")
            out_dir = os.path.join(tmp, "out")
            for view in ("hero", "side"):
                for idx in range(1, 6):
                    base = _make_vfx_frame(peak=140.0 + idx * 14.0)
                    _save_frame(br_dir, f"{view}_{idx:03d}.png", base)
                    _save_frame(st_dir, f"{view}_{idx:03d}.png", base * 0.97 + 2.0)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = SP.main([
                    "demo_spell",
                    "--browser", br_dir,
                    "--studio", st_dir,
                    "--views", "hero,side,front,top",
                    "--out", out_dir,
                    "--calibrate",
                    "--width", "480",
                    "--fps", "18",
                ])
            self.assertEqual(rc, 0)
            verdict = json.loads(buf.getvalue().strip().splitlines()[-1])
            self.assertEqual(verdict["status"], "pass", verdict)
            self.assertEqual(sorted(verdict["views"].keys()), ["hero", "side"])
            self.assertGreaterEqual(verdict["overall"]["mean_ssim"], 0.95)
            self.assertFalse(verdict["calibration"]["needed"])

            report_path = os.path.join(out_dir, "demo_spell_parity_report.json")
            diff_path = os.path.join(out_dir, "demo_spell_parity_diff_strip.png")
            gif_path = os.path.join(out_dir, "demo_spell_side_by_side.gif")
            self.assertTrue(os.path.isfile(report_path))
            self.assertTrue(os.path.isfile(diff_path))
            self.assertTrue(os.path.isfile(gif_path))

            saved = json.load(open(report_path, encoding="utf-8"))
            self.assertEqual(saved["status"], "pass")
            self.assertEqual(saved["overall"]["paired_frames"], 10)

            with Image.open(gif_path) as im:
                self.assertTrue(getattr(im, "is_animated", False))
                self.assertEqual(im.n_frames, 5)
                self.assertEqual(im.info.get("loop"), 0)

    def test_mismatched_overbright_browser_fails_and_suggests_calibration(self):
        with tempfile.TemporaryDirectory() as tmp:
            br_dir = os.path.join(tmp, "browser")
            st_dir = os.path.join(tmp, "studio")
            out_dir = os.path.join(tmp, "out")
            for idx in range(1, 5):
                st = _make_vfx_frame(peak=120.0)
                br = np.clip(st * 2.4 + 40.0, 0.0, 255.0)  # significantly brighter + highlight clipping
                _save_frame(br_dir, f"hero_{idx:03d}.png", br)
                _save_frame(st_dir, f"hero_{idx:03d}.png", st)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = SP.main([
                    "hot_spell",
                    "--browser", br_dir,
                    "--studio", st_dir,
                    "--views", "hero",
                    "--out", out_dir,
                    "--calibrate",
                    "--width", "480",
                ])
            self.assertEqual(rc, 1)
            verdict = json.loads(buf.getvalue().strip().splitlines()[-1])
            self.assertEqual(verdict["status"], "fail")
            cal = verdict["calibration"]
            self.assertTrue(cal["needed"])
            self.assertLess(cal["suggested"]["exposure"], cal["current"]["exposure"])
            self.assertLess(cal["suggested"]["bloom_strength"], cal["current"]["bloom_strength"])
            self.assertGreater(cal["suggested"]["bloom_threshold"], cal["current"]["bloom_threshold"])
            self.assertIn("tonemapping", cal["parity_spec_patch"])
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "hot_spell_parity_diff_strip.png")))
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "hot_spell_side_by_side.gif")))

    def test_underbright_browser_suggests_higher_exposure_and_bloom(self):
        with tempfile.TemporaryDirectory() as tmp:
            br_dir = os.path.join(tmp, "browser")
            st_dir = os.path.join(tmp, "studio")
            out_dir = os.path.join(tmp, "out")
            for idx in range(1, 4):
                st = _make_vfx_frame(peak=220.0)
                br = st * 0.45  # noticeably dimmer than Studio
                _save_frame(br_dir, f"hero_{idx:03d}.png", br)
                _save_frame(st_dir, f"hero_{idx:03d}.png", st)
            res = SP.run_studio_parity("dim_spell", br_dir, st_dir, views=["hero"], out_dir=out_dir, calibrate=True)
            self.assertEqual(res["status"], "fail")
            cal = res["calibration"]
            self.assertTrue(cal["needed"])
            self.assertGreater(cal["suggested"]["exposure"], cal["current"]["exposure"])
            self.assertGreater(cal["suggested"]["bloom_strength"], cal["current"]["bloom_strength"])

    def test_unpaired_directories_fail_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            br_dir = os.path.join(tmp, "br")
            st_dir = os.path.join(tmp, "st")
            out_dir = os.path.join(tmp, "out")
            os.makedirs(br_dir)
            os.makedirs(st_dir)
            res = SP.run_studio_parity("empty_fx", br_dir, st_dir, out_dir=out_dir)
            self.assertEqual(res["status"], "fail")
            self.assertEqual(res["overall"]["paired_frames"], 0)
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "empty_fx_parity_report.json")))


class TestShowcaseHelpersAndCleanMode(unittest.TestCase):
    def test_record_url_wires_clean_flag(self):
        url_default = SC.build_record_url("pulsar_star", ["hero", "side", "front", "top"], port=8111, fps=24, clean=False)
        self.assertIn("http://127.0.0.1:8111/lib/index.html?name=pulsar_star", url_default)
        self.assertIn("views=hero,side,front,top", url_default)
        self.assertNotIn("clean=1", url_default)

        url_clean = SC.build_record_url("pulsar_star", ["hero", "side"], port=8123, fps=24, clean=True)
        self.assertIn("&clean=1", url_clean)
        self.assertIn("fps=24", url_clean)

        url_day = SC.build_record_url("pulsar_star", ["hero"], port=8123, fps=24, clean=True, sky="day")
        self.assertIn("&sky=day&clean=1", url_day)

        url_stage = SC.build_record_url("parry_demo", ["hero"], port=8123, fps=24, clean=True, stage="duel")
        self.assertIn("&stage=duel&clean=1", url_stage)

    def test_build_play_bundle_bundles_fractures_seq_fields_points_and_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            eff_dir = os.path.join(tmp, "effects")
            play_dir = os.path.join(tmp, "play")
            build_root = os.path.join(tmp, "build")
            os.makedirs(os.path.join(eff_dir, "fractures"))
            os.makedirs(os.path.join(eff_dir, "seq"))
            os.makedirs(os.path.join(eff_dir, "meshes"))
            os.makedirs(os.path.join(eff_dir, "fields"))
            os.makedirs(os.path.join(eff_dir, "points"))
            os.makedirs(os.path.join(build_root, "meshes"))

            with open(os.path.join(eff_dir, "fractures", "slab_a.json"), "w", encoding="utf-8") as fh:
                json.dump({"size": [6, 6, 0.5], "pieces": [{"centre": [0, 0], "points": [[-1, -1], [1, -1], [0, 1]], "spin": [0, 0, 0], "delay": 0}]}, fh)
            with open(os.path.join(eff_dir, "seq", "cloth_cape.json"), "w", encoding="utf-8") as fh:
                json.dump({"cols": 2, "rows": 2, "frames": [[0.0] * 27]}, fh)
            with open(os.path.join(eff_dir, "meshes", "wave_seq.json"), "w", encoding="utf-8") as fh:
                json.dump({"cols": 2, "rows": 2, "frames": [[0.0] * 27]}, fh)
            with open(os.path.join(build_root, "meshes", "sand_dune.json"), "w", encoding="utf-8") as fh:
                json.dump({"cols": 2, "rows": 2, "frames": [[0.0] * 27]}, fh)
            with open(os.path.join(eff_dir, "fields", "vortex_f.json"), "w", encoding="utf-8") as fh:
                json.dump({"elements": [{"kind": "vortex", "center": [0, 2, 0], "axis": [0, 1, 0], "radius": 8, "speed": 10}]}, fh)
            with open(os.path.join(eff_dir, "points", "sigil_c.json"), "w", encoding="utf-8") as fh:
                json.dump({"points": [[0, 1, 0], [1, 1, 0], [0, 2, 0]]}, fh)

            preset = {
                "version": 3,
                "duration": 1.6,
                "booth": {"stage": "duel", "targetPos": [0, 0, -9.5], "sky": "day", "scene": "g2"},
                "layers": [
                    {"name": "deb", "kind": "debris", "pieces": "slab_a", "style": "yutapon"},
                    {"name": "cloth", "kind": "mesh", "shape": "seq", "params": {"seq": "cloth_cape"}},
                    {"name": "ms", "kind": "mesh", "shape": "seq", "params": {"seq": "wave_seq"}},
                    {"name": "sand", "kind": "mesh", "shape": "seq", "params": {"seq": "sand_dune"}},
                    {"name": "sw", "kind": "swarm", "field": {"name": "vortex_f"}, "cloud": {"name": "sigil_c"}},
                ],
            }
            out_path = SC.build_play_bundle(
                "demo_fx",
                preset,
                effects_dir=eff_dir,
                play_dir=play_dir,
                build_root=build_root,
                strict=True,
            )
            bundle = json.load(open(out_path, encoding="utf-8"))
            self.assertEqual(SC.find_missing_bundle_assets(bundle), [])
            self.assertIn("slab_a", bundle["fractures"])
            self.assertEqual(sorted(bundle["seq"].keys()), ["cloth_cape", "sand_dune", "wave_seq"])
            self.assertIn("vortex_f", bundle["fields"])
            self.assertIn("sigil_c", bundle["points"])
            self.assertEqual(bundle["sky"], "day")
            self.assertEqual(bundle["preset"]["booth"]["stage"], "duel")
            self.assertEqual(bundle["preset"]["booth"]["targetPos"], [0, 0, -9.5])
            self.assertIn("scene", bundle)
            self.assertIn("duel", bundle["views"])

            # Verify stage URL forwarding for every stage mode
            for stage_mode in ("combat", "duel", "colossal_scale"):
                self.assertIn(f"&stage={stage_mode}", SC.build_record_url("demo_fx", ["hero"], port=8123, fps=24, clean=True, stage=stage_mode))
            self.assertNotIn("&stage=", SC.build_record_url("demo_fx", ["hero"], port=8123, fps=24, clean=True, stage="clean"))

            # Verify strict mode catches missing referenced seq/fracture/field/points cleanly
            bad_preset = {
                "version": 3,
                "duration": 1.0,
                "layers": [
                    {"name": "m1", "kind": "mesh", "shape": "seq", "params": {"seq": "missing_seq"}},
                    {"name": "s1", "kind": "swarm", "field": {"name": "missing_field"}, "cloud": {"name": "missing_cloud"}},
                    {"name": "d1", "kind": "debris", "pieces": "missing_slab"},
                ],
            }
            with self.assertRaises(FileNotFoundError) as ctx:
                SC.build_play_bundle("bad_fx", bad_preset, effects_dir=eff_dir, play_dir=play_dir, build_root=build_root, strict=True)
            msg = str(ctx.exception)
            self.assertIn("seq/missing_seq.json", msg)
            self.assertIn("fields/missing_field.json", msg)
            self.assertIn("points/missing_cloud.json", msg)
            self.assertIn("fractures/missing_slab.json", msg)

    def test_build_night_vs_day_strip(self):
        with tempfile.TemporaryDirectory() as tmp:
            night_dir = os.path.join(tmp, "night_play")
            day_dir = os.path.join(tmp, "day_play")
            # Frame 2 (t=0.042s) is a bw_ink/invert impact flash; Frame 6 (t=0.208s) is the calm detonation peak.
            flash_arr = np.full((90, 160, 3), 236.0, dtype=np.float64)
            flash_arr[..., 2] = 248.0  # tinted pale silver-blue invert frame (below 248 clip on R/G!)
            for idx in range(1, 8):
                if idx == 2:
                    _save_frame(night_dir, f"hero_{idx:03d}.png", flash_arr)
                    _save_frame(day_dir, f"hero_{idx:03d}.png", flash_arr)
                else:
                    pk = 110.0 + (95.0 if idx == 6 else idx * 10.0)
                    _save_frame(night_dir, f"hero_{idx:03d}.png", _make_vfx_frame(peak=pk, tint=(0.4, 0.8, 1.0)))
                    day_arr = np.clip(_make_vfx_frame(peak=pk, tint=(1.0, 0.65, 0.25)) + 65.0, 0, 255)
                    _save_frame(day_dir, f"hero_{idx:03d}.png", day_arr)

            # Verify gif_showcase._energy_score skips tinted invert/bw_ink frames too
            import gif_showcase as GS  # noqa: E402
            self.assertEqual(GS._energy_score(Image.fromarray(flash_arr.astype(np.uint8))), -1.0)

            preset = {
                "duration": 0.5,
                "layers": [{"name": "bw", "kind": "impact", "impactMode": "bw_ink", "at": 0.04, "life": 0.04}],
            }
            out_png = os.path.join(tmp, "out", "demo_night_vs_day.png")
            res = SC.build_night_vs_day_strip(night_dir, day_dir, out_png, view="hero", width=960, preset_doc=preset, fps=24.0)
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["night_frame"], 6)
            self.assertEqual(res["day_frame"], 6)
            self.assertEqual(res["synced_frame"], 6)
            self.assertTrue(os.path.isfile(out_png))
            with Image.open(out_png) as im:
                self.assertGreaterEqual(im.size[0], 950)
                self.assertGreater(im.size[0], im.size[1] * 2)

    def test_pick_beat_timestamps_handles_dict_and_fallback(self):
        preset = {
            "duration": 3.4,
            "beats": {"collapse": 0.0, "pinch": 0.95, "detonation": 1.55, "afterglow": 2.45},
        }
        beats = SC.pick_beat_timestamps(preset)
        self.assertEqual(len(beats), 4)
        self.assertIn("COLLAPSE", beats[0][0])
        self.assertIn("DETONATION", beats[2][0])
        self.assertLess(beats[0][1], beats[1][1])
        self.assertLess(beats[1][1], beats[2][1])
        self.assertLess(beats[2][1], beats[3][1])

        fallback = SC.pick_beat_timestamps({"duration": 2.0})
        self.assertEqual(len(fallback), 4)

    def test_build_hero_beats_2x2_and_pack_banner(self):
        with tempfile.TemporaryDirectory() as tmp:
            booth_dir = os.path.join(tmp, "booth")
            frames_dir = os.path.join(booth_dir, "spell_a_play")
            for idx in range(1, 25):
                _save_frame(frames_dir, f"hero_{idx:03d}.png", _make_vfx_frame(peak=80.0 + idx * 6.0))
            beats_png = os.path.join(tmp, "out", "spell_a_hero_showcase_2x2.png")
            res = SC.build_hero_beats_2x2(
                frames_dir,
                {"duration": 1.0, "beats": {"b1": 0.0, "b2": 0.25, "b3": 0.55, "b4": 0.8}},
                beats_png,
                view="hero",
                fps=24.0,
                width=640,
            )
            self.assertTrue(res["ok"], res)
            self.assertTrue(os.path.isfile(beats_png))
            with Image.open(beats_png) as im:
                self.assertGreaterEqual(im.size[0], 630)

            # Pack banner from 4 presets
            for name, tint in (
                ("spell_a", (1.0, 0.8, 0.3)),
                ("spell_b", (0.7, 0.3, 1.0)),
                ("spell_c", (0.3, 0.85, 1.0)),
                ("spell_d", (1.0, 0.5, 0.2)),
            ):
                pdir = os.path.join(booth_dir, f"{name}_play")
                for idx in range(1, 4):
                    _save_frame(pdir, f"hero_{idx:03d}.png", _make_vfx_frame(peak=140.0 + idx * 20.0, tint=tint))

            banner_png = os.path.join(tmp, "out", "pack_banner_2x2.png")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = SC.main([
                    "--banner", "spell_a,spell_b,spell_c,spell_d",
                    "--out", os.path.join(tmp, "out"),
                    "--booth", booth_dir,
                ])
            self.assertEqual(rc, 0)
            verdict = json.loads(buf.getvalue().strip().splitlines()[-1])
            self.assertEqual(verdict["status"], "pass")
            self.assertTrue(os.path.isfile(banner_png))

    def test_player_js_clean_mode_and_forced_scale_literal_intact(self):
        src = open(PLAYER_JS, encoding="utf-8").read()
        self.assertIn('Q.clean === "1"', src)
        self.assertIn("hideMarkers", src)
        self.assertIn("if (!this.cleanMode)", src)
        self.assertIn("if (!day && !this.cleanMode) s.add(moon);", src)
        self.assertIn("forcedScale(p.viewAt(el.step ? at + age : t).pos.distanceTo(", src)


if __name__ == "__main__":
    unittest.main()
