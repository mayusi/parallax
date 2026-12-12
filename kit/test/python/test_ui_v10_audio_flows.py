"""Tests for Parallax UI v10 — Wave 2 / Pillar F:
- kit/ui/sound.py : Procedural UI Foley Kit Synthesizer (7 materials x 9 events, distinct spectral centroids,
                    44.1 kHz 16-bit WAV + OGG, foley.sound.json, --material auto, --write-identity, JSON output)
- kit/ui/reel.py  : Audio-synced MP4 reels ("sfx" cue scheduling, pitch resampling, soft-clip headroom,
                    foley_dir & on-the-fly synthesis, ffmpeg H.264/yuv420p + AAC mux verified via ffprobe)
- kit/ui/flow.py  : GFX flow transitions (wipe_mask with ink_wash/shatter_voronoi/radial_wipe, blur_cross, hit_cut)
                    + gamepad focus-memory validation in check()
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
UI = os.path.abspath(os.path.join(HERE, "..", "..", "ui"))
if UI not in sys.path:
    sys.path.insert(0, UI)


def _load(name):
    spec = importlib.util.spec_from_file_location(f"kit_ui_v10_{name}", os.path.join(UI, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sound = _load("sound")
reel = _load("reel")
flow = _load("flow")


def _sample_screen(name, root_name, bg_rgb, buttons, selection_group=False, first_focus=None):
    """Build a minimal compiled ScreenGui model that preview.draw_viewport and flow.py can render."""
    attrs = {"Kit_Identity": {"String": "brass"}}
    if first_focus:
        attrs["Kit_FirstFocus"] = {"String": first_focus}
    children = []
    for i, (bname, bcls) in enumerate(buttons):
        children.append({
            "Name": bname,
            "ClassName": bcls,
            "Properties": {
                "Size": {"UDim2": [[0, 260], [0, 80]]},
                "Position": {"UDim2": [[0, 120 + i * 320], [0, 220]]},
                "BackgroundColor3": {"Color3": [0.85, 0.72, 0.28]},
                "BackgroundTransparency": 0.0,
                "Text": bname if bcls == "TextButton" else "",
            },
            "Children": [],
        })
    root_props = {
        "Size": {"UDim2": [[1, 0], [1, 0]]},
        "Position": {"UDim2": [[0, 0], [0, 0]]},
        "BackgroundColor3": {"Color3": list(bg_rgb)},
        "BackgroundTransparency": 0.0,
    }
    if selection_group:
        root_props["SelectionGroup"] = True
    return {
        "Name": name,
        "ClassName": "ScreenGui",
        "Properties": {"Attributes": {"Attributes": attrs}},
        "Children": [
            {
                "Name": root_name,
                "ClassName": "Frame",
                "Properties": root_props,
                "Children": children,
            }
        ],
    }


class TestSoundFoleySynthesizer(unittest.TestCase):
    def test_all_seven_materials_x_nine_events_valid_non_silent_with_distinct_centroids(self):
        self.assertEqual(len(sound.MATERIALS), 7)
        self.assertEqual(len(sound.EVENTS), 9)
        mean_centroids = {}

        with tempfile.TemporaryDirectory() as tmp:
            for mat in sound.MATERIALS:
                centroids = []
                for ev in sound.EVENTS:
                    sig = sound.synth_event(mat, ev, seed=7)
                    self.assertTrue(np.all(np.isfinite(sig)), f"{mat}/{ev} produced non-finite samples")
                    self.assertGreater(sig.size, 400, f"{mat}/{ev} too short")
                    metrics = sound.audio_metrics(sig, sr=sound.SAMPLE_RATE)
                    self.assertGreater(metrics["peak"], 0.15, f"{mat}/{ev} too quiet: {metrics}")
                    self.assertLessEqual(metrics["peak"], 1.0, f"{mat}/{ev} clipped: {metrics}")
                    self.assertGreater(metrics["rms_db"], -48.0, f"{mat}/{ev} near-silent: {metrics}")
                    centroids.append(metrics["spectral_centroid_hz"])

                    # Determinism check
                    sig2 = sound.synth_event(mat, ev, seed=7)
                    np.testing.assert_allclose(sig, sig2, atol=1e-12)

                    # Round-trip 16-bit 44.1 kHz WAV check
                    wp = os.path.join(tmp, f"{mat}_{ev}.wav")
                    sound.write_wav(wp, sig)
                    with wave.open(wp, "rb") as wf:
                        self.assertEqual(wf.getnchannels(), 1)
                        self.assertEqual(wf.getsampwidth(), 2)
                        self.assertEqual(wf.getframerate(), 44100)
                        self.assertEqual(wf.getnframes(), sig.size)

                mean_centroids[mat] = float(np.mean(centroids))

        # Spectral centroid separation across material profiles
        vals = sorted(mean_centroids.values())
        self.assertGreater(vals[-1] - vals[0], 2500.0, f"material centroids too narrow: {mean_centroids}")
        # Cathedral is deep & warm, glass is bright & crystalline
        self.assertLess(mean_centroids["cathedral"], 900.0, mean_centroids)
        self.assertGreater(mean_centroids["glass"], 3200.0, mean_centroids)
        self.assertLess(mean_centroids["sim"], mean_centroids["optical"], mean_centroids)
        # All 7 materials have genuinely distinct mean spectral centroids (min pairwise delta >= 80 Hz)
        for i in range(len(vals) - 1):
            self.assertGreater(vals[i + 1] - vals[i], 80.0, f"centroids collided: {mean_centroids}")

    def test_cli_writes_wav_ogg_manifest_and_updates_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            ids_dir = os.path.join(tmp, "identities")
            out_dir = os.path.join(tmp, "sounds")
            os.makedirs(ids_dir)
            id_path = os.path.join(ids_dir, "bathysphere.json")
            with open(id_path, "w", encoding="utf-8") as fh:
                json.dump({"name": "bathysphere", "tokens": {"accent": "#30d5c8"}, "axes": {"material": "brass"}}, fh)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = sound.main([
                    "bathysphere",
                    "--material", "auto",
                    "--identities", ids_dir,
                    "--out", out_dir,
                    "--write-identity",
                    "--seed", "11",
                ])
            self.assertEqual(rc, 0, buf.getvalue())
            payload = json.loads(buf.getvalue().strip().splitlines()[-1])
            self.assertEqual(payload["schema"], 1)
            self.assertEqual(payload["status"], "pass")
            self.assertEqual(payload["material"], "brass")
            self.assertEqual(payload["wav_count"], 9)

            kit_dir = os.path.join(out_dir, "bathysphere")
            manifest_path = os.path.join(kit_dir, "foley.sound.json")
            self.assertTrue(os.path.isfile(manifest_path))
            manifest = json.load(open(manifest_path, encoding="utf-8"))
            self.assertEqual(manifest["material"], "brass")
            self.assertEqual(set(manifest["events"].keys()), set(sound.EVENTS))

            has_ff = shutil.which("ffmpeg") is not None
            for ev in sound.EVENTS:
                self.assertTrue(os.path.isfile(os.path.join(kit_dir, f"{ev}.wav")))
                if has_ff:
                    self.assertTrue(os.path.isfile(os.path.join(kit_dir, f"{ev}.ogg")))

            # Identity JSON preserved existing tokens and added audio map with all 9 events
            updated = json.load(open(id_path, encoding="utf-8"))
            self.assertEqual(updated["tokens"]["accent"], "#30d5c8")
            self.assertIn("audio", updated)
            self.assertEqual(updated["audio"]["material"], "brass")
            for ev in sound.EVENTS:
                self.assertIn(ev, updated["audio"])
                self.assertTrue(os.path.isfile(updated["audio"][ev]))


class TestReelAudioSyncedMp4(unittest.TestCase):
    def test_mix_sfx_pitch_resampling_and_soft_clipping(self):
        sig_norm = sound.synth_event("optical", "confirm", seed=7)
        sig_up = reel._resample_pitch(sig_norm, 2.0)
        sig_dn = reel._resample_pitch(sig_norm, 0.5)
        self.assertLess(abs(sig_up.size - sig_norm.size / 2.0), 4)
        self.assertLess(abs(sig_dn.size - sig_norm.size * 2.0), 4)

        # Overlapping loud cues stay within soft-clipped headroom <= 0.99
        cues = [
            {"at": 0.1, "sound": "confirm", "gain": 1.6, "pitch": 1.0},
            {"at": 0.1, "sound": "moment", "gain": 1.6, "pitch": 1.12},
            {"at": 0.12, "sound": "stamp_thud", "gain": 1.4, "pitch": 0.9},
        ]
        mix, placed = reel.mix_sfx_tracks(cues, duration=1.0, material="brass")
        self.assertEqual(len(placed), 3)
        self.assertLessEqual(float(np.max(np.abs(mix))), 0.99)
        self.assertGreater(float(np.sqrt(np.mean(mix * mix))), 0.02)

    def test_reel_cli_with_sfx_creates_mp4_with_video_and_audio_streams(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("ffmpeg/ffprobe not available")

        with tempfile.TemporaryDirectory() as tmp:
            ui_dir = os.path.join(tmp, "ui")
            mod_dir = os.path.join(tmp, "models")
            out_dir = os.path.join(tmp, "reels")
            foley_root = os.path.join(tmp, "sounds")
            os.makedirs(ui_dir)
            os.makedirs(mod_dir)

            # Synthesize a real foley kit to test foley_dir + explicit WAV + on-the-fly resolution together
            kit = sound.synthesize_kit("brass", material="brass", out_dir=foley_root, seed=7)
            explicit_wav = os.path.join(foley_root, "brass", "press.wav")

            model = _sample_screen("AudioHud", "Root", (0.08, 0.11, 0.16), [("Btn", "TextButton")])
            with open(os.path.join(mod_dir, "AudioHud.model.json"), "w", encoding="utf-8") as fh:
                json.dump(model, fh)

            # Phone viewport at scale=0.5 -> 422x195 (odd height! verifies yuv420p even-dimension padding)
            reel_spec = {
                "duration": 1.2,
                "fps": 15,
                "viewport": "phone",
                "scale": 0.5,
                "foley_dir": kit["out_dir"],
                "tracks": [
                    {"node": "Root.Btn", "prop": "dx", "ease": "out", "keys": [[0.0, -120.0], [0.35, 0.0], [1.2, 0.0]]},
                ],
                "sfx": [
                    {"at": 0.05, "sound": "open", "gain": 0.85, "pitch": 1.0},
                    {"at": 0.35, "sound": explicit_wav, "gain": 0.95, "pitch": 1.15},
                    {"at": 0.70, "sound": "stamp_thud", "gain": 0.9, "pitch": 0.92, "material": "paper"},
                ],
            }
            with open(os.path.join(ui_dir, "AudioHud.reel.json"), "w", encoding="utf-8") as fh:
                json.dump(reel_spec, fh)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = reel.main([
                    "AudioHud",
                    "--ui", ui_dir,
                    "--models", mod_dir,
                    "--out", out_dir,
                    "--art", os.path.join(tmp, "art"),
                    "--sounds", foley_root,
                    "--workers", "1",
                ])
            self.assertEqual(rc, 0, buf.getvalue())
            payload = json.loads(buf.getvalue().strip().splitlines()[-1])
            self.assertEqual(payload["status"], "pass")
            self.assertEqual(payload["audio_cues"], 3)
            self.assertIsNotNone(payload["mp4"])

            mp4_path = os.path.join(out_dir, "AudioHud.mp4")
            self.assertTrue(os.path.isfile(mp4_path))
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "AudioHud.gif")))
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "AudioHud.reel.png")))

            # Verify BOTH video and audio streams via ffprobe
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-show_streams", "-of", "json", mp4_path],
                capture_output=True, text=True, check=True,
            )
            streams = json.loads(probe.stdout).get("streams", [])
            codec_types = {s.get("codec_type") for s in streams}
            self.assertIn("video", codec_types, streams)
            self.assertIn("audio", codec_types, streams)
            v_stream = next(s for s in streams if s.get("codec_type") == "video")
            a_stream = next(s for s in streams if s.get("codec_type") == "audio")
            self.assertEqual(v_stream.get("codec_name"), "h264")
            self.assertEqual(v_stream.get("pix_fmt"), "yuv420p")
            self.assertEqual(a_stream.get("codec_name"), "aac")


class TestFlowGfxTransitionsAndFocusMemory(unittest.TestCase):
    def test_new_gfx_transitions_check_and_render_cleanly(self):
        for tr in ("wipe_mask", "blur_cross", "hit_cut"):
            self.assertIn(tr, flow.TRANSITIONS)

        hud = _sample_screen("Hud", "Hud", (0.06, 0.08, 0.14), [("Shop", "TextButton"), ("Map", "TextButton")])
        shop = _sample_screen("Shop", "Shop", (0.30, 0.12, 0.10), [("Back", "ImageButton")])
        map_s = _sample_screen("Map", "Map", (0.10, 0.28, 0.18), [("Close", "TextButton")])
        models = {"Hud": hud, "Shop": shop, "Map": map_s}

        spec = {
            "name": "GfxFlow",
            "start": "Hud",
            "steps": [
                {"from": "Hud", "to": "Shop", "on": "Hud.Shop", "transition": "wipe_mask", "mask": "ink_wash_mask", "seconds": 0.25},
                {"from": "Shop", "to": "Map", "on": "Shop.Back", "transition": "blur_cross", "blur": 16, "seconds": 0.25},
                {"from": "Map", "to": "Hud", "on": "Map.Close", "transition": "hit_cut", "flash_color": "#ffffff", "seconds": 0.25},
            ],
        }
        self.assertEqual(flow.check(spec, models), [])

        # Invalid mask name fails check()
        bad_mask = {
            "start": "Hud",
            "steps": [
                {"from": "Hud", "to": "Shop", "on": "Hud.Shop", "transition": "wipe_mask", "mask": "not_a_mask"},
                {"from": "Shop", "to": "Hud", "on": "Shop.Back", "transition": "fade"},
            ],
        }
        self.assertTrue(any("not_a_mask" in p for p in flow.check(bad_mask, models)))

        # End-to-end CLI generates GIF + strip cleanly and also test shatter_voronoi + radial_wipe masks
        with tempfile.TemporaryDirectory() as tmp:
            ui_dir = os.path.join(tmp, "ui")
            mod_dir = os.path.join(tmp, "models")
            build_dir = os.path.join(tmp, "build")
            lib_dir = os.path.join(tmp, "lib")
            os.makedirs(os.path.join(ui_dir, "flows"))
            os.makedirs(mod_dir)
            for name, m in models.items():
                with open(os.path.join(mod_dir, f"{name}.model.json"), "w", encoding="utf-8") as fh:
                    json.dump(m, fh)
            with open(os.path.join(ui_dir, "flows", "GfxFlow.json"), "w", encoding="utf-8") as fh:
                json.dump(spec, fh)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = flow.main(["GfxFlow", "--ui", ui_dir, "--models", mod_dir, "--build", build_dir, "--library", lib_dir])
            self.assertEqual(rc, 0, buf.getvalue())
            payload = json.loads(buf.getvalue().strip().splitlines()[-1])
            self.assertEqual(payload["status"], "pass")
            self.assertTrue(os.path.isfile(os.path.join(build_dir, "flows", "GfxFlow.gif")))
            strip_path = os.path.join(build_dir, "flows", "GfxFlow.png")
            self.assertTrue(os.path.isfile(strip_path))
            with Image.open(strip_path) as strip:
                self.assertGreater(strip.width, 400)
                self.assertGreater(strip.height, 200)

        # Verify all 3 named dissolve masks + hit_cut flash peak + blur_cross directly
        a = Image.new("RGB", (320, 180), (20, 40, 80))
        b = Image.new("RGB", (320, 180), (210, 90, 40))
        a_arr = np.asarray(a, dtype=np.float32)
        b_arr = np.asarray(b, dtype=np.float32)
        for mname in ("ink_wash_mask", "shatter_voronoi_mask", "radial_wipe_mask"):
            m_img = flow.PAT.generate_pattern(mname, size=64, seed=7).convert("L").resize(a.size, Image.BILINEAR)
            m_arr = np.asarray(m_img, dtype=np.float32) / 255.0
            mid = flow._render_wipe_mask_frame(a_arr, b_arr, m_arr, 0.5, feather=0.12)
            self.assertNotEqual(mid.tobytes(), a.tobytes(), mname)
            self.assertNotEqual(mid.tobytes(), b.tobytes(), mname)

        # hit_cut midpoint flashes visibly brighter than endpoints
        hit_mid = flow._render_hit_cut_frame(a, b, 0.40, flash_rgb=(255, 255, 255), flash_strength=0.92)
        self.assertGreater(float(np.asarray(hit_mid).mean()), float(np.asarray(b).mean()) + 60.0)

        # blur_cross midpoint blurs a sharp stripe pattern cleanly
        stripe_a = Image.new("RGB", (320, 180), (0, 0, 0))
        arr_sa = np.asarray(stripe_a).copy()
        arr_sa[:, ::4, :] = 255
        stripe_a = Image.fromarray(arr_sa, "RGB")
        blurred = flow._render_blur_cross_frame(stripe_a, stripe_a, 0.5, max_blur=14.0)
        self.assertLess(float(np.asarray(blurred).std()), float(arr_sa.std()) * 0.5)

    def test_gamepad_focus_memory_validation_in_check(self):
        hud_group_no_ff = _sample_screen("Hud", "Hud", (0.1, 0.1, 0.1), [("Shop", "TextButton")], selection_group=True)
        hud_group_with_ff = _sample_screen("Hud", "Hud", (0.1, 0.1, 0.1), [("Shop", "TextButton")], selection_group=True, first_focus="Hud.Shop")
        shop = _sample_screen("Shop", "Shop", (0.2, 0.1, 0.1), [("Close", "ImageButton")])

        # 1. Return hop to screen with SelectionGroup & no firstFocus/restoreFocus -> flagged!
        missing_focus = {
            "start": "Hud",
            "steps": [
                {"from": "Hud", "to": "Shop", "on": "Hud.Shop", "transition": "fade"},
                {"from": "Shop", "to": "Hud", "on": "Shop.Close", "transition": "fade"},
            ],
        }
        probs = flow.check(missing_focus, {"Hud": hud_group_no_ff, "Shop": shop})
        self.assertEqual(len(probs), 1, probs)
        self.assertIn("firstFocus", probs[0])

        # 2. Target screen declares Kit_FirstFocus -> passes!
        self.assertEqual(flow.check(missing_focus, {"Hud": hud_group_with_ff, "Shop": shop}), [])

        # 3. Return hop sets restoreFocus: true -> passes!
        restored = {
            "start": "Hud",
            "steps": [
                {"from": "Hud", "to": "Shop", "on": "Hud.Shop", "transition": "fade"},
                {"from": "Shop", "to": "Hud", "on": "Shop.Close", "transition": "fade", "restoreFocus": True},
            ],
        }
        self.assertEqual(flow.check(restored, {"Hud": hud_group_no_ff, "Shop": shop}), [])

        # 4. Return hop specifies explicit valid focus -> passes; nonexistent focus -> flagged!
        explicit_ok = {
            "start": "Hud",
            "steps": [
                {"from": "Hud", "to": "Shop", "on": "Hud.Shop", "transition": "fade"},
                {"from": "Shop", "to": "Hud", "on": "Shop.Close", "transition": "fade", "focus": "Hud.Shop"},
            ],
        }
        self.assertEqual(flow.check(explicit_ok, {"Hud": hud_group_no_ff, "Shop": shop}), [])

        explicit_bad = {
            "start": "Hud",
            "steps": [
                {"from": "Hud", "to": "Shop", "on": "Hud.Shop", "transition": "fade"},
                {"from": "Shop", "to": "Hud", "on": "Shop.Close", "transition": "fade", "focus": "Hud.Ghost"},
            ],
        }
        bad_probs = flow.check(explicit_bad, {"Hud": hud_group_no_ff, "Shop": shop})
        self.assertTrue(any("Hud.Ghost" in p for p in bad_probs), bad_probs)


if __name__ == "__main__":
    unittest.main()
