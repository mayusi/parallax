"""Parallax UI v11 — Pillar 1 (Creative Direction v2) test suite.

Covers:
  - direct.py: COMPOSITION_ARCHETYPES, composition schema validation, --strict-v11,
    anti-dashboard 5-box grid rejection, archetype divergence, direct new scaffolding,
    cmd_board painted North Star preference + board_cover.png, draft_identity visual_target & composition.
  - direct_concept.py: prompt construction, layout guide rendering over world.png,
    --dry-run CLI & API, direct concept subcommand, board_cover.png composition.
  - direct_spark.py: 12 real-world AAA/editorial COMPOSITION_GRAMMARS paired into sparks.
  - direct_critique.py: painted <key>.concept.png preference, 5-question studio rubric,
    backwards-compatible record() for both 5-key and legacy 3-key answers.
  - direct_lexicon.json: valid JSON + permanent 2026-12-13 owner verdicts
    ('svg-clipart-emblem' and 'boxed-dashboard').
"""
import copy
import json
import os
import sys
import tempfile
import unittest

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
UI = os.path.join(HERE, "..", "..", "ui")
if UI not in sys.path:
    sys.path.insert(0, UI)

import direct  # noqa: E402
import direct_concept  # noqa: E402
import direct_critique  # noqa: E402
import direct_spark  # noqa: E402


def make_composition(archetype, focal_share=0.45, breathing_space=0.35, max_boxes=2):
    return {
        "archetype": archetype,
        "focal_zone": "center-right 45% monumental sculpted relic stage",
        "focal_share": focal_share,
        "breathing_space": breathing_space,
        "max_bordered_boxes": max_boxes,
        "hierarchy": [
            "1st: lit hero weapon centerpiece",
            "2nd: orbital engraved ring control",
            "3rd: quiet right-margin telemetry",
        ],
        "what_is_removed": "no outer window box, no equal-grid sub-panels, no header bar",
    }


def make_direction(key, axes, pal, display, title, archetype):
    return {
        "key": key,
        "title": title,
        "big_idea": f"the arsenal IS the {title.lower()} forge stone: every blade rests on raw iron",
        "world_object": "forge stone",
        "axes": dict(zip(("space", "volume", "material", "voice"), axes)),
        "composition": make_composition(archetype),
        "feeling": ["solemn", "molten"],
        "medium": "hammered dark iron and engraved brass rules",
        "verb": "quenches in steam and snaps into an anvil notch",
        "process": "iron glows, is struck, cools through cherry to black, hisses in the quench",
        "signature_moment": {
            "name": "Quench",
            "beats": [
                ["0.00", "the hero sword drops into the spotlight"],
                ["0.15", "a molten ember ring traces its orbit"],
                ["0.40", "cooled iron typography settles in the margin"],
            ],
        },
        "only_here": "the forge stone sits inside the blackened anvil sanctum of this iron citadel",
        "type_voice": {"display": display, "body": "RobotoCondensed", "why": "chiseled inscription weight"},
        "palette": dict(pal, why="pulled from quenched iron, forge ash, and molten gold"),
        "screens": {"arsenal": "a borderless forge stage with one hero weapon and quiet edge telemetry"},
        "roblox": "authored cycles brass bezel with borderless floating text",
        "risk": "too austere if the lighting contrast drops",
        "sources": [
            {"what": "Japanese swordsmith museum pedestal", "kind": "museum", "look_for": "spotlight isolation"},
            {"what": "Swiss exhibition poster grid", "kind": "print", "look_for": "asymmetric whitespace"},
            {"what": "Elden Ring equipment inspect", "kind": "game", "look_for": "quiet dark restraint"},
        ],
        "not": ["not a 5-box debug dashboard", "not flat neon sci-fi panels"],
        "frame": {
            "elements": [
                {"kind": "glow", "center": [960, 520], "r": 320, "color": "accent", "alpha": 0.35},
                {"kind": "ring", "center": [960, 520], "r": 240, "color": "accent", "width": 6, "t": [0.0, 1.0]},
                {"kind": "text", "at": [120, 120], "text": title.upper(), "font": "display", "size": 52, "color": "ink"},
            ]
        },
    }


def make_v11_brief(screens=None):
    scr = screens if screens is not None else ["arsenal"]
    dirs = [
        make_direction(
            "A",
            ("screen", "quiet", "metal", "world"),
            {"ground": "#121318", "ink": "#ece7dc", "accent": "#d99b26", "support": "#6f4e37"},
            "GothamBlack",
            "Anvil Sanctum",
            "full_bleed_sanctum",
        ),
        make_direction(
            "B",
            ("diegetic", "loud", "stone", "character"),
            {"ground": "#ebe2cf", "ink": "#151210", "accent": "#b8291e", "support": "#5c5346"},
            "Oswald",
            "Triptych Crucible",
            "triptych_shutter_reveal",
        ),
        make_direction(
            "C",
            ("hybrid", "loud", "glass", "observer"),
            {"ground": "#07131c", "ink": "#f2fbff", "accent": "#38c6d9", "support": "#264e70"},
            "PermanentMarker",
            "Orbital Astrolabe",
            "radial_focus_minimal",
        ),
    ]
    for d_item in dirs:
        d_item["screens"] = {s: f"a borderless {s} stage focused on the hero weapon with vast open space" for s in scr}
    return {
        "name": "arsenal-v11",
        "game": None,
        "ask": "make an original dark forge arsenal screen",
        "screens": scr,
        "context": {
            "pitch": "an iron citadel forge sanctum with blackened anvils and molten embers",
            "world_objects": ["anvil", "forge stone", "quench trough", "blade rack"],
        },
        "reading": {
            "fantasy": "a master smith inspecting a legendary weapon before battle",
            "player": "action RPG players equipping weapons on PC and console",
            "moment_of_use": "calm deliberate inspection between dungeon runs",
            "assumptions": ["hero weapon is the dominant focal mass"],
            "words": [
                {"id": "original", "words": ["original"], "here": "drawn from the forge stone and museum lighting, never a generic box grid"},
                {"id": "mood:dark", "words": ["dark"], "here": "gallery spotlight darkness with warm rim highlights, not flat grey"},
            ],
        },
        "directions": dirs,
        "recommendation": {
            "key": "A",
            "why": "full-bleed sanctum gives the hero greatsword maximum monumental presence and breathing space",
        },
    }


class InTemp(unittest.TestCase):
    def setUp(self):
        self._cwd = os.getcwd()
        self._tmp = tempfile.TemporaryDirectory()
        os.chdir(self._tmp.name)
        os.makedirs(os.path.join("assets", "ui", "identities"))

    def tearDown(self):
        os.chdir(self._cwd)
        self._tmp.cleanup()


class TestAntiDashboardAndComposition(InTemp):
    def test_valid_v11_brief_passes_strict(self):
        b = make_v11_brief()
        errs, warns = direct.check_brief(b, strict_v11=True)
        self.assertEqual(errs, [], f"unexpected errors: {errs}")
        self.assertEqual(len(direct.COMPOSITION_ARCHETYPES), 9)
        for expected in (
            "hero_stage_left_rail",
            "asymmetric_diagonal_stair",
            "diegetic_workbench",
            "floating_atelier",
            "radial_focus_minimal",
            "triptych_shutter_reveal",
            "editorial_split",
            "full_bleed_sanctum",
            "diegetic_lens_hud",
        ):
            self.assertIn(expected, direct.COMPOSITION_ARCHETYPES)

    def test_five_box_dashboard_grid_is_rejected(self):
        b = make_v11_brief()
        # Inject a 5-box equal-sized bordered dashboard grid into direction A
        b["directions"][0]["frame"]["elements"] = [
            {"kind": "rect", "box": [60, 80, 540, 420], "fill": "ground", "line": "ink", "width": 2},
            {"kind": "rect", "box": [640, 80, 540, 420], "fill": "ground", "line": "ink", "width": 2},
            {"kind": "rect", "box": [1220, 80, 540, 420], "fill": "ground", "line": "ink", "width": 2},
            {"kind": "rect", "box": [60, 540, 820, 420], "fill": "ground", "line": "ink", "width": 2},
            {"kind": "rect", "box": [920, 540, 840, 420], "fill": "ground", "line": "ink", "width": 2},
        ]
        errs, _ = direct.check_brief(b)
        self.assertTrue(any("dashboard slop" in e for e in errs), f"expected dashboard slop error, got: {errs}")

    def test_composition_thresholds_enforced(self):
        b = make_v11_brief()
        b["directions"][0]["composition"]["archetype"] = "box_grid_mega_wall"
        b["directions"][1]["composition"]["focal_share"] = 0.22
        b["directions"][1]["composition"]["breathing_space"] = 0.12
        b["directions"][2]["composition"]["max_bordered_boxes"] = 5
        errs, _ = direct.check_brief(b)
        self.assertTrue(any("composition.archetype" in e for e in errs))
        self.assertTrue(any("focal_share" in e for e in errs))
        self.assertTrue(any("breathing_space" in e for e in errs))
        self.assertTrue(any("max_bordered_boxes" in e for e in errs))

    def test_inventory_screen_allows_more_than_three_boxes(self):
        b = make_v11_brief(screens=["inventory"])
        b["directions"][0]["composition"]["max_bordered_boxes"] = 6
        errs, _ = direct.check_brief(b, strict_v11=True)
        self.assertEqual(errs, [], f"inventory screen should allow max_bordered_boxes=6, got: {errs}")

    def test_all_directions_same_archetype_fails(self):
        b = make_v11_brief()
        for x in b["directions"]:
            x["composition"]["archetype"] = "hero_stage_left_rail"
        errs, _ = direct.check_brief(b)
        self.assertTrue(any("share composition.archetype" in e for e in errs), f"expected archetype divergence error, got: {errs}")

    def test_missing_composition_warns_by_default_and_fails_with_strict_v11(self):
        b = make_v11_brief()
        for x in b["directions"]:
            del x["composition"]
        errs, warns = direct.check_brief(b)
        self.assertEqual(errs, [])
        self.assertTrue(any("missing 'composition' block" in w for w in warns))

        errs_strict, _ = direct.check_brief(b, strict_v11=True)
        self.assertTrue(any("missing 'composition' block" in e for e in errs_strict))

        direct.save(os.path.join("assets", "ui", "directions", "arsenal-v11.json"), b)
        self.assertEqual(direct.main(["check", "arsenal-v11"]), 0)
        self.assertEqual(direct.main(["check", "arsenal-v11", "--strict-v11"]), 1)

    def test_direct_new_scaffolds_composition_block(self):
        rc = direct.main(["new", "forge-ui", "--ask", "make an original forge hub"])
        self.assertEqual(rc, 0)
        p = os.path.join("assets", "ui", "directions", "forge-ui.json")
        d = json.load(open(p, encoding="utf-8"))
        for x in d["directions"]:
            self.assertIn("composition", x)
            for field in ("archetype", "focal_zone", "focal_share", "breathing_space", "max_bordered_boxes", "hierarchy", "what_is_removed"):
                self.assertIn(field, x["composition"])


class TestDirectConceptAndBoardIntegration(InTemp):
    def test_prompt_encoding_and_dry_run_concept_and_board_cover(self):
        b = make_v11_brief()
        direct.save(os.path.join("assets", "ui", "directions", "arsenal-v11.json"), b)

        # Create a sample world.png backdrop
        world_png = os.path.join("assets", "world.png")
        os.makedirs(os.path.dirname(world_png), exist_ok=True)
        Image.new("RGB", (640, 360), (24, 18, 16)).save(world_png)

        prompts = direct_concept.build_concept_prompt(b["directions"][0], b)
        self.assertIn("forge stone", prompts["prompt"])
        self.assertIn("full_bleed_sanctum", prompts["prompt"])
        self.assertIn("no outer window box", prompts["prompt"])
        self.assertIn("#d99b26", prompts["prompt"])
        self.assertIn("boxed dashboard grid", prompts["negative_prompt"])

        # CLI via direct_concept.main
        rc = direct_concept.main(["arsenal-v11", "--dry-run", "--world", world_png, "--size", "960x540"])
        self.assertEqual(rc, 0)

        out = os.path.join("build", "ui", "directions", "project", "arsenal-v11")
        for k in ("A", "B", "C"):
            guide = os.path.join(out, f"{k}.guide.png")
            meta = os.path.join(out, f"{k}.concept.json")
            self.assertTrue(os.path.isfile(guide))
            self.assertTrue(os.path.isfile(meta))
            with Image.open(guide) as im:
                self.assertEqual(im.size, (960, 540))
            sidecar = json.load(open(meta, encoding="utf-8"))
            self.assertTrue(sidecar["dry_run"])
            self.assertEqual(sidecar["composition"]["archetype"], b["directions"][ord(k) - ord("A")]["composition"]["archetype"])

        cover_png = os.path.join(out, "board_cover.png")
        self.assertTrue(os.path.isfile(cover_png))
        with Image.open(cover_png) as cov:
            self.assertGreater(cov.width, 1200)
            self.assertGreater(cov.height, 450)

        # CLI via `direct concept` subcommand
        rc2 = direct.main(["concept", "arsenal-v11", "A", "--dry-run", "--engine", "flux"])
        self.assertEqual(rc2, 0)

    def test_board_prefers_painted_concept_and_pick_records_visual_target(self):
        b = make_v11_brief()
        direct.save(os.path.join("assets", "ui", "directions", "arsenal-v11.json"), b)
        out = os.path.join("build", "ui", "directions", "project", "arsenal-v11")
        os.makedirs(out, exist_ok=True)
        # Drop a painted North Star concept for direction A
        concept_a = os.path.join(out, "A.concept.png")
        Image.new("RGB", (1280, 720), (180, 92, 24)).save(concept_a)

        self.assertEqual(direct.main(["board", "arsenal-v11"]), 0)
        self.assertTrue(os.path.isfile(os.path.join(out, "board_cover.png")))
        page = open(os.path.join(out, "board.html"), encoding="utf-8").read()
        self.assertIn("Painted North Star Visual Target (A.concept.png)", page)
        self.assertIn("full_bleed_sanctum", page)
        self.assertIn("no outer window box", page)

        # Pick A as owner -> drafted identity records visual_target + composition
        rc = direct.main(["pick", "arsenal-v11", "A", "love the sanctum north star", "--by", "owner", "--identity", "sanctum", "--lune", ""])
        self.assertEqual(rc, 0)
        ident_path = os.path.join("assets", "ui", "identities", "sanctum.json")
        ident = json.load(open(ident_path, encoding="utf-8"))
        self.assertEqual(ident["direction"]["visual_target"], concept_a.replace("\\", "/"))
        self.assertEqual(ident["direction"]["composition"]["archetype"], "full_bleed_sanctum")
        self.assertAlmostEqual(ident["direction"]["composition"]["focal_share"], 0.45)


class TestSparksCritiqueAndLexicon(InTemp):
    def test_sparks_have_12_composition_grammars_paired(self):
        self.assertEqual(len(direct_spark.COMPOSITION_GRAMMARS), 12)
        ids = [g["id"] for g in direct_spark.COMPOSITION_GRAMMARS]
        self.assertEqual(len(set(ids)), 12)
        for g in direct_spark.COMPOSITION_GRAMMARS:
            self.assertIn(g["archetype"], direct.COMPOSITION_ARCHETYPES)
            self.assertTrue(g["name"] and g["grammar"] and g["remove"])

        b = make_v11_brief()
        got = direct_spark.sparks(b, n=12, seed=11)
        self.assertEqual(len(got), 12)
        self.assertTrue(all("composition_grammar" in s for s in got))
        paired_ids = {s["composition_grammar"]["id"] for s in got}
        self.assertEqual(len(paired_ids), 12)
        self.assertEqual(direct_spark.sparks(b, n=12, seed=11), got)  # deterministic

    def test_critique_prefers_painted_concept_and_uses_5_questions(self):
        b = make_v11_brief()
        direct.save(os.path.join("assets", "ui", "directions", "arsenal-v11.json"), b)
        src = os.path.join("build", "ui", "directions", "project", "arsenal-v11")
        os.makedirs(src, exist_ok=True)
        # Create painted concept for A, sketch jpg for B and C
        concept_a = os.path.join(src, "A.concept.png")
        Image.new("RGB", (320, 180), (210, 120, 30)).save(concept_a)
        Image.new("RGB", (320, 180), (40, 40, 45)).save(os.path.join(src, "A.jpg"))
        Image.new("RGB", (320, 180), (30, 50, 70)).save(os.path.join(src, "B.jpg"))
        Image.new("RGB", (320, 180), (70, 30, 50)).save(os.path.join(src, "C.jpg"))

        self.assertEqual(direct.main(["critique", "arsenal-v11", "--seed", "5"]), 0)
        judge_out = os.path.join("build", "judge", "ui", "directions", "project", "arsenal-v11")
        key = json.load(open(os.path.join(judge_out, "key.json"), encoding="utf-8"))
        doc = open(os.path.join(judge_out, "brief.md"), encoding="utf-8").read()

        # Titles stay hidden (blind)
        for x in b["directions"]:
            self.assertNotIn(x["title"], doc)

        # All 5 blunt studio questions present
        for q in ("cliche", "box_slop_check", "first_half_second", "what_to_remove", "stronger"):
            self.assertIn(f'"{q}"', doc)

        # Painted concept attached as <n>.png for whichever slot maps to A
        a_slot = next(n for n, k in key.items() if k == "A")
        copied_png = os.path.join(judge_out, f"{a_slot}.png")
        self.assertTrue(os.path.isfile(copied_png))
        self.assertEqual(open(copied_png, "rb").read(), open(concept_a, "rb").read())
        self.assertIn(f"`{a_slot}.png` (painted North Star visual target)", doc)

        # Record 5-question critique answers
        ans = os.path.join(judge_out, "answers.json")
        json.dump(
            {
                "ranking": [int(a_slot), *[int(n) for n in key if n != a_slot]],
                "notes": {
                    a_slot: {
                        "cliche": "dark forge glow",
                        "box_slop_check": "zero boxes, genuine focal hierarchy",
                        "first_half_second": "the monumental lit greatsword immediately",
                        "what_to_remove": "trim the subtle top eyebrow label",
                        "stronger": "push warm rim light onto the iron blade edge",
                    }
                },
            },
            open(ans, "w", encoding="utf-8"),
        )
        self.assertEqual(direct.main(["critique", "arsenal-v11", "--record", ans, "--judge", "studio-v11"]), 0)
        saved = json.load(open(os.path.join("assets", "ui", "directions", "arsenal-v11.json"), encoding="utf-8"))
        note_a = saved["critiques"][0]["notes"]["A"]
        self.assertEqual(note_a["box_slop_check"], "zero boxes, genuine focal hierarchy")
        self.assertEqual(note_a["what_to_remove"], "trim the subtle top eyebrow label")
        # Verify HTML renders new critique fields
        crit_html = direct.critique_html(saved, "A")
        self.assertIn("box-slop check:", crit_html)
        self.assertIn("first 0.5s:", crit_html)
        self.assertIn("remove:", crit_html)

    def test_lexicon_valid_json_and_owner_verdicts(self):
        lex_path = os.path.join(UI, "direct_lexicon.json")
        data = json.load(open(lex_path, encoding="utf-8"))
        by_id = {e["id"]: e for e in data["entries"]}
        self.assertIn("svg-clipart-emblem", by_id)
        self.assertIn("boxed-dashboard", by_id)
        self.assertIn("2026-12-13", " ".join(by_id["svg-clipart-emblem"]["evidence"]))
        self.assertIn("hybrid|cycles", by_id["svg-clipart-emblem"]["reading"])
        self.assertIn("2026-12-13", " ".join(by_id["boxed-dashboard"]["evidence"]))
        self.assertIn("35%", by_id["boxed-dashboard"]["reading"])

        matched = {w["id"] for w in direct.loaded_words("build a rank emblem in a boxed dashboard")}
        self.assertIn("svg-clipart-emblem", matched)
        self.assertIn("boxed-dashboard", matched)


if __name__ == "__main__":
    unittest.main()
