"""Unit tests for kit/vfx/look_gate.py visual look and beat-clock checks."""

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
sys.path.insert(0, os.path.join(HERE, "..", "..", "vfx"))
import capture  # noqa: E402
import dailies  # noqa: E402
import look_gate as LG  # noqa: E402
import methods as M  # noqa: E402


def _write_frame(dirpath: str, idx: int, arr: np.ndarray, view: str = "hero") -> None:
    os.makedirs(dirpath, exist_ok=True)
    Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).save(os.path.join(dirpath, f"{view}_{idx:03d}.png"))


def _contrasted_frame(peak: float = 225.0) -> np.ndarray:
    h, w = 90, 160
    yy, xx = np.mgrid[0:h, 0:w]
    dist = np.sqrt(((xx - 80.0) / 24.0) ** 2 + ((yy - 45.0) / 14.0) ** 2)
    core = np.exp(-dist * dist)
    arr = np.zeros((h, w, 3), dtype=np.float64)
    arr[..., 0] = 14.0 + core * peak
    arr[..., 1] = 16.0 + core * (peak * 0.65)
    arr[..., 2] = 24.0 + core * (peak * 0.25)
    return arr


class TestLookGate(unittest.TestCase):
    def test_clean_contrasted_effect_and_aligned_beat_clock_passes(self):
        preset = {
            "version": 3,
            "duration": 1.0,
            "hits": [0.25],
            "layers": [
                {"name": "slash", "kind": "mesh", "beat": "1", "at": 0.2, "life": 0.35},
                {"name": "flash", "kind": "impact", "beat": "1", "at": 0.24, "life": 0.06},
            ],
        }
        chart = {"beats": [{"beat": "1 - strike", "t": 0.2, "len": 0.3, "methods": ["mesh"]}]}
        with tempfile.TemporaryDirectory() as tmp:
            for idx in range(1, 13):
                t = (idx - 1) / 24.0
                if 0.24 <= t <= 0.29:  # 1-2f impact flash allowed
                    _write_frame(tmp, idx, np.full((90, 160, 3), 252.0))
                else:
                    _write_frame(tmp, idx, _contrasted_frame())
            res = LG.evaluate(preset, frames_dir=tmp, chart=chart, view="hero", fps=24.0)
            self.assertEqual(res["status"], "pass", res)

    def test_additive_whiteout_outside_impact_window_fails(self):
        preset = {"version": 3, "duration": 1.0, "layers": [{"name": "soup", "kind": "sprite", "at": 0.0, "life": 0.8}]}
        with tempfile.TemporaryDirectory() as tmp:
            for idx in range(1, 8):
                _write_frame(tmp, idx, np.full((90, 160, 3), 255.0))
            res = LG.evaluate(preset, frames_dir=tmp, view="hero", fps=24.0)
            self.assertEqual(res["status"], "fail", res)
            self.assertTrue(any("white-out" in p for p in res["problems"]), res["problems"])

    def test_low_contrast_flat_haze_fails(self):
        preset = {"version": 3, "duration": 1.0, "layers": [{"name": "haze", "kind": "sprite", "at": 0.0, "life": 0.5}]}
        with tempfile.TemporaryDirectory() as tmp:
            for idx in range(1, 6):
                _write_frame(tmp, idx, np.full((90, 160, 3), 120.0))
            res = LG.evaluate(preset, frames_dir=tmp, view="hero", fps=24.0)
            self.assertEqual(res["status"], "fail", res)
            self.assertTrue(any("low tonal contrast" in p for p in res["problems"]), res["problems"])

    def test_beat_clock_mismatch_fails(self):
        preset = {
            "version": 3,
            "duration": 2.0,
            "layers": [{"name": "late_slash", "kind": "mesh", "beat": "1", "at": 1.4, "life": 0.3}],
        }
        chart = {"beats": [{"beat": "1 - strike", "t": 0.1, "len": 0.25, "methods": ["mesh"]}]}
        res = LG.evaluate(preset, chart=chart)
        self.assertEqual(res["status"], "fail", res)
        self.assertTrue(any("outside beat clock" in p for p in res["problems"]), res["problems"])

    def test_saturation_burn_pastel_washout_fails(self):
        # Pastel washout: below #FFFFFF clip threshold (250) so anti_whiteout passes,
        # yet high luma (>= 0.80) + collapsed chroma (<= 0.22) over >25% of active effect bbox.
        preset = {"version": 3, "duration": 1.0, "layers": [{"name": "pastel_blob", "kind": "mesh", "at": 0.0, "life": 0.6}]}
        frame = np.full((90, 160, 3), 16.0, dtype=np.float64)
        frame[20:70, 40:120, 0] = 244.0
        frame[20:70, 40:120, 1] = 224.0
        frame[20:70, 40:120, 2] = 218.0
        res = LG.evaluate(preset, frame_arrays=[(0.1, frame), (0.15, frame)])
        self.assertEqual(res["status"], "fail", res)
        checks = {c["name"]: c for c in res["checks"]}
        self.assertTrue(checks["anti_whiteout"]["ok"], checks)
        self.assertFalse(checks["saturation_burn"]["ok"], checks)
        self.assertGreater(checks["saturation_burn"]["max_washout_frac"], 0.25)
        self.assertTrue(any("saturation-burn" in p for p in res["problems"]), res["problems"])

    def test_saturated_bright_effect_passes_saturation_burn(self):
        preset = {"version": 3, "duration": 1.0, "layers": [{"name": "gold_slash", "kind": "mesh", "at": 0.0, "life": 0.5}]}
        frame = np.full((90, 160, 3), 14.0, dtype=np.float64)
        frame[22:68, 45:115, 0] = 248.0
        frame[22:68, 45:115, 1] = 175.0
        frame[22:68, 45:115, 2] = 32.0
        res = LG.evaluate(preset, frame_arrays=[(0.1, frame), (0.2, frame)])
        self.assertEqual(res["status"], "pass", res)
        checks = {c["name"]: c for c in res["checks"]}
        self.assertTrue(checks["saturation_burn"]["ok"], checks)
        self.assertEqual(checks["saturation_burn"]["max_washout_frac"], 0.0)

    def test_capture_session_finish_wires_look_gate_and_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            sess = capture.Session("demo_play", tmp, (0, 0, 0, 0), 24)
            sess.metrics = {"views": {"hero": {"peak": {"t": 0.1, "mean": 45.0}}}}
            for idx in range(1, 5):
                buf = io.BytesIO()
                Image.fromarray(np.clip(_contrasted_frame(), 0, 255).astype(np.uint8)).save(buf, format="PNG")
                sess.frame_png("hero", idx, (idx - 1) / 24.0, buf.getvalue(), ext="png")
            sheets = sess.finish()
            self.assertEqual(len(sheets), 1)
            self.assertIn("look_gate", sheets[0])
            self.assertEqual(sheets[0]["look_gate"]["status"], "pass", sheets[0]["look_gate"])
            self.assertEqual(sess.look_gate["hero"]["status"], "pass")
            metrics_path = os.path.join(tmp, "demo_play.metrics.json")
            self.assertTrue(os.path.isfile(metrics_path))
            saved = json.load(open(metrics_path, encoding="utf-8"))
            self.assertEqual(saved["look_gate"]["hero"]["status"], "pass")
            self.assertEqual(saved["views"]["hero"]["look_gate"]["status"], "pass")

    def test_dailies_finish_records_look_gate_and_preserves_look_suffix(self):
        with tempfile.TemporaryDirectory() as tmp:
            lg_res = LG.evaluate({"version": 3, "duration": 1.0, "layers": []}, frame_arrays=[(0.1, _contrasted_frame())])
            beat_row = {
                "beat": "0 strike",
                "index": 0,
                "key": True,
                "files": ["beat0_page.png", "beat0_01.png"],
                "scene": None,
                "ours": {"timing": {"hit": 2}, "says": "peaks cleanly"},
                "differences": [],
                "notes": [],
            }
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = dailies.finish("demo", tmp, [beat_row], 640, look_gate_result=lg_res)
            self.assertEqual(code, 0)
            payload = json.loads(buf.getvalue().strip().splitlines()[-1])
            self.assertEqual(payload["look_gate"]["status"], "pass")
            self.assertIn("look gate: all checks passed", payload["summary"])
            self.assertTrue(payload["summary"].endswith("LOOK: " + tmp.replace(os.sep, "/") + "/"))
            stored = json.load(open(os.path.join(tmp, "dailies.json"), encoding="utf-8"))
            self.assertEqual(stored["look_gate"]["status"], "pass")

    def test_methods_gate_beat_clock_overlap_integration(self):
        _, by = M.load()
        chart = {
            "schema": 1,
            "duration": 2.0,
            "beats": [
                {"beat": "1 strike", "t": 0.3, "len": 0.4, "methods": ["mesh"]},
            ],
        }
        words = {"1": "1 strike"}

        class _Empty:
            def get(self, _k):
                return None

        # Explicit numeric at/life completely disjoint from [0.3, 0.7] -> flagged
        disjoint = {"layers": [{"name": "late_mesh", "kind": "mesh", "beat": 1, "at": 1.2, "life": 0.3}]}
        probs_bad, _ = M.gate(by, chart, words, disjoint, None, _Empty(), ".", "s")
        self.assertTrue(any("outside that beat clock window" in p for p in probs_bad), probs_bad)

        # Explicit numeric at/life overlapping [0.3, 0.7] -> passes
        aligned = {"layers": [{"name": "on_time_mesh", "kind": "mesh", "beat": 1, "at": 0.35, "life": 0.4}]}
        probs_ok, _ = M.gate(by, chart, words, aligned, None, _Empty(), ".", "s")
        self.assertEqual(probs_ok, [], probs_ok)

        # Layer without explicit numeric at/life -> passes (preserves legacy tests)
        untimed = {"layers": [{"name": "untimed_mesh", "kind": "mesh", "beat": 1}]}
        probs_untimed, _ = M.gate(by, chart, words, untimed, None, _Empty(), ".", "s")
        self.assertEqual(probs_untimed, [], probs_untimed)

    def test_daylight_sky_baseline_does_not_false_positive_but_still_catches_washout(self):
        # Simulate a bright daylight sky horizon (luma >= 0.85, low chroma) covering >30% of the frame.
        day_empty = np.full((90, 160, 3), 150.0, dtype=np.float64)
        day_empty[:36, :, :] = [215.0, 230.0, 245.0]  # bright pale sky horizon (>35% of image)
        day_empty[65:, :, :] = [180.0, 162.0, 130.0]  # sandy arena floor

        # Clean high-contrast dark-ink & crimson slash over daylight sky -> MUST PASS
        day_clean = day_empty.copy()
        day_clean[25:70, 50:110, :] = [18.0, 12.0, 22.0]  # dark ink core
        day_clean[34:58, 60:100, :] = [235.0, 28.0, 56.0]  # vivid saturated crimson

        preset_day = {
            "version": 3,
            "duration": 1.0,
            "booth": {"sky": "day"},
            "layers": [{"name": "slash", "kind": "mesh", "at": 0.1, "life": 0.5}],
        }
        res_ok = LG.evaluate(preset_day, frame_arrays=[(0.0, day_empty), (0.3, day_clean), (1.0, day_empty)])
        checks_ok = {c["name"]: c for c in res_ok["checks"]}
        self.assertTrue(checks_ok["saturation_burn"]["ok"], res_ok)
        self.assertTrue(checks_ok["anti_whiteout"]["ok"], res_ok)
        self.assertEqual(res_ok["status"], "pass", res_ok)

        # Blown-out pastel blob painted over daylight sky -> MUST STILL FAIL saturation_burn
        day_washed = day_empty.copy()
        day_washed[25:75, 45:115, :] = [242.0, 226.0, 220.0]
        res_bad = LG.evaluate(preset_day, frame_arrays=[(0.0, day_empty), (0.3, day_washed), (1.0, day_empty)])
        checks_bad = {c["name"]: c for c in res_bad["checks"]}
        self.assertFalse(checks_bad["saturation_burn"]["ok"], res_bad)
        self.assertGreater(checks_bad["saturation_burn"]["max_washout_frac"], 0.25)

    def test_hitstop_bw_ink_impact_mode_window_alignment(self):
        preset = {
            "version": 3,
            "duration": 2.0,
            "hits": [1.0],
            "hitstop": [{"at": 1.0, "hold": 0.085, "span": 0.08}],
            "layers": [
                {"name": "ink_freeze", "kind": "impact", "impactMode": "bw_ink", "at": 1.0, "life": 0.08},
                {"name": "slash", "kind": "mesh", "at": 0.9, "life": 0.6},
            ],
        }
        bw_frame = np.full((90, 160, 3), 8.0, dtype=np.float64)
        bw_frame[20:70, 40:120, :] = 244.0  # stark monochrome ink-silhouette highlight
        calm = _contrasted_frame()

        # 3 consecutive frames inside the 0.085s hitstop hold -> PASS
        seq_ok = [
            (0.90, calm),
            (1.00, bw_frame),
            (1.04, bw_frame),
            (1.08, bw_frame),
            (1.25, calm),
        ]
        res_ok = LG.evaluate(preset, frame_arrays=seq_ok, fps=24.0)
        self.assertEqual(res_ok["status"], "pass", res_ok)

        # 6 consecutive frames -> STILL FAIL (exceeds hitstop cap)
        seq_too_long = [(0.90, calm)] + [(1.00 + i * (1.0 / 24.0), bw_frame) for i in range(6)] + [(1.40, calm)]
        res_fail = LG.evaluate(preset, frame_arrays=seq_too_long, fps=24.0)
        self.assertEqual(res_fail["status"], "fail", res_fail)
        self.assertTrue(any("saturation-burn" in p for p in res_fail["problems"]), res_fail["problems"])

    def test_daylight_bw_ink_freeze_exempt_from_value_contrast_p95_p10(self):
        # On sky=day, a 2f bw_ink freeze snaps >92% bright sky to uniform white (p95-p10 == 0),
        # while calm action frames keep strong tonal contrast -> check_contrast must exempt the bw_ink freeze.
        day_empty = np.full((90, 160, 3), 150.0, dtype=np.float64)
        day_empty[:36, :, :] = [215.0, 230.0, 245.0]
        day_action = day_empty.copy()
        day_action[20:75, 45:115, :] = [16.0, 14.0, 24.0]
        day_action[35:60, 60:100, :] = [240.0, 64.0, 24.0]
        day_bw_freeze = np.full((90, 160, 3), 245.0, dtype=np.float64)
        day_bw_freeze[38:52, 70:90, :] = 6.0  # <5% pitch-black silhouette so p10 and p95 both land in 245

        preset = {
            "version": 3,
            "duration": 1.5,
            "booth": {"sky": "day"},
            "hits": [0.5],
            "hitstop": [{"at": 0.5, "hold": 0.08, "span": 0.08}],
            "layers": [
                {"name": "bw", "kind": "impact", "impactMode": "bw_ink", "at": 0.5, "life": 0.08},
                {"name": "strike", "kind": "mesh", "at": 0.4, "life": 0.6},
            ],
        }
        res = LG.evaluate(
            preset,
            frame_arrays=[(0.0, day_empty), (0.45, day_action), (0.50, day_bw_freeze), (0.54, day_bw_freeze), (0.75, day_action)],
            fps=24.0,
        )
        self.assertEqual(res["status"], "pass", res)

    def test_micro_scale_tier_daylight_contrast_and_slash_split_exemption(self):
        day_empty = np.full((90, 160, 3), 150.0, dtype=np.float64)
        day_empty[:36, :, :] = [215.0, 230.0, 245.0]
        # Crisp micro parry spark in daylight: p95-p10 ~ 0.24 (between 0.20 micro min and 0.28 large min)
        day_micro = day_empty.copy()
        day_micro[38:56, 70:96, :] = [45.0, 38.0, 28.0]
        day_micro[42:52, 76:90, :] = [248.0, 195.0, 52.0]
        cut_frame = np.full((90, 160, 3), 245.0, dtype=np.float64)
        cut_frame[40:50, 74:86, :] = 10.0

        preset = {
            "version": 3,
            "scale_tier": "micro",
            "duration": 0.55,
            "booth": {"sky": "day"},
            "hits": [0.15],
            "layers": [
                {"name": "split", "kind": "impact", "impactMode": "slash_split", "at": 0.15, "life": 0.06},
                {"name": "spark", "kind": "sprite", "at": 0.12, "life": 0.35},
            ],
        }
        res = LG.evaluate(
            preset,
            frame_arrays=[(0.0, day_empty), (0.15, cut_frame), (0.25, day_micro), (0.5, day_empty)],
            fps=24.0,
        )
        self.assertEqual(res["status"], "pass", res)
        checks = {c["name"]: c for c in res["checks"]}
        self.assertEqual(checks["value_contrast"]["scale_tier"], "micro")


if __name__ == "__main__":
    unittest.main()
